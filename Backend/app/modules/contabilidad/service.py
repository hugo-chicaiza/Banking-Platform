import logging
import re
from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from app.core.api.errors import problema, traducir_error_bd
from app.core.security.auth import Usuario
from app.core.security.operador import RegistroAuditado, auditar
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.contabilidad import asientos_manuales, libros, repository
from app.modules.contabilidad.schemas import (
    AsientoManual,
    CuentaContableCrear,
    CuentaContableEditar,
    CuentaContableEstado,
    MotivoAsientoManual,
)

log = logging.getLogger(__name__)

# Ecuador continental: UTC-5 todo el año (sin horario de verano). El servidor de la
# API puede correr en UTC, pero la hora de corte (19:00) es hora local de Ecuador.
ZONA_ECUADOR = timezone(timedelta(hours=-5))

_FECHA_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def ahora_ecuador() -> datetime:
    """Hora actual de Ecuador, sin zona (como la compara la función de la DB)."""
    return datetime.now(ZONA_ECUADOR).replace(tzinfo=None)


def _hora_ecuador(fecha_hora: datetime) -> datetime:
    """Una fecha sin zona ya es hora local de Ecuador; con zona, se convierte antes de
    pasarla al datetime2 de SQL Server."""
    if fecha_hora.utcoffset() is None:
        return fecha_hora
    return fecha_hora.astimezone(ZONA_ECUADOR).replace(tzinfo=None)


def _exigir_calendario(id_fecha: int | None, fecha_hora: datetime) -> int:
    if id_fecha is None:
        # Alerta operativa: hay que cargar más fechas en Contabilidad.FechaContable.
        log.error(
            "ALERTA calendario contable sin fechas para %s (DB 51016)", fecha_hora
        )
        raise problema(
            500,
            "CALENDARIO_SIN_FECHA",
            "El calendario contable no tiene fechas cargadas para este período",
        )
    return id_fecha


def resolver_id_fecha_contable(conn: Connection, fecha_hora: datetime) -> int:
    """IdFechaContable al que pertenece `fecha_hora`, solo para consultar (AC-02).

    Aplica el calendario y la hora de corte sin reimplementar la regla. No mira si el
    día se está cerrando: lo que se registra en ese día usa `fijar_fecha_contable`.

    Raises:
        HTTPException 500 CALENDARIO_SIN_FECHA si el calendario no cubre el período.
    """
    fecha_hora = _hora_ecuador(fecha_hora)
    return _exigir_calendario(
        repository.id_fecha_contable(conn, fecha_hora), fecha_hora
    )


def fijar_fecha_contable(conn: Connection, fecha_hora: datetime) -> int:
    """IdFechaContable en el que se registra una operación hecha en `fecha_hora`.

    Punto de entrada para que los módulos (caja, ATM, créditos) registren cada operación
    en el día correcto. Si ese día se está cerrando o ya se cerró, da el siguiente día
    contable, y lo retiene hasta el fin de la transacción: el cierre espera a la
    operación y la operación no se rechaza por el cierre (PAR-I03, #868). Se llama una
    vez por operación, dentro de su transacción, y el resultado se pasa a cada escritura.

    Raises:
        HTTPException 500 CALENDARIO_SIN_FECHA si el calendario no cubre el período.
    """
    if not conn.in_transaction():
        raise RuntimeError("La fecha contable se fija dentro de la transacción.")
    fecha_hora = _hora_ecuador(fecha_hora)
    return _exigir_calendario(
        repository.fijar_dia_contable(conn, fecha_hora), fecha_hora
    )


def obtener_fecha_contable(conn: Connection, fecha: str) -> dict[str, Any]:
    """CON-01: fila del calendario contable de un día calendario (YYYY-MM-DD).

    Raises:
        HTTPException 400 FECHA_INVALIDA
        HTTPException 404 FECHA_NO_ENCONTRADA
    """
    try:
        if not _FECHA_RE.match(fecha):
            raise ValueError(fecha)
        dia = date.fromisoformat(fecha)
    except ValueError:
        raise problema(
            400, "FECHA_INVALIDA", "La fecha debe tener el formato YYYY-MM-DD"
        ) from None

    fila = repository.obtener_por_fecha(conn, dia)
    if fila is None:
        raise problema(
            404, "FECHA_NO_ENCONTRADA", "El calendario contable no tiene esa fecha"
        )
    return fila


def obtener_fecha_contable_actual(conn: Connection) -> dict[str, Any]:
    """CON-02: fecha contable vigente ahora (según la hora de corte).

    Raises:
        HTTPException 500 CALENDARIO_SIN_FECHA
    """
    return _fila_calendario(conn, resolver_id_fecha_contable(conn, ahora_ecuador()))


def fijar_fecha_contable_actual(conn: Connection) -> dict[str, Any]:
    """Como `obtener_fecha_contable_actual`, para registrar en ese día: lo fija."""
    return _fila_calendario(conn, fijar_fecha_contable(conn, ahora_ecuador()))


def _fila_calendario(conn: Connection, id_fecha: int) -> dict[str, Any]:
    fila = repository.obtener_por_id(conn, id_fecha)
    if fila is None:
        # La función devolvió un id que no existe: inconsistencia del calendario.
        log.error(
            "ALERTA IdFechaContable %s devuelto por la función no existe", id_fecha
        )
        raise problema(
            500,
            "CALENDARIO_SIN_FECHA",
            "El calendario contable no tiene fechas cargadas para este período",
        )
    return fila


def listar_cuentas_contables(
    conn: Connection, q: str | None, imputable: bool | None
) -> list[dict[str, Any]]:
    """CON-03: plan de cuentas con filtro por texto (código o nombre) y por imputable.

    La jerarquía se expresa con idCuentaSuperior; el front arma el árbol. El estado
    de la DB (bit) se publica como "Activo"/"Inactivo".
    """
    return [
        {**fila, "estado": "Activo" if fila["estado"] else "Inactivo"}
        for fila in repository.listar_cuentas_contables(conn, q, imputable)
    ]


# #206 · Alta, edición, estado y baja de cuentas, todas con lógica. Aún no hay flujo
# de aprobación (202); si el alta pasa por aprobación, la baja irá con ella.

_TABLA_CUENTAS = "Contabilidad.CuentasContables"
_DUPLICADO_RE = re.compile(r"\((2627|2601)\)")
# THROW de trg_CuentasContables_PadreNoImputable cuando el código no corresponde al
# padre. El 51100 (padre imputable) no tiene código propio en el contrato: lo
# traduce traducir_error_bd (422 DB_51100, mensaje genérico).
_CODIGO_PADRE_BD = 56010
_DB_NUMERO_RE = re.compile(r"\((\d+)\) \(SQL\w+\)")


