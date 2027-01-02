import logging
import secrets
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, date, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.core.config.logs import trace_id_actual
from app.core.security import audit
from app.core.security.hsm import (
    REFERENCIA_HMAC_PAN,
    VERSION_HMAC_PAN,
    ClaveNoAutorizada,
    ErrorHsm,
    Hsm,
    PinBlockInvalido,
    PinDebil,
    obtener_hsm,
)
from app.core.security.pin_version import PinVersionNoDisponible
from app.modules.aprobaciones.auditoria import ContextoAuditoria, encolar
from app.modules.catalogos.subproductos import tipo_tarjeta_de
from app.modules.clientes import requisitos_producto
from app.modules.cuentas.certificados import es_cuenta_certificado
from app.modules.notificaciones import eventos
from app.modules.productos.service import cliente_elegible
from app.modules.seguridad.funciones_catalogo import (
    APROBAR_DESBLOQUEO_TARJETA,
    APROBAR_SOLICITUD_TARJETA,
)
from app.modules.tarjetas import ciclo, repository, sobre_pin
from app.modules.tarjetas.identificacion import hash_pan
from app.modules.tarjetas.pin_sql import (
    ERRORES_SQL,
    descartar_conexion,
    error_asignacion,
    limitar_sql_pin,
    rollback_seguro,
)
from app.modules.tarjetas.schemas import (
    DESCRIPCION_PIN_GENERADO,
    DESCRIPCION_PIN_REGENERADO,
    ORIGEN_PIN,
    EnvioTarjeta,
    PageTarjeta,
    PageTarjetaHistorial,
    PageTarjetaPorRenovar,
    PinBlockPrueba,
    Tarjeta,
    TarjetaCreate,
    TarjetaEstadoUpdate,
    TarjetaHistorial,
    TarjetaPorRenovar,
    TarjetaResumen,
)

logger = logging.getLogger(__name__)

MOTIVO_BAJA_CLIENTE = "BAJA_CLIENTE"
_LONGITUD_PAN = 16
_ESTADOS_TERMINALES = {"Cancelada", "Anulada", "Vencida", "Cerrada"}
# Estados en los que existe (o puede regenerarse) un PIN: desde la aprobación
_ESTADOS_CON_PIN = {"Aprobada", "Generada", "Activa", "Inactiva", "Bloqueada"}
# A-05: una tarjeta de crédito Generada se activa sola tras estos días laborables
DIAS_LABORABLES_ACTIVACION_CREDITO = 3
# TarjetaHis guarda hora de Ecuador, UTC-5 todo el año
_ZONA_BD = timezone(timedelta(hours=-5))


@contextmanager
def _transaccion(
    *conexiones: Connection, asignacion_pin: bool = False
) -> Iterator[None]:
    """Hace commit en el orden recibido y rollback de todas si algo falla."""
    confirmando = False
    try:
        yield
        confirmando = True
        for conn in conexiones:
            conn.commit()
    except DBAPIError as exc:
        for conn in conexiones:
            rollback_seguro(conn) if asignacion_pin else conn.rollback()
        # from None para que la traza no arrastre los parámetros de la consulta
        raise (
            error_asignacion(exc, ambiguo=confirmando)
            if asignacion_pin
            else traducir_error_bd(exc)
        ) from None
    except Exception as exc:
        for conn in conexiones:
            rollback_seguro(conn) if asignacion_pin else conn.rollback()
        if asignacion_pin and isinstance(exc, ERRORES_SQL):
            raise error_asignacion(exc, ambiguo=confirmando) from None
        raise


@dataclass
class _Auditado:
    id_registro: int | None
    descripcion: str


@contextmanager
def _auditado(
    accion: str,
    tabla: str,
    descripcion: str,
    id_registro: int | None,
    usuario: int,
    ip: str | None,
) -> Iterator[_Auditado]:
    """Registra el resultado de una escritura cuando ya terminó su transacción."""
    operacion = _Auditado(id_registro, descripcion)

    def registrar(resultado: audit.Resultado, texto: str) -> None:
        audit.registrar(
            audit.EventoAuditoria(
                accion=accion,
                tabla=tabla,
                id_registro=(
                    None
                    if operacion.id_registro is None
                    else str(operacion.id_registro)
                ),
                resultado=resultado,
                usuario=usuario,
                ip=ip,
                descripcion=texto,
            )
        )

    try:
        yield operacion
    except HTTPException as exc:
        detalle = exc.detail if isinstance(exc.detail, dict) else {}
        registrar(
            "Fallido",
            f"{operacion.descripcion}: {detalle.get('code', exc.status_code)}",
        )
        raise
    except Exception:
        registrar("Fallido", f"{operacion.descripcion}: ERROR_INTERNO")
        raise
    registrar("Exitoso", operacion.descripcion)


def _ordenamiento(
    sort: str | None, permitidos: dict[str, str], por_defecto: tuple[str, str]
) -> tuple[str, str]:
    if sort is None:
        return por_defecto
    campo, _, direccion = sort.partition(",")
    direccion = direccion or "asc"
    if campo not in permitidos or direccion not in {"asc", "desc"}:
        raise problema(400, "SORT_INVALIDO", "El ordenamiento solicitado no es válido.")
    return campo, direccion


# HSM y PAN ficticio (TAR-01, TAR-05, ATM-01)


def _error_hsm(exc: ErrorHsm, code_no_disponible: str) -> HTTPException:
    """Traduce el error del HSM sin detalles criptográficos."""
    if isinstance(exc, ClaveNoAutorizada):
        return problema(
            422, "CLAVE_NO_AUTORIZADA", "La referencia de clave no está autorizada."
        )
    if isinstance(exc, PinBlockInvalido):
        return problema(422, "PIN_BLOCK_INVALIDO", "El PIN Block no es válido.")
    if isinstance(exc, PinDebil):
        return problema(422, "PIN_DEBIL", "El PIN es demasiado simple.")
    return problema(
        503, code_no_disponible, "No se pudo completar el procesamiento criptográfico."
    )