def _subcuenta_de_ultimo_nivel(
    conn: Connection, padre: dict[str, Any], codigo: str
) -> bool:
    """E3-05: el CUC permite "adicionar dígitos a las subcuentas de los últimos niveles"
    cuando el catálogo no trae ese nivel. Una cuenta de 4 dígitos sin hijas (p. ej. 2105)
    admite una subcuenta de 6; las que ya tienen subcuentas del regulador, no."""
    return (
        len(padre["codigo_cuenta"]) == 4
        and len(codigo) == 6
        and not repository.tiene_hijas(conn, padre["id_cuenta_contable"])
    )


def _codigo_no_corresponde() -> HTTPException:
    return problema(
        422,
        "CODIGO_NO_CORRESPONDE_AL_PADRE",
        "El código no corresponde a la cuenta superior.",
    )


def _codigo_duplicado() -> HTTPException:
    return problema(409, "CODIGO_DUPLICADO", "Ya existe una cuenta con ese código.")


def _padre_con_movimientos() -> HTTPException:
    return problema(
        409,
        "CUENTA_SUPERIOR_CON_MOVIMIENTOS",
        "La cuenta superior tiene movimientos o saldo.",
    )


def _cuenta_respuesta(fila: dict[str, Any]) -> dict[str, Any]:
    """Fila de la BD -> CuentaContable de CON-03 (estado bit como Activo/Inactivo)."""
    respuesta = {k: v for k, v in fila.items() if k != "es_cuenta_valuacion"}
    respuesta["estado"] = "Activo" if fila["estado"] else "Inactivo"
    return respuesta


def _error_bd_cuenta(exc: DBAPIError) -> HTTPException:
    """Errores de la BD al escribir una cuenta -> códigos del contrato.

    Solo se lee exc.orig para sacar el número; str(exc) trae SQL y parámetros.
    """
    original = str(exc.orig)
    if _DUPLICADO_RE.search(original):
        return _codigo_duplicado()
    if "CK_CuentasContables_InactivaSinSaldo" in original:
        return _cuenta_con_saldo()
    numeros = {int(n) for n in _DB_NUMERO_RE.findall(original)}
    if _CODIGO_PADRE_BD in numeros:
        return _codigo_no_corresponde()
    return traducir_error_bd(exc)


def crear_cuenta_contable(
    conn: Connection, usuario: Usuario, ip: str, datos: CuentaContableCrear
) -> dict[str, Any]:
    """Alta de una cuenta auxiliar bajo `idCuentaSuperior`; 201 con la cuenta.

    Valida en este orden: el padre existe, el código empieza con el del padre, el
    código amplía un nivel admitido y el código no existe. Hereda del padre la
    naturaleza y si es cuenta de valuación; el elemento CUC y el tipo salen solos
    del código. Entra con Estado = 1 y Saldo = 0.

    Una cuenta con hijas no puede ser imputable (trigger de la BD, THROW 51100). Si
    el padre es imputable y no tiene movimientos ni saldo, en la misma transacción
    se pone EsImputable = 0 en el padre y luego se inserta la hija; la auditoría
    registra `padre_desmarcado=<id>`. Si el padre ya no es imputable, no se toca.

    Raises:
        HTTPException 404 CUENTA_SUPERIOR_NO_ENCONTRADA
        HTTPException 422 CODIGO_NO_CORRESPONDE_AL_PADRE
        HTTPException 409 CODIGO_DUPLICADO (también si otra petición gana la carrera)
        HTTPException 409 CUENTA_SUPERIOR_CON_MOVIMIENTOS (padre imputable con
            movimientos o saldo distinto de 0)
    """
    codigo = datos.codigo_cuenta
    with auditar(
        "CON_CUENTA_CREADA",
        _TABLA_CUENTAS,
        usuario,
        ip,
        f"padre={datos.id_cuenta_superior}",
    ) as auditado:
        try:
            with conn.begin():
                padre = repository.bloquear_cuenta(conn, datos.id_cuenta_superior)
                if padre is None:
                    raise problema(
                        404,
                        "CUENTA_SUPERIOR_NO_ENCONTRADA",
                        "La cuenta superior no existe.",
                    )
                if not codigo.startswith(padre["codigo_cuenta"]):
                    raise _codigo_no_corresponde()
                nivel_padre = len(padre["codigo_cuenta"])
                niveles_auxiliares = ((4, 8), (6, 8), (8, 10))
                if (nivel_padre, len(codigo)) not in niveles_auxiliares and not (
                    _subcuenta_de_ultimo_nivel(conn, padre, codigo)
                ):
                    raise _codigo_no_corresponde()
                if repository.existe_codigo(conn, codigo):
                    raise _codigo_duplicado()
                desmarcar = bool(padre["es_imputable"])
                if desmarcar:
                    if padre["saldo"] != 0 or repository.tiene_movimientos(
                        conn, padre["id_cuenta_contable"]
                    ):
                        raise _padre_con_movimientos()
                    repository.desmarcar_imputable(conn, padre["id_cuenta_contable"])
                id_cuenta = repository.insertar_cuenta(
                    conn,
                    {
                        "codigo": codigo,
                        "nombre": datos.nombre_cuenta,
                        "naturaleza": padre["naturaleza"],
                        "id_superior": padre["id_cuenta_contable"],
                        "imputable": 1 if datos.es_imputable else 0,
                        "valuacion": 1 if padre["es_cuenta_valuacion"] else 0,
                    },
                )
                auditado.id_registro = str(id_cuenta)
                if desmarcar:
                    auditado.detalle = (
                        f"padre_desmarcado={padre['id_cuenta_contable']}"
                        " padre_es_imputable=1->0"
                    )
                fila = repository.obtener_cuenta(conn, id_cuenta)
                if fila is None:
                    raise problema(500, "ERROR_INTERNO", "Error interno del servidor.")
                respuesta = _cuenta_respuesta(fila)
                auditado.confirmar(conn)
        except DBAPIError as exc:
            raise _error_bd_cuenta(exc) from None
        return respuesta


# Largos de código de un auxiliar de la cooperativa. Los niveles 1, 2, 4 y 6 son
# estructura del catálogo SEPS aunque no tengan EsCatalogoRegulador: la edición y la
# baja solo tocan auxiliares de 8 o 10 dígitos (los que crea el alta).
_LARGOS_AUXILIAR = (8, 10)


def _es_auxiliar(codigo: str) -> bool:
    return len(codigo) in _LARGOS_AUXILIAR