def _hsm(code_no_disponible: str) -> Hsm:
    try:
        return obtener_hsm()
    except ErrorHsm as exc:
        raise _error_hsm(exc, code_no_disponible) from None


def pan_de_prueba(conn_seguridad: Connection, id_tarjeta: int, hsm: Hsm) -> str:
    """Interfaz controlada del PAN ficticio (TAR-05, PIN pad simulado y ATM-01).

    Solo existe fuera de producción. Nunca se registra ni se devuelve en la API.
    """
    guardado = repository.obtener_pan_seguro(conn_seguridad, id_tarjeta)
    if guardado is None:
        raise problema(
            503, "PAN_NO_DISPONIBLE", "No hay un PAN disponible para la tarjeta."
        )
    try:
        return hsm.descifrar_pan(
            guardado[0], guardado[1], id_tarjeta, version=guardado[2]
        )
    except ErrorHsm:
        raise problema(
            503, "PAN_NO_DISPONIBLE", "No se pudo recuperar el PAN ficticio."
        ) from None


def _rollback(*conexiones: Connection) -> None:
    for conn in conexiones:
        rollback_seguro(conn)


# TAR-01


def _digito_luhn(parcial: str) -> str:
    total = 0
    for posicion, caracter in enumerate(reversed(parcial)):
        digito = int(caracter)
        if posicion % 2 == 0:
            digito *= 2
            digito = digito - 9 if digito > 9 else digito
        total += digito
    return str((10 - total % 10) % 10)


def _generar_pan(codigo_bin: str) -> str:
    """BIN + dígitos aleatorios + dígito verificador de Luhn."""
    aleatorios = _LONGITUD_PAN - len(codigo_bin) - 1
    parcial = codigo_bin + "".join(
        secrets.choice("0123456789") for _ in range(aleatorios)
    )
    return parcial + _digito_luhn(parcial)


def _enmascarar(pan: str) -> str:
    """Deja los 6 primeros y los 4 últimos: 5000 00** **** 1234."""
    return f"{pan[:4]} {pan[4:6]}** **** {pan[-4:]}"


def _validar_extension(conn: Connection, payload: TarjetaCreate) -> None:
    """La titular debe ser de la misma cuenta, no ser extensión y seguir vigente."""
    if not payload.es_extension:
        if payload.id_tarjeta_titular is not None:
            raise problema(
                422,
                "EXTENSION_REQUIERE_TITULAR",
                "Solo una extensión puede indicar tarjeta titular.",
            )
        return
    if payload.id_tarjeta_titular is None:
        raise problema(
            422,
            "EXTENSION_REQUIERE_TITULAR",
            "Una extensión necesita una tarjeta titular vigente de la misma cuenta.",
        )
    titular = repository.obtener_titular(conn, payload.id_tarjeta_titular)
    if titular is None:
        raise problema(
            422, "TARJETA_TITULAR_NO_ENCONTRADA", "La tarjeta titular no existe."
        )
    if (
        titular["es_extension"]
        or titular["id_cuenta"] != payload.id_cuenta
        or titular["estado"] in _ESTADOS_TERMINALES
    ):
        raise problema(
            422,
            "EXTENSION_REQUIERE_TITULAR",
            "Una extensión necesita una tarjeta titular vigente de la misma cuenta.",
        )


def _validar_envio(conn: Connection, payload: TarjetaCreate) -> None:
    if not payload.requiere_envio:
        return
    if payload.direccion_envio is None:
        raise problema(
            422, "DIRECCION_ENVIO_REQUERIDA", "El envío necesita una dirección."
        )
    if payload.id_ciudad_envio is not None and not repository.existe_ciudad(
        conn, payload.id_ciudad_envio
    ):
        raise problema(422, "CIUDAD_NO_ENCONTRADA", "La ciudad de envío no existe.")


def crear_tarjeta(
    conn: Connection,
    conn_seguridad: Connection,
    payload: TarjetaCreate,
    usuario: int,
    ip: str | None,
    *,
    registrar_solicitud: Callable[[Connection, int], None] | None = None,
) -> Tarjeta:
    """Emite la tarjeta y custodia su PAN ficticio cifrado (repositorio de pruebas).

    _transaccion confirma primero SeguridadDB (PAN) y luego CooperativaDB (tarjeta):
    nunca queda una tarjeta sin PAN recuperable. Si falla la confirmación de
    CooperativaDB, _compensar_pan borra el PAN ya guardado.
    """
    if payload.tipo_tarjeta != "Debito":
        raise problema(
            422, "SOLO_DEBITO", "Solo se pueden solicitar tarjetas de débito."
        )
    hsm = _hsm("PAN_NO_DISPONIBLE")
    custodiado: list[int] = []
    try:
        return _emitir(
            conn,
            conn_seguridad,
            payload,
            usuario,
            ip,
            hsm,
            custodiado,
            registrar_solicitud,
        )
    except BaseException:
        if custodiado:
            _compensar_pan(conn_seguridad, custodiado[0])
        raise


def _compensar_pan(conn_seguridad: Connection, id_tarjeta: int) -> None:
    """Si SeguridadDB ya confirmó el PAN y la tarjeta no, borra el PAN. Si también
    falla, queda un PAN de un IdTarjeta que no existe (los IDENTITY no se reutilizan).
    """
    try:
        repository.borrar_pan_seguro(conn_seguridad, id_tarjeta)
        conn_seguridad.commit()
    except DBAPIError:
        conn_seguridad.rollback()
        logger.error(
            "tarjetas: PAN ficticio huérfano por limpiar id_tarjeta=%s", id_tarjeta
        )


def _emitir(
    conn: Connection,
    conn_seguridad: Connection,
    payload: TarjetaCreate,
    usuario: int,
    ip: str | None,
    hsm: Hsm,
    custodiado: list[int],
    registrar_solicitud: Callable[[Connection, int], None] | None,
) -> Tarjeta:
    with (
        _auditado(
            "INSERT", "Tarjeta.Tarjeta", "TAR_SOLICITADA", None, usuario, ip
        ) as operacion,
        _transaccion(conn_seguridad, conn),
    ):
        # Un id del cuerpo que no existe es 422 con su propio code; el 404 queda para
        # el recurso de la URL. "No existe" y "no está activa" nunca comparten code.
        cuenta = repository.obtener_cuenta(conn, payload.id_cuenta)
        if cuenta is None:
            raise problema(422, "CUENTA_NO_ENCONTRADA", "La cuenta no existe.")
        if cuenta["estado"] != "Activa":
            raise problema(409, "CUENTA_NO_ACTIVA", "La cuenta no está Activa.")
        if es_cuenta_certificado(cuenta.get("codigo_tipo_producto")):
            raise problema(
                422, "CUENTA_NO_ADMITE_TARJETA", "Los certificados no admiten tarjetas."
            )

        producto = repository.obtener_producto(conn, payload.id_producto)
        if producto is None:
            raise problema(422, "PRODUCTO_NO_ENCONTRADO", "El producto no existe.")
        if producto["tipo_producto"] != "Tarjeta" or producto["estado"] != "A":
            raise problema(
                422, "PRODUCTO_NO_ES_TARJETA", "El producto no es de tipo Tarjeta."
            )

        subproducto = repository.obtener_subproducto_con_bin(
            conn, payload.id_producto, payload.id_sub_producto
        )
        if subproducto is None:
            raise problema(
                422,
                "SUBPRODUCTO_NO_ENCONTRADO",
                "El subproducto no existe o no pertenece al producto.",
            )
        if (
            subproducto["estado"] != "A"
            or subproducto["id_bin"] is None
            or subproducto["estado_bin"] != "A"
        ):
            raise problema(
                422, "BIN_INVALIDO", "El subproducto no tiene un BIN activo asociado."
            )
        if (
            tipo_tarjeta_de(
                subproducto["codigo_sub_producto"],
                subproducto.get("tipo_tarjeta_producto"),
            )
            != payload.tipo_tarjeta
        ):
            raise problema(
                422,
                "TIPO_TARJETA_NO_COINCIDE",
                "El tipo de tarjeta no corresponde al subproducto elegido.",
            )

        elegible, bloqueos = cliente_elegible(
            conn, cuenta["id_cliente"], payload.id_sub_producto
        )
        if not elegible:
            raise problema(
                422,
                "CLIENTE_NO_ELEGIBLE",
                "El cliente no es elegible.",
                bloqueos=bloqueos,
            )
        reemision = ciclo.validar_reemision(conn, payload, cuenta["id_cliente"])
        # Reponer o renovar no es un producto nuevo: el cliente ya lo tiene
        if not reemision:
            requisitos_producto.exigir(
                conn, cuenta["id_cliente"], payload.id_sub_producto, ciclo.hoy()
            )
        anteriores = (payload.id_tarjeta_reemplazada,) if reemision else ()
        if not payload.es_extension and repository.principal_viva(
            conn, payload.id_cuenta, *anteriores
        ):
            raise problema(
                409,
                "TARJETA_PRINCIPAL_VIGENTE",
                "La cuenta ya tiene una tarjeta principal vigente.",
            )
        _validar_extension(conn, payload)
        _validar_envio(conn, payload)
        if reemision:
            tipo, anterior = reemision
            operacion.descripcion = (
                "TAR_REPOSICION" if tipo == "Reposicion" else "TAR_RENOVACION"
            )
            if tipo == "Reposicion":
                ciclo.cancelar_anterior(conn, anterior, tipo, usuario, ip)

        # El PAN en claro solo vive aquí: se custodia cifrado por el HSM
        pan = _generar_pan(subproducto["codigo_bin"])
        token_tarjeta = f"tok_{secrets.token_urlsafe(32)}"
        id_tarjeta = repository.insertar_tarjeta(
            conn,
            {
                "token": token_tarjeta,
                "mascara": _enmascarar(pan),
                "hash_pan": hash_pan(pan, hsm),
                "version_huella": VERSION_HMAC_PAN,
                "referencia_huella": REFERENCIA_HMAC_PAN,
                "nombre_tarjeta": payload.nombre_tarjeta,
                "tipo_tarjeta": payload.tipo_tarjeta,
                "nombres": cuenta["nombres"],
                "apellidos": cuenta["apellidos"] or "",
                "id_cliente": cuenta["id_cliente"],
                "id_cuenta": payload.id_cuenta,
                "id_producto": payload.id_producto,
                "id_agencia": cuenta["id_agencia"],
                "es_extension": payload.es_extension,
                "id_titular": payload.id_tarjeta_titular,
                "creado_por": usuario,
                "id_bin": subproducto["id_bin"],
                "id_sub_producto": subproducto["id_sub_producto"],
                "id_reemplazada": payload.id_tarjeta_reemplazada,
            },
        )
        try:
            cifrado, referencia = hsm.cifrar_pan(pan, id_tarjeta)
        except ErrorHsm as exc:
            raise _error_hsm(exc, "PAN_NO_DISPONIBLE") from None
        finally:
            del pan
        repository.guardar_pan_seguro(
            conn_seguridad,
            id_tarjeta,
            cifrado,
            referencia,
            token_tarjeta,
            hsm.version_pan,
        )
        # Si algo falla desde aquí, crear_tarjeta borra el PAN (no-op si no llegó al commit)
        custodiado.append(id_tarjeta)
        operacion.id_registro = id_tarjeta

        if payload.requiere_envio and payload.direccion_envio is not None:
            repository.insertar_envio(
                conn,
                id_tarjeta,
                cuenta["id_cliente"],
                payload.direccion_envio,
                payload.id_ciudad_envio,
            )
        repository.insertar_historial(
            conn,
            id_tarjeta,
            reemision[0] if reemision else "CambioEstado",
            None,
            "Solicitada",
            operacion.descripcion if reemision else "Solicitud de tarjeta",
            usuario,
            ip,
        )
        fila = repository.obtener_tarjeta(conn, id_tarjeta)
        if fila is None:  # pragma: no cover
            raise RuntimeError("La tarjeta emitida no se encontró")
        if registrar_solicitud is not None:
            registrar_solicitud(conn, id_tarjeta)

    logger.info("tarjetas: emitida id_tarjeta=%s usuario=%s", id_tarjeta, usuario)
    return Tarjeta(**fila)