def editar_cuenta_contable(
    conn: Connection,
    id_cuenta: int,
    datos: CuentaContableEditar,
    actor: int,
    registro: RegistroAuditado | None = None,
) -> dict[str, Any]:
    """Renombra un auxiliar conservando su identidad y trazabilidad."""
    with conn.begin():
        cuenta = (
            conn.execute(
                text("""
            SELECT CodigoCuenta, EsCatalogoRegulador
            FROM Contabilidad.CuentasContables WITH (UPDLOCK,HOLDLOCK)
            WHERE IdCuentaContable=:id
        """),
                {"id": id_cuenta},
            )
            .mappings()
            .one_or_none()
        )
        if cuenta is None:
            raise problema(404, "CUENTA_NO_ENCONTRADA", "La cuenta no existe.")
        if cuenta["EsCatalogoRegulador"] or not _es_auxiliar(cuenta["CodigoCuenta"]):
            raise problema(
                409,
                "CUENTA_DEL_REGULADOR",
                "Edite el catálogo mediante una importación.",
            )
        conn.execute(
            text("""
            UPDATE Contabilidad.CuentasContables
            SET NombreCuenta=:nombre, ModificadoPor=:actor, FechaModificacion=SYSDATETIME()
            WHERE IdCuentaContable=:id AND NombreCuenta COLLATE Latin1_General_100_BIN2<>:nombre
        """),
            {"id": id_cuenta, "actor": actor, "nombre": datos.nombre_cuenta},
        )
        recargadas = listar_cuentas_contables(conn, cuenta["CodigoCuenta"], None)
        respuesta = next(
            fila for fila in recargadas if fila["id_cuenta_contable"] == id_cuenta
        )
        if registro is not None:
            registro.confirmar(conn)
        return respuesta


def _cuenta_con_saldo() -> HTTPException:
    return problema(
        409, "CUENTA_CON_SALDO", "No se puede desactivar una cuenta con saldo."
    )


def cambiar_estado_cuenta_contable(
    conn: Connection,
    usuario: Usuario,
    ip: str,
    id_cuenta: int,
    datos: CuentaContableEstado,
) -> dict[str, Any]:
    """Activa o desactiva la cuenta; 200 con la cuenta.

    Desactivar exige saldo 0 (la BD lo exige también con
    CK_CuentasContables_InactivaSinSaldo). Activar no tiene bloqueo. Si ya está en
    ese estado, responde la cuenta sin escribir.

    Raises:
        HTTPException 404 CUENTA_NO_ENCONTRADA
        HTTPException 409 CUENTA_CON_SALDO
    """
    activar = datos.estado == "Activo"
    with auditar(
        "CON_CUENTA_ESTADO",
        _TABLA_CUENTAS,
        usuario,
        ip,
        f"cuenta={id_cuenta} estado={datos.estado}",
        id_registro=str(id_cuenta),
    ) as auditado:
        try:
            with conn.begin():
                cuenta = repository.bloquear_cuenta(conn, id_cuenta)
                if cuenta is None:
                    raise problema(
                        404, "CUENTA_NO_ENCONTRADA", "La cuenta contable no existe."
                    )
                if bool(cuenta["estado"]) == activar:
                    auditado.detalle = "sin_cambio"
                    return _cuenta_respuesta(cuenta)
                if not activar and cuenta["saldo"] != 0:
                    raise _cuenta_con_saldo()
                repository.actualizar_estado_cuenta(conn, id_cuenta, activar)
                fila = repository.obtener_cuenta(conn, id_cuenta)
                if fila is None:
                    raise problema(500, "ERROR_INTERNO", "Error interno del servidor.")
                respuesta = _cuenta_respuesta(fila)
                auditado.confirmar(
                    conn, cambios={"antes": bool(cuenta["estado"]), "despues": activar}
                )
        except DBAPIError as exc:
            raise _error_bd_cuenta(exc) from None
        return respuesta


# Error de FK de SQL Server: la fila todavía es referenciada (otra transacción la usó
# entre las validaciones y el DELETE, o una tabla que la baja no consulta).
_REFERENCIA_BD = 547


def _cuenta_en_uso() -> HTTPException:
    return problema(
        409, "CUENTA_EN_USO", "La cuenta tiene movimientos o asientos registrados."
    )


def _error_bd_baja(exc: DBAPIError) -> HTTPException:
    """Errores de la BD al borrar una cuenta: el 547 es CUENTA_EN_USO; el resto, como
    en las demás escrituras de cuentas."""
    numeros = {int(n) for n in _DB_NUMERO_RE.findall(str(exc.orig))}
    if _REFERENCIA_BD in numeros:
        return _cuenta_en_uso()
    return _error_bd_cuenta(exc)


def _validar_baja(conn: Connection, cuenta: dict[str, Any]) -> None:
    """Reglas de la baja física, en el orden del contrato."""
    id_cuenta = cuenta["id_cuenta_contable"]
    if cuenta["es_catalogo_regulador"] or not _es_auxiliar(cuenta["codigo_cuenta"]):
        raise problema(
            409,
            "CUENTA_DEL_REGULADOR",
            "Las cuentas del catálogo del regulador no se eliminan.",
        )
    if repository.tiene_hijas(conn, id_cuenta):
        raise problema(
            409, "CUENTA_CON_SUBCUENTAS", "La cuenta tiene subcuentas registradas."
        )
    if cuenta["saldo"] != 0:
        raise problema(
            409, "CUENTA_CON_SALDO", "No se puede eliminar una cuenta con saldo."
        )
    usos = repository.usos_cuenta(conn, id_cuenta)
    if usos["en_uso"]:
        raise _cuenta_en_uso()
    if usos["parametrizada"]:
        raise problema(
            409,
            "CUENTA_PARAMETRIZADA",
            "La cuenta está configurada en plantillas o productos.",
        )


def _reponer_imputable(conn: Connection, padre: dict[str, Any] | None) -> bool:
    """Contrario del alta: si la cuenta superior queda sin hijas, sin movimientos y
    sin saldo, vuelve a ser imputable. True si se marcó."""
    if padre is None or padre["es_imputable"] or padre["saldo"] != 0:
        return False
    id_padre = padre["id_cuenta_contable"]
    if repository.tiene_hijas(conn, id_padre) or repository.tiene_movimientos(
        conn, id_padre
    ):
        return False
    return repository.marcar_imputable(conn, id_padre) == 1