# TAR-02


def buscar_tarjetas(
    conn: Connection,
    id_cliente: int | None,
    id_cuenta: int | None,
    estado: str | None,
    page: int,
    page_size: int,
    sort: str | None,
    es_extension: bool | None = None,
) -> PageTarjeta:
    campo, direccion = _ordenamiento(
        sort, repository.CAMPOS_ORDEN_TARJETAS, ("idTarjeta", "desc")
    )
    with _transaccion(conn):
        filas, total = repository.listar_tarjetas(
            conn,
            id_cliente,
            id_cuenta,
            estado,
            campo,
            direccion,
            page,
            page_size,
            es_extension,
        )
    return PageTarjeta(
        items=[TarjetaResumen(**fila) for fila in filas],
        page=page,
        page_size=page_size,
        total=total,
    )


# TAR-03


def _tarjeta_no_encontrada() -> HTTPException:
    return problema(404, "TARJETA_NO_ENCONTRADA", "La tarjeta no existe.")


def listar_por_renovar(
    conn: Connection, agencia: str, page: int, page_size: int
) -> PageTarjetaPorRenovar:
    fecha = ciclo.hoy()
    filas, total = repository.listar_por_renovar(
        conn, fecha, ciclo.hasta_renovacion(conn, fecha), agencia, page, page_size
    )
    return PageTarjetaPorRenovar(
        items=[TarjetaPorRenovar(**fila) for fila in filas],
        page=page,
        page_size=page_size,
        total=total,
    )


def obtener_tarjeta(conn: Connection, id_tarjeta: int) -> Tarjeta:
    with _transaccion(conn):
        fila = repository.obtener_tarjeta(conn, id_tarjeta)
        if fila is None:
            raise _tarjeta_no_encontrada()
        renovable = ciclo.en_ventana(conn, fila)
        reponible = ciclo.perdida_o_robo(fila)
        en_curso = (renovable or reponible) and repository.reemision_vigente(
            conn, id_tarjeta
        )
        return Tarjeta(
            **fila,
            envio=_envio(conn, id_tarjeta, fila),
            renovable=renovable and not en_curso,
            reponible=reponible and not en_curso,
        )


def _envio(
    conn: Connection, id_tarjeta: int, tarjeta: dict[str, Any]
) -> EnvioTarjeta | None:
    fila = repository.obtener_envio(conn, id_tarjeta)
    if fila is None:
        return None
    estado = "Pendiente"
    if tarjeta.get("entrega_verificada_en"):
        estado = "Entregado"
    elif tarjeta["estado_actual"] in _ESTADOS_TERMINALES:
        estado = "Cancelado"
    elif fila["despachado_en"] is not None:
        estado = "Despachado"
    fecha = fila["despachado_en"]
    return EnvioTarjeta.model_validate(
        {
            "id_tarjeta": id_tarjeta,
            "estado_envio": estado,
            "codigo_seguimiento": fila["codigo_seguimiento"],
            "despachado_en": fecha.replace(tzinfo=UTC) if fecha else None,
        }
    )


def registrar_envio(
    conn: Connection,
    id_tarjeta: int,
    codigo: str,
    agencia: str | None,
    usuario: int,
    ip: str | None,
) -> EnvioTarjeta:
    if not agencia:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    with (
        _auditado(
            "UPDATE", "Tarjeta.EnviosTarjeta", "TAR_ENVIO", id_tarjeta, usuario, ip
        ),
        _transaccion(conn),
    ):
        tarjeta = repository.obtener_tarjeta(conn, id_tarjeta, bloquear=True)
        if tarjeta is None:
            raise _tarjeta_no_encontrada()
        agencia_solicitud = repository.agencia_solicitud(conn, id_tarjeta)
        if (agencia_solicitud or tarjeta["id_agencia"]) != agencia:
            raise _tarjeta_no_encontrada()
        actual = _envio(conn, id_tarjeta, tarjeta)
        if (
            tarjeta["estado_actual"] != "Generada"
            or tarjeta["tipo_tarjeta"] != "Debito"
            or actual is None
        ):
            raise problema(
                409, "ENVIO_NO_DISPONIBLE", "La tarjeta no admite un despacho."
            )
        if actual.codigo_seguimiento == codigo and actual.despachado_en:
            return actual
        repository.registrar_despacho(conn, id_tarjeta, codigo)
        resultado = _envio(conn, id_tarjeta, tarjeta)
        if resultado is None:
            raise problema(
                409, "ENVIO_NO_DISPONIBLE", "No hay un envío para la tarjeta."
            )
        return resultado


# TAR-04


def _tipo_evento(anterior: str, nuevo: str) -> str:
    if nuevo == "Activa":
        return "Desbloqueo" if anterior == "Bloqueada" else "Activacion"
    return {"Bloqueada": "Bloqueo", "Anulada": "Anulacion"}.get(nuevo, "CambioEstado")