def eliminar_cuenta_contable(
    conn: Connection, usuario: Usuario, ip: str, id_cuenta: int
) -> None:
    """Borrado físico de una cuenta creada por error y nunca usada; 204.

    Para una cuenta con historia está la baja lógica (PATCH .../estado). Sin
    aprobación, igual que el alta. En una sola transacción: bloquea la cuenta
    superior y luego la cuenta (el mismo orden que el alta), valida, borra y, si la
    superior queda sin hijas, sin movimientos y sin saldo, la vuelve a marcar como
    imputable; la auditoría registra `padre_marcado=<id>`.

    Raises:
        HTTPException 404 CUENTA_NO_ENCONTRADA
        HTTPException 409 CUENTA_DEL_REGULADOR, CUENTA_CON_SUBCUENTAS,
            CUENTA_CON_SALDO, CUENTA_EN_USO (también el 547 de la BD) o
            CUENTA_PARAMETRIZADA
    """
    with auditar(
        "CON_CUENTA_ELIMINADA",
        _TABLA_CUENTAS,
        usuario,
        ip,
        f"cuenta={id_cuenta}",
        id_registro=str(id_cuenta),
    ) as auditado:
        try:
            with conn.begin():
                ubicacion = repository.cuenta_superior_de(conn, id_cuenta)
                id_padre = ubicacion["id_cuenta_superior"] if ubicacion else None
                padre = (
                    repository.bloquear_cuenta(conn, id_padre)
                    if id_padre is not None
                    else None
                )
                cuenta = repository.bloquear_cuenta_baja(conn, id_cuenta)
                if cuenta is None:
                    raise problema(
                        404, "CUENTA_NO_ENCONTRADA", "La cuenta contable no existe."
                    )
                if cuenta["id_cuenta_superior"] != id_padre:
                    # La jerarquía no se edita por la API; por si cambió por otra vía
                    id_padre = cuenta["id_cuenta_superior"]
                    padre = (
                        repository.bloquear_cuenta(conn, id_padre)
                        if id_padre is not None
                        else None
                    )
                _validar_baja(conn, cuenta)
                if repository.eliminar_cuenta(conn, id_cuenta) != 1:
                    raise problema(
                        404, "CUENTA_NO_ENCONTRADA", "La cuenta contable no existe."
                    )
                auditado.detalle = f"codigo={cuenta['codigo_cuenta']}"
                if _reponer_imputable(conn, padre):
                    auditado.detalle += (
                        f" padre_marcado={id_padre} padre_es_imputable=0->1"
                    )
                auditado.confirmar(conn)
        except DBAPIError as exc:
            raise _error_bd_baja(exc) from None


def _texto_filtro(valor: str | None) -> str | None:
    """Origen y estado son texto libre (pueden aparecer valores nuevos): se
    normalizan a mayúsculas sin espacios alrededor, como se guardan en la DB.
    numeroAsiento (dígitos y guiones) pasa por la misma limpieza."""
    if valor is None:
        return None
    normalizado = valor.strip().upper()
    if not normalizado:
        raise problema(
            400, "PARAMETRO_INVALIDO", "Un filtro de la consulta está vacío."
        )
    return normalizado


_IDENTIFICADOR_EN_CONCEPTO = re.compile(
    r"(?P<etiqueta>\b(?:cuenta|cédula|cedula|pan|pin|token)\s*[:=#-]?\s*)"
    r"[0-9]{4,}\b",
    re.IGNORECASE,
)


def concepto_publico(concepto: str) -> str:
    """El concepto sin los números de cuenta, cédula o tarjeta que pueda traer."""
    return _IDENTIFICADOR_EN_CONCEPTO.sub(r"\g<etiqueta>[oculto]", concepto)


def _concepto_publico(fila: dict[str, Any]) -> dict[str, Any]:
    return {**fila, "concepto": concepto_publico(fila["concepto"])}


# #452 (E4-02): tope de días de la consulta de asientos, el mismo del libro mayor
MAX_DIAS_ASIENTOS = libros.MAX_DIAS_MAYOR


def _dia(fecha: str) -> date:
    """`fecha` de CON-04 (texto YYYY-MM-DD) o 400 FECHA_INVALIDA."""
    try:
        if not _FECHA_RE.match(fecha):
            raise ValueError(fecha)
        return date.fromisoformat(fecha)
    except ValueError:
        raise problema(
            400, "FECHA_INVALIDA", "La fecha debe tener el formato YYYY-MM-DD."
        ) from None


def filtros_de_asientos(
    *,
    fecha: str | None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    origen: str | None,
    id_agencia: str | None,
    estado: str | None,
    id_cuenta_contable: int | None = None,
    numero_asiento: str | None = None,
    id_transaccion: int | None = None,
    monto_min: Decimal | None = None,
    monto_max: Decimal | None = None,
    id_usuario: int | None = None,
) -> dict[str, Any]:
    """Valida los filtros de CON-04 y los devuelve como los espera el repositorio. Los
    usan la consulta y la exportación del libro diario (#455).

    Raises:
        HTTPException 400 FECHA_INVALIDA, RANGO_REQUERIDO, RANGO_INVALIDO,
        RANGO_EXCEDIDO, RANGO_MONTO_INVALIDO, PARAMETRO_INVALIDO
    """
    if fecha is not None:
        if fecha_desde is not None or fecha_hasta is not None:
            raise problema(
                400,
                "PARAMETRO_INVALIDO",
                "Use fecha o fechaDesde y fechaHasta, no los dos.",
            )
        fecha_desde = fecha_hasta = _dia(fecha)
    desde, hasta = libros.validar_rango(fecha_desde, fecha_hasta, MAX_DIAS_ASIENTOS)
    if monto_min is not None and monto_max is not None and monto_min > monto_max:
        raise problema(
            400,
            "RANGO_MONTO_INVALIDO",
            "El monto mínimo no puede ser mayor que el máximo.",
        )
    return {
        "fecha_desde": desde,
        "fecha_hasta": hasta,
        "origen": _texto_filtro(origen),
        "id_agencia": id_agencia,
        "estado": _texto_filtro(estado),
        "id_cuenta_contable": id_cuenta_contable,
        "numero_asiento": _texto_filtro(numero_asiento),
        "id_transaccion": id_transaccion,
        "monto_min": monto_min,
        "monto_max": monto_max,
        "id_usuario": id_usuario,
    }


def listar_asientos(
    conn: Connection,
    *,
    fecha: str | None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    origen: str | None,
    id_agencia: str | None,
    estado: str | None,
    id_cuenta_contable: int | None = None,
    numero_asiento: str | None = None,
    id_transaccion: int | None = None,
    monto_min: Decimal | None = None,
    monto_max: Decimal | None = None,
    id_usuario: int | None = None,
    page: int,
    page_size: int,
    sort: str | None,
) -> dict[str, Any]:
    """CON-04: asientos de un rango de fechas, paginados, con filtros opcionales y sort
    de lista blanca, más los totales del periodo (#452).

    El rango es obligatorio (hasta 93 días, ambos días incluidos). `fecha` sigue
    aceptándose como atajo de un solo día, pero no junto con fechaDesde/fechaHasta.
    Sin `sort`, el orden es fechaAsiento desc, idAsientoContable desc. En la lista
    `detalle` va vacío: el detalle completo está en CON-05. Los totales del periodo
    y `cantidad` no cuentan los ANULADO; `total` (paginación) sí.

    Raises:
        HTTPException 400 FECHA_INVALIDA, RANGO_REQUERIDO, RANGO_INVALIDO,
        RANGO_EXCEDIDO, RANGO_MONTO_INVALIDO, ORDEN_INVALIDO, PARAMETRO_INVALIDO
    """
    filtros = filtros_de_asientos(
        fecha=fecha,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        origen=origen,
        id_agencia=id_agencia,
        estado=estado,
        id_cuenta_contable=id_cuenta_contable,
        numero_asiento=numero_asiento,
        id_transaccion=id_transaccion,
        monto_min=monto_min,
        monto_max=monto_max,
        id_usuario=id_usuario,
    )
    campo, direccion = "fechaAsiento", "desc"
    if sort is not None:
        partes = sort.split(",")
        if (
            len(partes) != 2
            or partes[0] not in repository.ORDEN_ASIENTOS
            or partes[1] not in {"asc", "desc"}
        ):
            raise problema(400, "ORDEN_INVALIDO", "El ordenamiento no es válido.")
        campo, direccion = partes

    filas, resumen = repository.listar_asientos(
        conn, filtros, page, page_size, campo, direccion
    )
    return {
        "items": [{**_concepto_publico(fila), "detalle": []} for fila in filas],
        "page": page,
        "page_size": page_size,
        "total": resumen["total"],
        "cantidad": resumen["cantidad"],
        "total_debito_periodo": resumen["total_debito_periodo"],
        "total_credito_periodo": resumen["total_credito_periodo"],
    }