def credito_cumple_plazo(conn: Connection, fecha_emision: date) -> bool:
    """A-05: la tarjeta de crédito se activa a los 3 días laborables de su emisión."""
    return (
        repository.dias_laborables_desde(conn, fecha_emision)
        >= DIAS_LABORABLES_ACTIVACION_CREDITO
    )


def _sobre_no_guardado() -> HTTPException:
    return problema(503, "SOBRE_PIN_NO_GUARDADO", "No se pudo guardar el sobre de PIN.")


def _generar_offset_y_sobre(
    hsm: Hsm, pan: str, id_tarjeta: int, origen: sobre_pin.OrigenSobre
) -> tuple[str, str, tuple[sobre_pin.ServicioSobres, str] | None]:
    """Débito: el PIN sale del HSM solo para armar el sobre de PIN (TAR-07), que se
    guarda antes de confirmar el Offset. Sin almacén configurado no hay sobre.
    """
    try:
        servicio = sobre_pin.obtener_servicio()
    except sobre_pin.EntidadNoResuelta:
        raise problema(
            403,
            "ENTIDAD_NO_RESUELTA",
            "No se pudo determinar la entidad de la sesión.",
        ) from None
    if servicio is None:
        raise _sobre_no_guardado()
    offset, referencia_pvk, pin = hsm.generar_pin_para_sobre(pan)
    try:
        id_sobre = servicio.preparar(id_tarjeta, pin, origen)
    except sobre_pin.EntidadNoResuelta:
        raise problema(
            403,
            "ENTIDAD_NO_RESUELTA",
            "No se pudo determinar la entidad de la sesión.",
        ) from None
    except sobre_pin.AlmacenNoDisponible as exc:
        logger.error(
            "tarjetas: no se pudo guardar el sobre de PIN id_tarjeta=%s error=%s",
            id_tarjeta,
            exc,
        )
        raise _sobre_no_guardado() from None
    finally:
        del pin
    return offset, referencia_pvk, (servicio, id_sobre)


def _generar_pin(
    conn_seguridad: Connection,
    id_tarjeta: int,
    tipo_tarjeta: str,
    hsm: Hsm,
    origen: sobre_pin.OrigenSobre,
) -> None:
    """Asigna el PIN con limites SQL; conserva el sobre original de TAR-07."""
    confirmando = False
    sobre: tuple[sobre_pin.ServicioSobres, str] | None = None
    with limitar_sql_pin(conn_seguridad):
        try:
            pan = pan_de_prueba(conn_seguridad, id_tarjeta, hsm)
            try:
                if tipo_tarjeta == "Debito":
                    offset, referencia_pvk, sobre = _generar_offset_y_sobre(
                        hsm, pan, id_tarjeta, origen
                    )
                else:
                    offset, referencia_pvk = hsm.generar_pin(pan)
            except ErrorHsm as exc:
                raise _error_hsm(exc, "HSM_NO_DISPONIBLE") from None
            finally:
                del pan
            repository.guardar_pin_generado(
                conn_seguridad,
                id_tarjeta,
                offset,
                referencia_pvk,
                requiere_cambio=tipo_tarjeta == "Debito",
            )
            confirmando = True
            conn_seguridad.commit()
        except PinVersionNoDisponible:
            rollback_seguro(conn_seguridad)
            if sobre is not None:
                sobre[0].descartar(id_tarjeta, sobre[1])
            raise error_asignacion() from None
        except ERRORES_SQL as exc:
            rollback_seguro(conn_seguridad)
            if sobre is not None:
                # Compensacion original de TAR-07; no confirma el resultado SQL.
                sobre[0].descartar(id_tarjeta, sobre[1])
            if confirmando:
                descartar_conexion(conn_seguridad)
            raise error_asignacion(exc, ambiguo=confirmando) from None
        except BaseException:
            rollback_seguro(conn_seguridad)
            raise


def cambiar_estado(
    conn: Connection,
    conn_seguridad: Connection,
    id_tarjeta: int,
    payload: TarjetaEstadoUpdate,
    usuario: int,
    ip: str | None,
    *,
    funciones: Collection[str],
    tiene_solicitud: Callable[[Connection, int], bool] | None = None,
) -> Tarjeta:
    """Cambia el estado según Tarjeta.TransicionEstado (A-05).

    Aprobar genera el PIN en el HSM. Su Offset se confirma en SeguridadDB antes que el
    estado en CooperativaDB: si esta falla, la tarjeta sigue Solicitada (inutilizable)
    y repetir la aprobación genera un PIN nuevo que reemplaza al anterior.
    """
    destino = payload.estado
    aprobar = destino == "Aprobada"
    evento = "TAR_APROBADA" if aprobar else "TAR_ESTADO"
    with (
        _auditado(
            "UPDATE",
            "Tarjeta.Tarjeta",
            f"{evento}: cambio de estado a {destino}",
            id_tarjeta,
            usuario,
            ip,
        ),
        limitar_sql_pin(conn) if aprobar else nullcontext(),
        _transaccion(conn, asignacion_pin=aprobar),
    ):
        resultado = _cambiar_estado_en_transaccion(
            conn,
            conn_seguridad,
            id_tarjeta,
            payload,
            usuario,
            ip,
            funciones,
            tiene_solicitud,
        )

    logger.info(
        "tarjetas: estado id_tarjeta=%s destino=%s usuario=%s",
        id_tarjeta,
        resultado.estado_actual,
        usuario,
    )
    return resultado