def lineas_de_borrador(asiento: dict[str, Any]) -> bool:
    """E4-04: un asiento manual sin contabilizar ni reversar (BORRADOR,
    PENDIENTE_APROBACION o ANULADO) tiene sus líneas en AsientoManualLinea; llegan a
    MovimientosContables recién al aprobarse. Misma regla que los totales de CON-04."""
    return asiento["origen"] == "MANUAL" and asiento["estado"] not in (
        "CONTABILIZADO",
        "REVERSADO",
    )


def obtener_asiento(conn: Connection, id_asiento: int) -> dict[str, Any]:
    """CON-05: un asiento con sus líneas.

    Las de un asiento contabilizado salen de MovimientosContables, ordenadas por
    IdMovimientoContable. Las de un asiento manual sin contabilizar salen de
    AsientoManualLinea en su orden; `idMovimientoContable` es el id de esa línea,
    `idTransaccion` va en null y `idAgencia` es la de la cabecera.

    Raises:
        HTTPException 404 ASIENTO_NO_ENCONTRADO
    """
    asiento = repository.obtener_asiento(conn, id_asiento)
    if asiento is None:
        raise problema(404, "ASIENTO_NO_ENCONTRADO", "El asiento contable no existe.")
    detalle = (
        repository.lineas_borrador_manual(conn, id_asiento)
        if lineas_de_borrador(asiento)
        else repository.movimientos_asiento(conn, id_asiento)
    )
    if asiento["origen"] == "MANUAL" and not lineas_de_borrador(asiento):
        glosas = repository.glosas_asiento(conn, id_asiento)
        detalle = [
            {**linea, "glosa": glosas.get(linea["id_movimiento_contable"])}
            for linea in detalle
        ]
    return {**_concepto_publico(asiento), "detalle": detalle}


# ---------------------------------------------------------------------------
# E4-04 (#383) · Asientos manuales con aprobación y reverso
# ---------------------------------------------------------------------------
# La cabecera vive en AsientoContable desde el borrador (BORRADOR, totales 0/0 y número
# provisional 'B' + secuencia) con la fecha contable del día en que se crea; esa fecha no
# cambia hasta contabilizar. Las líneas editables quedan en AsientoManualLinea.
# - Alta y edición guardan el borrador aunque esté incompleto o no cuadre: el cuadre y
#   el mínimo de dos líneas se exigen al enviarlo (422 ASIENTO_NO_CUADRA).
# - Los triggers de las líneas (cuenta imputable, 56312) solo corren al aprobar, así que
#   las cuentas se validan aquí al guardar y otra vez al enviar: activas, imputables y
#   sin subcuentas (409 CUENTA_CONTABLE_NO_HABILITADA), no solo automáticas (422
#   CUENTA_SOLO_AUTOMATICA). Día contable y mes abierto (409 PERIODO_CONTABLE_NO_ABIERTO,
#   como el reverso del motor en asientos.py).
# - Solo un borrador MANUAL se edita, se envía o se anula (409 ASIENTO_NO_EDITABLE).
# - La agencia sigue el alcance de CON-04/05 (agencia_consulta_asientos).
# - El envío vuelve a validar todo, exige el cuadre y deja PENDIENTE_APROBACION con la
#   solicitud CON-ASIENTO-MANUAL (asientos_manuales.py); mientras siga en curso, el
#   asiento no se edita ni se anula. Quien envía no aprueba lo propio (403 en
#   /aprobaciones).
# - El reverso (CON-06) pide la solicitud CON-ASIENTO-REVERSO; al aprobarse corre el
#   reverso del motor. Solo se reversa un asiento MANUAL contabilizado (409
#   ASIENTO_DE_OPERACION).

_TABLA_ASIENTOS = "Contabilidad.AsientoContable"
# Triggers de AsientoContable: día no contable (56006), mes cerrado (56007) y día
# cerrado o en cierre (56110, E4-06 #384)
_PERIODO_BD = frozenset({56006, 56007})
_DIA_CERRADO_BD = 56110


def _asiento_no_encontrado() -> HTTPException:
    return problema(404, "ASIENTO_NO_ENCONTRADO", "El asiento contable no existe.")


def _asiento_no_editable() -> HTTPException:
    return problema(
        409, "ASIENTO_NO_EDITABLE", "Solo se modifica un asiento manual en borrador."
    )


def _periodo_no_abierto() -> HTTPException:
    return problema(
        409, "PERIODO_CONTABLE_NO_ABIERTO", "El período contable no está abierto."
    )


def _error_bd_asiento(exc: DBAPIError) -> HTTPException:
    """Una carrera con el cierre del mes o del día la detecta el trigger."""
    numeros = {int(n) for n in _DB_NUMERO_RE.findall(str(exc.orig))}
    if _DIA_CERRADO_BD in numeros:
        return asientos_manuales.error_dia_cerrado()
    if numeros & _PERIODO_BD:
        return _periodo_no_abierto()
    return traducir_error_bd(exc)


def _validar_dia_abierto(conn: Connection, id_fecha: int) -> date:
    """Fecha del día contable si es día contable y su mes está abierto."""
    dia = repository.obtener_por_id(conn, id_fecha)
    if (
        dia is None
        or not dia["es_dia_contable"]
        or not repository.periodo_abierto(conn, dia["fecha"])
    ):
        raise _periodo_no_abierto()
    return dia["fecha"]


def _validar_agencia(conn: Connection, id_agencia: str) -> None:
    if not repository.agencia_activa(conn, id_agencia):
        raise problema(
            422, "AGENCIA_INVALIDA", "La agencia no existe o no está activa."
        )


def validar_cuentas_asiento_manual(
    conn: Connection, ids_cuentas: Iterable[int]
) -> None:
    """Cuentas de un asiento manual: al guardar y al enviar (los triggers de las líneas
    solo corren al aprobar)."""
    from .asientos import cuenta_imputable_ordinaria

    ids = sorted(set(ids_cuentas))
    cuentas = repository.cuentas_asiento_manual(conn, ids)
    if not all(cuenta_imputable_ordinaria(cuentas.get(id_)) for id_ in ids):
        raise problema(
            409,
            "CUENTA_CONTABLE_NO_HABILITADA",
            "Una cuenta no existe, está inactiva, no es imputable o tiene subcuentas.",
        )
    if any(cuentas[id_]["SoloAutomatica"] for id_ in ids):
        raise problema(
            422,
            "CUENTA_SOLO_AUTOMATICA",
            "Una cuenta solo admite asientos automáticos.",
        )


def _lineas_borrador(datos: AsientoManual) -> list[dict[str, Any]]:
    return [
        {
            "orden": orden,
            "cuenta": linea.id_cuenta_contable,
            "lado": linea.tipo_movimiento,
            "monto": linea.monto,
            "glosa": linea.glosa,
        }
        for orden, linea in enumerate(datos.lineas, start=1)
    ]


def _documento(datos: AsientoManual) -> dict[str, str] | None:
    return datos.documento_soporte.model_dump() if datos.documento_soporte else None


def _id_tipo(conn: Connection, datos: AsientoManual) -> int:
    codigo = (
        repository.TIPO_ASIENTO_APERTURA
        if datos.tipo == "APERTURA"
        else repository.TIPO_ASIENTO_MANUAL
    )
    tipo = repository.id_tipo_asiento_manual(conn, codigo)
    if tipo is None:
        log.error("Falta el tipo de asiento %s activo", codigo)
        raise problema(500, "ERROR_INTERNO", "Error interno del servidor.")
    return tipo


def _cuentas(datos: AsientoManual) -> list[int]:
    return [linea.id_cuenta_contable for linea in datos.lineas]


def validar_para_contabilizar(
    conn: Connection, actual: dict[str, Any]
) -> list[dict[str, Any]]:
    """Todo lo que exige contabilizar el asiento manual: al enviarlo y otra vez al
    aprobarlo (las cuentas pudieron deshabilitarse mientras esperaba).

    Agencia activa, día contable y mes abiertos, cuentas habilitadas y no solo
    automáticas, y al menos dos líneas con débitos = créditos. Devuelve las líneas.
    """
    lineas = repository.lineas_borrador_manual(conn, actual["id_asiento_contable"])
    _validar_agencia(conn, actual["id_agencia"])
    _validar_dia_abierto(conn, actual["id_fecha_contable"])
    validar_cuentas_asiento_manual(conn, [l["id_cuenta_contable"] for l in lineas])
    debito = sum(
        (l["monto"] for l in lineas if l["tipo_movimiento"] == "DEBITO"), Decimal(0)
    )
    credito = sum(
        (l["monto"] for l in lineas if l["tipo_movimiento"] == "CREDITO"), Decimal(0)
    )
    if len(lineas) < 2 or debito != credito or debito <= 0:
        raise problema(
            422,
            "ASIENTO_NO_CUADRA",
            "El asiento necesita al menos dos líneas y débitos iguales a créditos.",
        )
    return lineas


def _borrador_bloqueado(
    conn: Connection, id_asiento: int, usuario: Usuario
) -> dict[str, Any]:
    from app.modules.auth.agencias import agencia_consulta_asientos

    actual = repository.bloquear_asiento(conn, id_asiento)
    if actual is None:
        raise _asiento_no_encontrado()
    agencia_consulta_asientos(usuario, actual["id_agencia"])
    if (
        actual["origen"] == "MANUAL"
        and actual["estado"] == "PENDIENTE_APROBACION"
        and not asientos_manuales.solicitud_en_curso(id_asiento)
    ):
        # La solicitud terminó sin contabilizar (falló, el rechazo no se aplicó o el
        # envío no llegó a crearla): el asiento vuelve a ser un borrador.
        repository.volver_a_borrador_manual(conn, id_asiento)
        actual = {**actual, "estado": "BORRADOR"}
    if actual["origen"] != "MANUAL" or actual["estado"] != "BORRADOR":
        raise _asiento_no_editable()
    return actual


def crear_asiento_manual(
    conn: Connection, datos: AsientoManual, usuario: Usuario, actor: int, ip: str
) -> dict[str, Any]:
    """POST /asientos: 201 {idAsientoContable} con el asiento en BORRADOR.

    Toma la fecha contable vigente; el borrador queda atado a ese día y a su mes.

    Raises:
        HTTPException 403 AGENCIA_OPERATIVA_REQUERIDA (alcance de agencia)
        HTTPException 422 AGENCIA_INVALIDA, CUENTA_SOLO_AUTOMATICA
        HTTPException 409 CUENTA_CONTABLE_NO_HABILITADA, PERIODO_CONTABLE_NO_ABIERTO
    """
    from app.modules.auth.agencias import agencia_consulta_asientos

    with auditar(
        "CON_ASIENTO_MANUAL_CREADO",
        _TABLA_ASIENTOS,
        usuario,
        ip,
        f"agencia={datos.id_agencia} lineas={len(datos.lineas)}",
    ) as auditado:
        agencia_consulta_asientos(usuario, datos.id_agencia)
        try:
            with conn.begin():
                _validar_agencia(conn, datos.id_agencia)
                tipo = _id_tipo(conn, datos)
                ahora = ahora_ecuador()
                id_fecha = resolver_id_fecha_contable(conn, ahora)
                fecha = _validar_dia_abierto(conn, id_fecha)
                validar_cuentas_asiento_manual(conn, _cuentas(datos))
                id_asiento = repository.insertar_borrador_manual(
                    conn,
                    {
                        "fecha": fecha,
                        "fecha_hora": ahora,
                        "tipo": tipo,
                        "concepto": datos.concepto,
                        "usuario": actor,
                        "agencia": datos.id_agencia,
                        "id_fecha": id_fecha,
                    },
                )
                repository.reemplazar_lineas_manuales(
                    conn, id_asiento, _lineas_borrador(datos)
                )
                repository.reemplazar_documento_soporte(
                    conn, id_asiento, _documento(datos)
                )
                auditado.id_registro = str(id_asiento)
                auditado.confirmar(conn)
        except DBAPIError as exc:
            raise _error_bd_asiento(exc) from None
    return {"id_asiento_contable": id_asiento}