def _cambiar_estado_en_transaccion(
    conn: Connection,
    conn_seguridad: Connection,
    id_tarjeta: int,
    payload: TarjetaEstadoUpdate,
    usuario: int,
    ip: str | None,
    funciones: Collection[str],
    tiene_solicitud: Callable[[Connection, int], bool] | None = None,
) -> Tarjeta:
    actual = repository.obtener_tarjeta(conn, id_tarjeta, bloquear=True)
    if actual is None:
        raise _tarjeta_no_encontrada()
    anterior, destino = actual["estado_actual"], payload.estado
    if (
        anterior == "Solicitada"
        and destino in {"Aprobada", "Anulada"}
        and tiene_solicitud is not None
        and tiene_solicitud(conn, id_tarjeta)
    ):
        raise problema(
            409, "APROBACION_REQUERIDA", "Resuelva la solicitud desde Aprobaciones."
        )
    if not repository.existe_transicion(conn, anterior, destino):
        raise problema(
            409, "TRANSICION_INVALIDA", "El cambio de estado no está permitido."
        )
    entregar = anterior == "Generada" and destino == "Activa"
    _validar_estado(conn, id_tarjeta, actual, payload, usuario, funciones)
    if destino == "Activa" and not actual["pin_asignado"]:
        raise problema(
            409, "PIN_NO_ASIGNADO", "Asigne un PIN antes de activar la tarjeta."
        )
    if entregar and (id_anterior := actual.get("id_tarjeta_reemplazada")) is not None:
        anterior_vinculada = repository.obtener_tarjeta(
            conn, id_anterior, bloquear=True
        )
        if (
            anterior_vinculada is None
            or anterior_vinculada["id_cuenta"] != actual["id_cuenta"]
        ):
            raise problema(
                409,
                "TARJETA_REEMISION_INCOMPATIBLE",
                "Revise el vínculo de la tarjeta anterior.",
            )
        ciclo.cancelar_anterior(conn, anterior_vinculada, "Renovacion", usuario, ip)
    aprobar = destino == "Aprobada"
    if aprobar:
        _generar_pin(
            conn_seguridad,
            id_tarjeta,
            actual["tipo_tarjeta"],
            _hsm("HSM_NO_DISPONIBLE"),
            "Aprobacion",
        )
        # El estado y el comprobante de la cola comparten la transacción de CooperativaDB.
        repository.actualizar_estado(
            conn, id_tarjeta, "Aprobada", resolucion=True, pin_asignado=True
        )
        destino = "Generada"
    repository.actualizar_estado(
        conn,
        id_tarjeta,
        destino,
        resolucion=anterior == "Solicitada" and not aprobar,
        emision=destino == "Generada",
        motivo=payload.codigo_motivo,
        entrega=entregar,
    )
    repository.insertar_historial(
        conn,
        id_tarjeta,
        _tipo_evento(anterior, destino),
        anterior,
        destino,
        payload.motivo,
        usuario,
        ip,
    )
    if aprobar:
        repository.insertar_historial(
            conn,
            id_tarjeta,
            "CambioPin",
            None,
            None,
            DESCRIPCION_PIN_GENERADO,
            usuario,
            ip,
        )
    fila = repository.obtener_tarjeta(conn, id_tarjeta)
    if fila is None:  # pragma: no cover
        raise RuntimeError("La tarjeta actualizada no se encontró")
    return Tarjeta(**fila, envio=_envio(conn, id_tarjeta, fila))


def aprobar_solicitud_en_cola(
    conn: Connection, conn_seguridad: Connection, id_tarjeta: int, aprobador: int
) -> None:
    with limitar_sql_pin(conn):
        _cambiar_estado_en_transaccion(
            conn,
            conn_seguridad,
            id_tarjeta,
            TarjetaEstadoUpdate(
                estado="Aprobada", motivo="Solicitud aprobada desde Aprobaciones"
            ),
            aprobador,
            None,
            (APROBAR_SOLICITUD_TARJETA,),
        )


def exigir_segunda_persona_de_tarjeta(
    conn: Connection, id_tarjeta: int, usuario: int
) -> None:
    actual = repository.obtener_tarjeta(conn, id_tarjeta)
    if actual is None:
        raise _tarjeta_no_encontrada()
    _exigir_segunda_persona(usuario, actual["creado_por"])


def descartar_solicitud_en_cola(
    conn: Connection, id_tarjeta: int, actor: int, motivo: str
) -> None:
    actual = repository.obtener_tarjeta(conn, id_tarjeta, bloquear=True)
    if actual is None:
        raise _tarjeta_no_encontrada()
    _exigir_segunda_persona(actor, actual["creado_por"])
    if actual["estado_actual"] == "Anulada":
        return
    if actual["estado_actual"] != "Solicitada" or not repository.existe_transicion(
        conn, "Solicitada", "Anulada"
    ):
        raise problema(409, "TRANSICION_INVALIDA", "La tarjeta no admite el rechazo.")
    repository.actualizar_estado(conn, id_tarjeta, "Anulada", resolucion=True)
    repository.insertar_historial(
        conn,
        id_tarjeta,
        "Anulacion",
        "Solicitada",
        "Anulada",
        motivo,
        actor,
        None,
    )


def anular_por_baja_cliente(
    conn: Connection, id_cliente: int, solicitante: int, id_solicitud: int, ip: str
) -> None:
    """Anula tarjetas pendientes dentro de la transacción de baja del titular."""
    contexto = ContextoAuditoria(
        origen=ip, correlacion=trace_id_actual.get() or "", canal="SISTEMA"
    )
    for tarjeta in repository.anular_pendientes_por_baja_cliente(conn, id_cliente):
        id_tarjeta = tarjeta["id_tarjeta"]
        anterior = tarjeta["estado_anterior"]
        repository.insertar_historial(
            conn,
            id_tarjeta,
            "Anulacion",
            anterior,
            "Anulada",
            MOTIVO_BAJA_CLIENTE,
            solicitante,
            ip,
        )
        encolar(
            conn,
            "TAR_ANULADA_BAJA_CLIENTE",
            None,
            id_solicitud,
            tarjeta["id_agencia"],
            contexto,
            cambios={
                "antes": {"estado": anterior},
                "despues": {"estado": "Anulada"},
                "motivo": MOTIVO_BAJA_CLIENTE,
            },
            tabla="Tarjeta.Tarjeta",
            objetivo=str(id_tarjeta),
        )