def editar_asiento_manual(
    conn: Connection,
    id_asiento: int,
    datos: AsientoManual,
    usuario: Usuario,
    ip: str,
) -> dict[str, Any]:
    """PUT /asientos/{idAsiento}: reemplaza concepto, agencia y líneas del borrador.

    La fecha contable no cambia: el día y el mes del borrador deben seguir abiertos.

    Raises:
        HTTPException 404 ASIENTO_NO_ENCONTRADO
        HTTPException 403 AGENCIA_OPERATIVA_REQUERIDA (alcance de agencia)
        HTTPException 409 ASIENTO_NO_EDITABLE, CUENTA_CONTABLE_NO_HABILITADA,
            PERIODO_CONTABLE_NO_ABIERTO
        HTTPException 422 AGENCIA_INVALIDA, CUENTA_SOLO_AUTOMATICA
    """
    from app.modules.auth.agencias import agencia_consulta_asientos

    with auditar(
        "CON_ASIENTO_MANUAL_EDITADO",
        _TABLA_ASIENTOS,
        usuario,
        ip,
        f"agencia={datos.id_agencia} lineas={len(datos.lineas)}",
        str(id_asiento),
    ) as auditado:
        try:
            with conn.begin():
                actual = _borrador_bloqueado(conn, id_asiento, usuario)
                agencia_consulta_asientos(usuario, datos.id_agencia)
                _validar_agencia(conn, datos.id_agencia)
                _validar_dia_abierto(conn, actual["id_fecha_contable"])
                validar_cuentas_asiento_manual(conn, _cuentas(datos))
                repository.actualizar_borrador_manual(
                    conn,
                    id_asiento,
                    datos.concepto,
                    datos.id_agencia,
                    _id_tipo(conn, datos),
                )
                repository.reemplazar_lineas_manuales(
                    conn, id_asiento, _lineas_borrador(datos)
                )
                repository.reemplazar_documento_soporte(
                    conn, id_asiento, _documento(datos)
                )
                auditado.confirmar(conn)
                respuesta = obtener_asiento(conn, id_asiento)
        except DBAPIError as exc:
            raise _error_bd_asiento(exc) from None
    return respuesta


def _auditar_estado_manual(
    conn: Connection,
    usuario: Usuario,
    ip: str,
    id_asiento: int,
    anterior: str,
    nuevo: str,
) -> None:
    # E0-08 abre otra transacción. La evidencia de cada transición local debe
    # sobrevivir incluso si el proceso se interrumpe antes de crear la solicitud.
    with auditar(
        "CON_ASIENTO_MANUAL_EDITADO",
        _TABLA_ASIENTOS,
        usuario,
        ip,
        f"estado={anterior}->{nuevo}",
        str(id_asiento),
    ) as registro:
        registro.confirmar(
            conn, cambios={"estadoAnterior": anterior, "estadoNuevo": nuevo}
        )


def enviar_asiento_manual(
    conn: Connection,
    id_asiento: int,
    usuario: Usuario,
    ip: str,
    contexto: ContextoAuditoria,
) -> dict[str, Any]:
    """POST /asientos/{idAsiento}/envio: valida el borrador, lo deja
    PENDIENTE_APROBACION y crea la solicitud CON-ASIENTO-MANUAL en E0-08; 202.

    Si la solicitud no se crea, el asiento vuelve a BORRADOR en otra transacción.

    Raises:
        HTTPException 404 ASIENTO_NO_ENCONTRADO
        HTTPException 403 AGENCIA_OPERATIVA_REQUERIDA, SIN_PERMISO
        HTTPException 409 ASIENTO_NO_EDITABLE, CUENTA_CONTABLE_NO_HABILITADA,
            PERIODO_CONTABLE_NO_ABIERTO, SOLICITUD_YA_PENDIENTE
        HTTPException 422 ASIENTO_NO_CUADRA, CUENTA_SOLO_AUTOMATICA, AGENCIA_INVALIDA
    """
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.aprobaciones.servicio import Servicio

    actor = aprobaciones.actual(usuario)
    with auditar(
        "CON_ASIENTO_MANUAL_ENVIADO",
        _TABLA_ASIENTOS,
        usuario,
        ip,
        "estado=BORRADOR->PENDIENTE_APROBACION",
        str(id_asiento),
    ) as auditado:
        try:
            with conn.begin():
                actual = _borrador_bloqueado(conn, id_asiento, usuario)
                objetivo = asientos_manuales.objetivo_asiento(
                    id_asiento, actual["id_agencia"]
                )
                Servicio.puede_solicitar(
                    actor, asientos_manuales.OPERACION_ASIENTO_MANUAL, objetivo
                )
                validar_para_contabilizar(conn, actual)
                repository.marcar_pendiente_manual(conn, id_asiento)
                _auditar_estado_manual(
                    conn, usuario, ip, id_asiento, "BORRADOR", "PENDIENTE_APROBACION"
                )
        except DBAPIError as exc:
            raise _error_bd_asiento(exc) from None
        try:
            id_solicitud = aprobaciones.servicio().solicitar(
                actor,
                asientos_manuales.CODIGO_ASIENTO,
                objetivo,
                {"idAsientoContable": id_asiento},
                ahora_ecuador().date(),
                contexto,
            )
        except BaseException:
            _devolver_a_borrador(conn, id_asiento, usuario, ip)
            raise
        auditado.detalle = f"solicitud={id_solicitud}"
    return {"id_solicitud": id_solicitud}


def _devolver_a_borrador(
    conn: Connection, id_asiento: int, usuario: Usuario, ip: str
) -> None:
    """Compensa un envío cuya solicitud no se creó. Si tampoco se puede, el asiento
    queda PENDIENTE sin solicitud y vuelve a BORRADOR al siguiente intento."""
    try:
        with conn.begin():
            if repository.volver_a_borrador_manual(conn, id_asiento):
                _auditar_estado_manual(
                    conn, usuario, ip, id_asiento, "PENDIENTE_APROBACION", "BORRADOR"
                )
    except SQLAlchemyError:
        log.error("No se pudo devolver a BORRADOR el asiento manual %s", id_asiento)


def anular_asiento_manual(
    conn: Connection,
    id_asiento: int,
    datos: MotivoAsientoManual,
    usuario: Usuario,
    actor: int,
    ip: str,
) -> dict[str, Any]:
    """POST /asientos/{idAsiento}/anulacion: el borrador queda ANULADO con su número
    provisional; el motivo se guarda en AsientoManualAnulacion (no en la auditoría).

    Raises:
        HTTPException 404 ASIENTO_NO_ENCONTRADO
        HTTPException 403 AGENCIA_OPERATIVA_REQUERIDA (alcance de agencia)
        HTTPException 409 ASIENTO_NO_EDITABLE, PERIODO_CONTABLE_NO_ABIERTO (el
            trigger del mes cerrado rechaza tocar el borrador)
    """
    with auditar(
        "CON_ASIENTO_MANUAL_ANULADO",
        _TABLA_ASIENTOS,
        usuario,
        ip,
        "estado=BORRADOR->ANULADO",
        str(id_asiento),
    ) as auditado:
        try:
            with conn.begin():
                actual = _borrador_bloqueado(conn, id_asiento, usuario)
                if not repository.periodo_abierto(conn, actual["fecha_asiento"]):
                    raise _periodo_no_abierto()
                repository.anular_borrador_manual(conn, id_asiento, datos.motivo, actor)
                auditado.confirmar(conn)
                respuesta = obtener_asiento(conn, id_asiento)
        except DBAPIError as exc:
            raise _error_bd_asiento(exc) from None
    return respuesta


def reversar_asiento_manual(
    conn: Connection,
    id_asiento: int,
    datos: MotivoAsientoManual,
    usuario: Usuario,
    ip: str,
    contexto: ContextoAuditoria,
) -> dict[str, Any]:
    """POST /asientos/{idAsiento}/reverso (CON-06): pide el reverso de un asiento
    manual contabilizado; 202 con la solicitud CON-ASIENTO-REVERSO.

    El reverso se registra al aprobarse, en el día contable vigente, con el reverso
    del motor (asientos.reversar). Aquí se adelantan sus validaciones: el día y el mes
    de hoy abiertos y las cuentas del asiento todavía habilitadas.

    Raises:
        HTTPException 404 ASIENTO_NO_ENCONTRADO
        HTTPException 403 AGENCIA_OPERATIVA_REQUERIDA, SIN_PERMISO
        HTTPException 409 ASIENTO_DE_OPERACION, ASIENTO_YA_REVERSADO,
            ASIENTO_NO_REVERSABLE, PERIODO_CONTABLE_NO_ABIERTO,
            CUENTA_CONTABLE_NO_HABILITADA, SOLICITUD_YA_PENDIENTE
        HTTPException 422 CUENTA_SOLO_AUTOMATICA
    """
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.aprobaciones.servicio import Servicio
    from app.modules.auth.agencias import agencia_consulta_asientos

    actor = aprobaciones.actual(usuario)
    with auditar(
        "CON_ASIENTO_REVERSO_SOLICITADO",
        _TABLA_ASIENTOS,
        usuario,
        ip,
        "estado=CONTABILIZADO",
        str(id_asiento),
    ) as auditado:
        with conn.begin():
            actual = repository.bloquear_asiento(conn, id_asiento)
            if actual is None:
                raise _asiento_no_encontrado()
            agencia_consulta_asientos(usuario, actual["id_agencia"])
            asientos_manuales.validar_reversible(actual)
            objetivo = asientos_manuales.objetivo_asiento(
                id_asiento, actual["id_agencia"]
            )
            Servicio.puede_solicitar(
                actor, asientos_manuales.OPERACION_REVERSO, objetivo
            )
            ahora = ahora_ecuador()
            _validar_dia_abierto(conn, resolver_id_fecha_contable(conn, ahora))
            validar_cuentas_asiento_manual(
                conn,
                [
                    m["id_cuenta_contable"]
                    for m in repository.movimientos_asiento(conn, id_asiento)
                ],
            )
        id_solicitud = aprobaciones.servicio().solicitar(
            actor,
            asientos_manuales.CODIGO_REVERSO,
            objetivo,
            {"motivo": datos.motivo, "idUsuario": actor.id_interno},
            ahora.date(),
            contexto,
        )
        auditado.detalle = f"solicitud={id_solicitud}"
    return {"id_solicitud": id_solicitud}


def contabilizar_boveda(
    conn: Connection,
    *,
    agencia: str,
    tipo: str,
    naturaleza: str,
    monto: Decimal,
    fecha_contable: int,
    actor: int,
    movimiento: int | None,
    ahora: datetime,
    usar_version: bool | None = None,
    novedad: int | None = None,
) -> int:
    """Asiento real de BOV-04/06 en la misma transacción que el efectivo.

    Las cuentas y el tipo de asiento se configuran en PlantillaBoveda por agencia,
    tipo y naturaleza. No se inventa la matriz G-06 ni se confirma efectivo sin ella.
    """
    if not conn.in_transaction():
        raise RuntimeError("La contabilización de bóveda requiere una transacción")
    if (movimiento is None) == (novedad is None):
        raise RuntimeError(
            "Se requiere un movimiento o una novedad contable de referencia"
        )
    referencia = (
        f"NOVEDAD:{novedad}" if novedad is not None else f"MOVIMIENTO:{movimiento}"
    )
    detalle = (
        f"novedad {novedad}" if novedad is not None else f"movimiento {movimiento}"
    )
    repository.bloquear_contabilizacion(conn)
    from .apertura import exigir_apertura
    from .asientos import OperacionContable, error_dia_cerrado, generar_asiento
    from .boveda_versionada import codigo_boveda

    periodo = repository.periodo_boveda(conn, fecha_contable)
    if periodo is None or periodo["estado"] != "ABIERTO":
        raise problema(
            409, "PERIODO_CONTABLE_NO_ABIERTO", "El período contable no está abierto."
        )
    if repository.dia_cerrado(conn, fecha_contable):
        raise error_dia_cerrado()
    codigo = codigo_boveda(agencia, tipo, naturaleza)
    if usar_version is True or (
        usar_version is None
        and tipo != "Traslado"
        and repository.obtener_plantilla(conn, codigo, periodo["fecha"]) is not None
    ):
        base = "DIFERENCIA" if tipo.startswith("Ajuste") else "PRINCIPAL"
        return generar_asiento(
            conn,
            OperacionContable(
                codigo_plantilla=codigo,
                clave_evento=f"BOVEDA:{referencia}",
                id_agencia=agencia,
                id_fecha_contable=fecha_contable,
                id_usuario=actor,
                fecha_hora=ahora,
                importes={base: monto},
            ),
        )
    exigir_apertura(conn)
    plantilla = repository.plantilla_boveda(conn, agencia, tipo, naturaleza)
    if plantilla is None or plantilla["estado_tipo"] != "A":
        raise problema(
            409,
            "PLANTILLA_BOVEDA_NO_CONFIGURADA",
            "Falta una plantilla contable activa para esta operación y agencia.",
        )
    for id_cuenta in sorted({plantilla["debito"], plantilla["credito"]}):
        cuenta = repository.cuenta_boveda(conn, id_cuenta)
        if cuenta is None or not cuenta["estado"] or not cuenta["imputable"]:
            raise problema(
                409,
                "CUENTA_CONTABLE_NO_HABILITADA",
                "La plantilla contiene una cuenta inactiva o no imputable.",
            )
    asiento = repository.crear_asiento_boveda(
        conn,
        {
            "fecha": periodo["fecha"],
            "ahora": ahora,
            "agencia": agencia,
            "tipo_asiento": plantilla["tipo_asiento"],
            "actor": actor,
            "fecha_contable": fecha_contable,
            "concepto": f"Bóveda: {tipo}; {detalle}",
        },
    )
    for campo, lado in (("debito", "DEBITO"), ("credito", "CREDITO")):
        cuenta = plantilla[campo]
        repository.linea_boveda(
            conn,
            asiento,
            cuenta,
            agencia,
            monto,
            lado,
            ahora,
        )
    repository.contabilizar_asiento(conn, asiento)
    return asiento