def _exigir_aprobacion(
    funciones: Collection[str], funcion: str, usuario: int, solicitante: int | None
) -> None:
    if funcion not in funciones:
        raise problema(403, "SIN_PERMISO_APROBACION", "Falta el acceso de aprobación.")
    _exigir_segunda_persona(usuario, solicitante)


def _exigir_segunda_persona(usuario: int, solicitante: int | None) -> None:
    if solicitante is None or usuario == solicitante:
        raise problema(
            403, "AUTOAPROBACION_NO_PERMITIDA", "Debe resolver otra persona."
        )


def _validar_estado(
    conn: Connection,
    id_tarjeta: int,
    actual: dict[str, Any],
    datos: TarjetaEstadoUpdate,
    usuario: int,
    funciones: Collection[str],
) -> None:
    origen, destino = actual["estado_actual"], datos.estado
    if destino in {"Aprobada", "Anulada"}:
        _exigir_aprobacion(
            funciones, APROBAR_SOLICITUD_TARJETA, usuario, actual["creado_por"]
        )
    if destino == "Aprobada" and (
        origen != "Solicitada"
        or actual["tipo_tarjeta"] != "Debito"
        or not repository.existe_transicion(conn, "Aprobada", "Generada")
    ):
        raise problema(409, "TRANSICION_INVALIDA", "La tarjeta no admite aprobación.")
    if destino == "Bloqueada" and datos.codigo_motivo is None:
        raise problema(422, "MOTIVO_REQUERIDO", "Seleccione un motivo de bloqueo.")
    if (
        datos.codigo_motivo is not None
        and datos.codigo_motivo
        not in repository.motivos_estado_vigentes(conn, ciclo.hoy())
    ):
        raise problema(422, "MOTIVO_INVALIDO", "El motivo de estado no es válido.")

    if origen == "Bloqueada" and destino == "Activa":
        motivo = actual.get("motivo_estado")
        regla = repository.motivo_estado(conn, motivo) if motivo else None
        ultimo = repository.ultimo_bloqueo(conn, id_tarjeta)
        bloqueo_pin = motivo is None and ultimo is not None and ultimo["bloqueo_pin"]
        if motivo in {"PERDIDA", "ROBO"}:
            raise problema(
                409, "REPOSICION_REQUERIDA", "Solicite la reposición de la tarjeta."
            )
        if not bloqueo_pin and (regla is None or not regla["permite_desbloqueo"]):
            raise problema(
                409, "DESBLOQUEO_NO_PERMITIDO", "El motivo impide el desbloqueo."
            )
        _exigir_aprobacion(
            funciones,
            APROBAR_DESBLOQUEO_TARJETA,
            usuario,
            ultimo["realizado_por"] if ultimo else None,
        )
    if origen == "Generada" and destino == "Activa":
        if actual["tipo_tarjeta"] != "Debito":
            raise problema(
                409, "TRANSICION_INVALIDA", "La tarjeta no admite la entrega."
            )
        if not datos.documento_verificado:
            raise problema(
                422, "DOCUMENTO_REQUERIDO", "Confirme la identidad del titular."
            )
        if not actual.get("sobre_descargado_en"):
            raise problema(
                409, "SOBRE_PIN_PENDIENTE", "Descargue primero el sobre de PIN."
            )
        envio = _envio(conn, id_tarjeta, actual)
        if envio is not None and envio.despachado_en is None:
            raise problema(409, "ENVIO_NO_DESPACHADO", "Registre primero el despacho.")


# TAR-05


def regenerar_pin(
    conn: Connection,
    conn_seguridad: Connection,
    id_tarjeta: int,
    usuario: int,
    ip: str | None,
) -> None:
    """Reposición del PIN: el HSM genera uno nuevo (nadie lo conoce).

    Reinicia los intentos y desbloquea el PIN, sin cambiar el estado de la tarjeta.
    El Offset se confirma primero en SeguridadDB; si luego falla CooperativaDB, el PIN
    nuevo ya rige y se puede repetir la operación.
    """
    with (
        _auditado(
            "UPDATE",
            "Tarjeta.Tarjeta",
            "TAR_PIN_REGENERADO",
            id_tarjeta,
            usuario,
            ip,
        ),
        limitar_sql_pin(conn),
    ):
        try:
            actual = repository.obtener_tarjeta(conn, id_tarjeta, bloquear=True)
            if actual is None:
                raise _tarjeta_no_encontrada()
            if actual["estado_actual"] not in _ESTADOS_CON_PIN:
                raise problema(
                    409,
                    "PIN_NO_PERMITIDO",
                    "La tarjeta no admite PIN en su estado actual.",
                )
            _generar_pin(
                conn_seguridad,
                id_tarjeta,
                actual["tipo_tarjeta"],
                _hsm("HSM_NO_DISPONIBLE"),
                "Regeneracion",
            )
        except ERRORES_SQL as exc:
            _rollback(conn_seguridad, conn)
            raise error_asignacion(exc) from None
        except BaseException:
            _rollback(conn_seguridad, conn)
            raise

        try:
            repository.marcar_pin_asignado(conn, id_tarjeta)
            repository.insertar_historial(
                conn,
                id_tarjeta,
                "CambioPin",
                None,
                None,
                DESCRIPCION_PIN_REGENERADO,
                usuario,
                ip,
            )
            eventos.pin_cambiado(conn, id_tarjeta)
            conn.commit()
        except ERRORES_SQL:
            rollback_seguro(conn)
            logger.error(
                "tarjetas: registro de regeneracion no confirmado id_tarjeta=%s",
                id_tarjeta,
            )
            raise problema(
                503,
                "PIN_ASIGNACION_NO_CONFIRMADA",
                "El PIN se confirmó en SeguridadDB, pero no se pudo confirmar "
                "el registro asociado. Requiere reconciliación.",
            ) from None

    logger.info(
        "tarjetas: pin regenerado id_tarjeta=%s usuario=%s", id_tarjeta, usuario
    )


# TAR-07


def entregar_sobre_pin(
    conn: Connection, id_tarjeta: int, usuario: int, ip: str | None
) -> bytes:
    """Entrega el sobre de PIN una sola vez: queda Entregado y sin contenido."""
    with (
        _auditado(
            "SELECT", "Tarjeta.Tarjeta", "TAR_SOBRE_DESCARGADO", id_tarjeta, usuario, ip
        ),
        _transaccion(conn),
    ):
        tarjeta = repository.obtener_tarjeta(conn, id_tarjeta, bloquear=True)
        if tarjeta is None:
            raise _tarjeta_no_encontrada()
        if (
            tarjeta["tipo_tarjeta"] != "Debito"
            or tarjeta["estado_actual"] not in _ESTADOS_CON_PIN
            or not tarjeta["pin_asignado"]
        ):
            raise problema(
                404, "SOBRE_PIN_NO_DISPONIBLE", "La tarjeta no tiene un sobre vigente."
            )
        try:
            servicio = sobre_pin.obtener_servicio()
        except sobre_pin.EntidadNoResuelta:
            raise problema(
                403,
                "ENTIDAD_NO_RESUELTA",
                "No se pudo determinar la entidad de la sesión.",
            ) from None
        if servicio is None:
            raise problema(
                503,
                "SOBRE_PIN_ALMACEN_NO_DISPONIBLE",
                "El almacén de sobres de PIN no está disponible.",
            )
        try:
            pdf = servicio.entregar(id_tarjeta, usuario)
        except sobre_pin.EntidadNoResuelta:
            raise problema(
                403,
                "ENTIDAD_NO_RESUELTA",
                "No se pudo determinar la entidad de la sesión.",
            ) from None
        except sobre_pin.SobreYaEntregado:
            raise problema(
                409,
                "SOBRE_PIN_ENTREGADO",
                "El sobre de PIN ya se entregó; regenere el PIN para emitir otro.",
            ) from None
        except sobre_pin.SobreNoDisponible:
            raise problema(
                404,
                "SOBRE_PIN_NO_DISPONIBLE",
                "La tarjeta no tiene un sobre de PIN pendiente.",
            ) from None
        except sobre_pin.AlmacenNoDisponible as exc:
            logger.error(
                "tarjetas: almacén de sobres no disponible id_tarjeta=%s error=%s",
                id_tarjeta,
                exc,
            )
            raise problema(
                503,
                "SOBRE_PIN_ALMACEN_NO_DISPONIBLE",
                "El almacén de sobres de PIN no está disponible.",
            ) from None
        repository.marcar_sobre_descargado(conn, id_tarjeta)
    logger.info(
        "tarjetas: sobre de PIN entregado id_tarjeta=%s usuario=%s",
        id_tarjeta,
        usuario,
    )
    return pdf


def construir_pin_block_prueba(
    conn: Connection, conn_seguridad: Connection, id_tarjeta: int, pin: SecretStr
) -> PinBlockPrueba:
    """Simula el PIN pad (componente seguro de captura) para probar TAR-05 y ATM-01."""
    if not repository.existe_tarjeta(conn, id_tarjeta):
        raise _tarjeta_no_encontrada()
    hsm = _hsm("HSM_NO_DISPONIBLE")
    pan = pan_de_prueba(conn_seguridad, id_tarjeta, hsm)
    try:
        bloque, referencia = hsm.construir_pin_block(pin.get_secret_value(), pan)
    except ErrorHsm as exc:
        raise _error_hsm(exc, "HSM_NO_DISPONIBLE") from None
    finally:
        del pan
    return PinBlockPrueba(encrypted_pin_block=bloque, key_reference=referencia)


# TAR-06


def _evento(fila: dict[str, Any]) -> TarjetaHistorial:
    """En CambioPin la respuesta lleva resultado y origen en lugar de motivo."""
    es_pin = fila["tipo_evento"] == "CambioPin"
    return TarjetaHistorial(
        id_historial=fila["id_historial"],
        id_tarjeta=fila["id_tarjeta"],
        tipo_evento=fila["tipo_evento"],
        estado_anterior=fila["estado_anterior"],
        estado_nuevo=fila["estado_nuevo"],
        motivo=None if es_pin else fila["descripcion"],
        resultado="COMPLETADO" if es_pin else None,
        origen=ORIGEN_PIN.get(fila["descripcion"] or "") if es_pin else None,
        fecha_cambio=fila["fecha_evento"].replace(tzinfo=_ZONA_BD),
        realizado_por=fila["realizado_por"],
    )


def obtener_historial(
    conn: Connection,
    id_tarjeta: int,
    page: int,
    page_size: int,
    sort: str | None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
) -> PageTarjetaHistorial:
    campo, direccion = _ordenamiento(
        sort, repository.CAMPOS_ORDEN_HISTORIAL, ("fechaCambio", "desc")
    )
    if fecha_desde and fecha_hasta and fecha_desde > fecha_hasta:
        raise problema(
            400,
            "RANGO_FECHAS_INVALIDO",
            "fechaDesde no puede ser mayor que fechaHasta.",
        )
    with _transaccion(conn):
        if not repository.existe_tarjeta(conn, id_tarjeta):
            raise _tarjeta_no_encontrada()
        filas, total = repository.listar_historial(
            conn,
            id_tarjeta,
            fecha_desde,
            fecha_hasta,
            campo,
            direccion,
            page,
            page_size,
        )
    return PageTarjetaHistorial(
        items=[_evento(fila) for fila in filas],
        page=page,
        page_size=page_size,
        total=total,
    )
