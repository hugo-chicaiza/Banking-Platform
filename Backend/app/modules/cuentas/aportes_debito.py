"""GOB-I03 · Cobro diario del aporte automático y su reverso (#1027).

Débito en ahorros, crédito en certificados, asiento y certificado van en una transacción.
La base admite un solo cobro por cuenta y período. Sin fondos no se cobra una parte: se
reintenta cada día hasta fin de mes. Si supera el tope individual, el período se omite.
"""

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Final

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import Connection, Date, column, insert, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.expression import TableClause

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.database.entidad import id_actual
from app.core.security.operador import encolar_evento
from app.core.tareas.ejecutor import Conteo, TareaRechazada
from app.core.trazabilidad import log_evento
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.clientes.habilitacion import dia_ecuador
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.cuentas import aportes, aportes_pago
from app.modules.cuentas import aportes_repository as repo
from app.modules.cuentas import certificados_libro as libro
from app.modules.cuentas.aportes_automaticos import (
    AUTORIZACION,
    COBRO,
    Suspension,
    cuenta_ahorro,
)
from app.modules.organizacion import actividades
from app.modules.productos import repository as productos_repo
from app.modules.transacciones import nucleo, repository, reversos, service
from app.modules.transacciones.contabilidad_ventanilla import configuracion_canal
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)

logger = logging.getLogger(__name__)

CODIGO: Final = "CTA_APORTE_AUTOMATICO"
EVENTO_NO_COBRADO: Final = "CTA_APORTE_NO_COBRADO"
TIPO: Final = "Aporte_Debito_Ahorro"
PLANTILLA: Final = "APORTE_DESDE_AHORRO"
CODIGO_REVERSO: Final = "CTA-REVERSAR-APORTE"
OBJETIVO: Final = "Transaccion"
SIN_FONDOS: Final = "SIN_FONDOS"
CUOTA_PENDIENTE: Final = "CUOTA_PENDIENTE"
# Motivos que cierran el período; los demás se reintentan al día siguiente
_DEFINITIVOS = frozenset({"TOPE_APORTES_EXCEDIDO"})

_USUARIO = TableClause(
    "Usuarios",
    column("UsuarioID"),
    column("KeyUsuario"),
    column("Estado"),
    schema="Organizacion",
)
_CANAL = TableClause(
    "Canal",
    column("IdCanal"),
    column("CodigoCanal"),
    column("Estado"),
    column("RequiereJornadaCaja"),
    schema="Canal",
)
_CUOTA = TableClause(
    "CreditoCuota",
    column("IdEntidad"),
    column("IdCredito"),
    column("Vencimiento", Date),
    column("Estado"),
    column("ReemplazadaDesde", Date),
    schema="Credito",
)


@dataclass(frozen=True)
class _Preparado:
    motivo: aportes.MotivoAporte
    subproducto: int
    subproducto_ahorro: int


def _autorizacion(conn: Connection, id_: int, fecha: date) -> dict[str, Any] | None:
    fila = (
        conn.execute(
            select(AUTORIZACION)
            .with_hint(AUTORIZACION, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
            .where(
                AUTORIZACION.c.IdEntidad == id_actual(),
                AUTORIZACION.c.IdAporteAutomatico == id_,
                AUTORIZACION.c.Estado == "ACTIVA",
                AUTORIZACION.c.VigenciaDesde <= fecha,
                AUTORIZACION.c.VigenciaHasta >= fecha,
            )
        )
        .mappings()
        .first()
    )
    return dict(fila) if fila is not None else None


def _exigible(
    conn: Connection, autorizacion: dict[str, Any], fecha: date
) -> tuple[bool, str | None]:
    """(si toca cobrar este mes, motivo que lo impide por ahora)."""
    desde = max(fecha.replace(day=1), autorizacion["VigenciaDesde"])
    if autorizacion["Modalidad"] == "DIA_FIJO":
        return desde <= fecha.replace(day=autorizacion["Dia"]) <= fecha, None
    cuotas = conn.execute(
        select(_CUOTA.c.Vencimiento, _CUOTA.c.Estado).where(
            _CUOTA.c.IdEntidad == id_actual(),
            _CUOTA.c.IdCredito == autorizacion["IdCredito"],
            _CUOTA.c.Vencimiento <= fecha,
            _CUOTA.c.ReemplazadaDesde.is_(None),
            _CUOTA.c.Estado != "CANCELADA",
        )
    ).all()
    if not any(c.Vencimiento >= desde for c in cuotas):
        return False, None
    # El aporte nunca toma fondos que el crédito todavía necesita
    if any(c.Estado != "PAGADA" for c in cuotas):
        return True, CUOTA_PENDIENTE
    return True, None


def _reserva(conn: Connection, ahorro: dict[str, Any], fecha: date) -> Decimal:
    """Saldo mínimo que el producto obliga a dejar; rechaza si no admite débitos."""
    minimo = Decimal(0)
    for r in productos_repo.restricciones_vigentes(
        conn, ahorro["IdSubProducto"], fecha, "SIS"
    ):
        tipo, dias = r["tipo_restriccion"], r["dias"]
        if tipo == "SALDO_MINIMO":
            minimo = max(minimo, Decimal(r["monto"]))
        elif tipo == "SIN_TRANSFERENCIAS_SALIDA" or (
            tipo in ("SIN_RETIROS", "SIN_RETIROS_DIAS")
            and (
                dias is None
                or ahorro["FechaActivacion"] is None
                or fecha
                < dia_ecuador(ahorro["FechaActivacion"]) + timedelta(days=int(dias))
            )
        ):
            raise problema(
                409, "AHORRO_SIN_DEBITOS", "El producto de ahorro no admite el débito."
            )
    return minimo


def _preparar(
    conn: Connection, autorizacion: dict[str, Any], fecha: date
) -> _Preparado:
    """Valida sin escribir. Bloquea en orden: cliente, certificados y ahorro."""
    id_cuenta = autorizacion["IdCuenta"]
    agencia = str(autorizacion["IdAgencia"]).strip()
    monto = autorizacion["Monto"]
    validado = aportes.validar_aporte(conn, id_cuenta, agencia, monto, fecha)
    cuenta = repo.cuenta(conn, id_cuenta, agencia)
    if cuenta["Estado"] != "Activa":
        raise problema(409, "CUENTA_SIN_APORTES", "La cuenta no está activa.")
    id_ahorro = autorizacion["IdCuentaAhorro"]
    ahorro = cuenta_ahorro(conn, id_ahorro, validado.cliente, agencia)
    actividades.verificar(conn, agencia, TIPO, lambda: cuenta["IdSubProducto"])
    nucleo.verificar_operable(conn, id_ahorro, "D", "SIS")
    reserva = _reserva(conn, ahorro, fecha)
    if Decimal(repository.saldo_disponible(conn, id_ahorro)) - reserva < monto:
        raise problema(422, SIN_FONDOS, "El disponible no cubre el aporte.")
    return _Preparado(validado.motivo, cuenta["IdSubProducto"], ahorro["IdSubProducto"])


def _debitar(
    conn: Connection,
    autorizacion: dict[str, Any],
    preparado: _Preparado,
    periodo: int,
    fecha: date,
    canal: int,
    actor: int,
) -> int:
    configuracion = configuracion_canal(conn, TIPO, canal, "SIS", sin_jornada=True)
    if (
        configuracion.asiento != PLANTILLA
        or configuracion.movimiento
        or nucleo.tipo_configurado(conn, TIPO)["Naturaleza"] != "D"
    ):
        raise problema(
            503, "CONFIGURACION_INCOMPLETA", "El aporte automático no está configurado."
        )
    id_cuenta, id_ahorro = autorizacion["IdCuenta"], autorizacion["IdCuentaAhorro"]
    agencia, monto = str(autorizacion["IdAgencia"]).strip(), autorizacion["Monto"]
    reloj = nucleo.reloj(conn)
    id_fecha = nucleo.fijar_fecha_contable(conn, reloj)
    if not bloquear_numeracion(conn):
        raise problema(
            503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar el consecutivo."
        )
    numero = numerar_transaccion(
        conn, reloj, configuracion.prefijo, configuracion.procesamiento
    )
    clave = f"GOBI03-{id_cuenta}-{periodo}"
    id_transaccion = repository.insertar_transaccion(
        conn,
        {
            "numero_comprobante": numero.numero_comprobante,
            "secuencial": numero.secuencial,
            "registro_unico": aportes_pago._registro_unico(conn, clave),
            "numero_autorizacion": numero.numero_autorizacion,
            "mti": "0200",
            "codigo_procesamiento": numero.codigo_procesamiento,
            "stan": numero.stan,
            "rrn": numero.rrn,
            "tipo_operacion": "Normal",
            "tipo_transaccion": TIPO,
            "id_cuenta": id_ahorro,
            "id_cuenta_destino": id_cuenta,
            "id_canal": canal,
            "id_agencia": agencia,
            "id_relacionada": None,
            "id_jornada": None,
            "monto": monto,
            "codigo_respuesta": "00",
            "estado": "Completada",
            "creado_por": actor,
            "id_fecha_contable": id_fecha,
            "fecha_hora": reloj,
            "codigo_pais": "ECU",
            "ip": "",
        },
    )
    repository.vincular_clave(conn, id_transaccion, clave)
    repository.aplicar_movimiento_cuenta(
        conn, id_transaccion, id_ahorro, "D", "Origen", monto, id_fecha
    )
    repository.aplicar_movimiento_cuenta(
        conn, id_transaccion, id_cuenta, "C", "Destino", monto, id_fecha
    )
    generar_asiento(
        conn,
        OperacionContable(
            codigo_plantilla=PLANTILLA,
            clave_evento=f"TRX:{id_transaccion}:{PLANTILLA}",
            id_agencia=agencia,
            id_fecha_contable=id_fecha,
            id_usuario=actor,
            fecha_hora=reloj,
            importes={"PRINCIPAL": monto},
            id_transaccion=id_transaccion,
            cuentas_por_rol={
                ("PRODUCTO", "CAPITAL"): cuenta_contable(
                    conn, preparado.subproducto_ahorro, "CAPITAL", fecha
                ),
                ("CONTRAPRODUCTO", "CAPITAL"): cuenta_contable(
                    conn, preparado.subproducto, "CAPITAL", fecha
                ),
            },
        ),
    )
    libro.emitir(
        conn,
        id_cuenta=id_cuenta,
        id_cliente=autorizacion["IdCliente"],
        id_transaccion=id_transaccion,
        motivo=preparado.motivo,
        monto=monto,
        fecha=fecha,
    )
    return id_transaccion


def _codigo(error: HTTPException) -> str:
    detalle = error.detail
    return str(detalle.get("code")) if isinstance(detalle, dict) else "NO_COBRADO"


def _anotar(
    conn: Connection,
    autorizacion: dict[str, Any],
    previo: Any,
    periodo: int,
    fecha: date,
    motivo: str | None,
    transaccion: int | None,
) -> None:
    estado = (
        "COBRADO"
        if transaccion is not None
        else "OMITIDO"
        if motivo in _DEFINITIVOS
        else "PENDIENTE"
    )
    valores = {
        "IdAporteAutomatico": autorizacion["IdAporteAutomatico"],
        "Monto": autorizacion["Monto"],
        "Estado": estado,
        "CodigoMotivo": motivo,
        "UltimoIntento": fecha,
        "IdTransaccion": transaccion,
    }
    if previo is None:
        conn.execute(
            insert(COBRO).values(
                **valores,
                IdEntidad=id_actual(),
                IdCuenta=autorizacion["IdCuenta"],
                Periodo=periodo,
                Intentos=1,
                PrimerIntento=fecha,
            )
        )
    else:
        conn.execute(
            update(COBRO)
            .where(COBRO.c.IdEntidad == id_actual(), COBRO.c.IdCobro == previo.IdCobro)
            .values(**valores, Intentos=previo.Intentos + 1)
        )
    encolar_evento(
        conn,
        codigo=CODIGO if transaccion is not None else EVENTO_NO_COBRADO,
        sujeto="sys",
        organizacion=None,
        roles=[],
        agencia=str(autorizacion["IdAgencia"]).strip(),
        sesion="",
        origen="",
        canal="SIS",
        tabla="Cuentas.AporteAutomatico",
        id_objetivo=str(autorizacion["IdAporteAutomatico"]),
        descripcion="Cobro de aporte automático.",
        cambios={
            "periodo": periodo,
            "estado": estado,
            "motivo": motivo,
            "monto": str(autorizacion["Monto"]),
            "idTransaccion": transaccion,
        },
    )


def cobrar(
    conn: Connection, *, id_autorizacion: int, fecha: date, canal: int, actor: int
) -> bool:
    """Intenta el cobro del mes en la transacción abierta. True si se cobró."""
    autorizacion = _autorizacion(conn, id_autorizacion, fecha)
    if autorizacion is None:
        return False
    toca, motivo = _exigible(conn, autorizacion, fecha)
    if not toca:
        return False
    periodo = fecha.year * 100 + fecha.month
    previo = conn.execute(
        select(COBRO.c.IdCobro, COBRO.c.Estado, COBRO.c.Intentos)
        .with_hint(COBRO, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
        .where(
            COBRO.c.IdEntidad == id_actual(),
            COBRO.c.IdCuenta == autorizacion["IdCuenta"],
            COBRO.c.Periodo == periodo,
        )
    ).first()
    if previo is not None and previo.Estado != "PENDIENTE":
        return False
    transaccion = None
    if motivo is None:
        try:
            preparado = _preparar(conn, autorizacion, fecha)
        except HTTPException as error:
            # Un fallo de configuración no es un motivo del cliente: detiene el cobro
            if error.status_code >= 500:
                raise
            motivo = _codigo(error)
        else:
            transaccion = _debitar(
                conn, autorizacion, preparado, periodo, fecha, canal, actor
            )
    _anotar(conn, autorizacion, previo, periodo, fecha, motivo, transaccion)
    return transaccion is not None


def _siguiente(conn: Connection, fecha: date, cursor: int) -> int | None:
    return conn.execute(
        select(AUTORIZACION.c.IdAporteAutomatico)
        .where(
            AUTORIZACION.c.IdEntidad == id_actual(),
            AUTORIZACION.c.IdAporteAutomatico > cursor,
            AUTORIZACION.c.Estado == "ACTIVA",
            AUTORIZACION.c.VigenciaDesde <= fecha,
            AUTORIZACION.c.VigenciaHasta >= fecha,
        )
        .order_by(AUTORIZACION.c.IdAporteAutomatico)
        .limit(1)
    ).scalar()


def ejecutar() -> Conteo:
    with get_engine("seguridad").connect() as conn:
        actor = conn.execute(
            select(_USUARIO.c.UsuarioID).where(
                _USUARIO.c.KeyUsuario == "sys", _USUARIO.c.Estado == "Inactivo"
            )
        ).scalar_one_or_none()
    if actor is None:
        raise TareaRechazada("Falta la identidad del ejecutor automático.")
    motor = get_engine("cooperativa")
    with motor.connect() as conn:
        fecha = aportes.fecha_contable(conn)
        canal = conn.execute(
            select(_CANAL.c.IdCanal).where(
                _CANAL.c.CodigoCanal == "SIS",
                _CANAL.c.Estado == "A",
                _CANAL.c.RequiereJornadaCaja == 0,
            )
        ).scalar_one_or_none()
    if canal is None:
        raise TareaRechazada("Falta el canal SIS para el aporte automático.")
    conteo = Conteo()
    cursor = 0
    while True:
        with motor.connect() as conn:
            siguiente = _siguiente(conn, fecha, cursor)
        if siguiente is None:
            return conteo
        cursor = siguiente
        conteo.procesados += 1
        try:
            with motor.begin() as conn:
                conteo.modificados += cobrar(
                    conn, id_autorizacion=cursor, fecha=fecha, canal=canal, actor=actor
                )
        except (HTTPException, SQLAlchemyError, ErrorContable):
            # Revertido por completo: los demás clientes no esperan a este
            conteo.errores += 1
            log_evento(logger, "CTA_APORTE_AUTOMATICO_ERROR", nivel=logging.ERROR)


# --- Reverso ------------------------------------------------------------------------


class SolicitarReverso(Suspension):
    """Mismo contrato de la suspensión: solo el motivo."""


class PropuestaReversoAporte(SolicitarReverso):
    organizacion: str
    ip: str = Field(max_length=45)


def transaccion_de_cobro(
    conn: Connection, id_cuenta: int, id_cobro: int, agencia: str
) -> int:
    repo.cuenta(conn, id_cuenta, agencia)
    transaccion = conn.execute(
        select(COBRO.c.IdTransaccion).where(
            COBRO.c.IdEntidad == id_actual(),
            COBRO.c.IdCuenta == id_cuenta,
            COBRO.c.IdCobro == id_cobro,
            COBRO.c.Estado == "COBRADO",
        )
    ).scalar()
    if transaccion is None:
        raise problema(404, "COBRO_NO_ENCONTRADO", "No existe un cobro por reversar.")
    return int(transaccion)


def _original(conn: Connection, objetivo: Objetivo) -> dict[str, Any]:
    id_ = int(objetivo.id)
    vista = repository.obtener_transaccion(conn, id_)
    if (
        vista is None
        or vista["TipoTransaccion"] != TIPO
        or vista["TipoOperacion"] != "Normal"
        or str(vista["AgenciaOperacion"]).strip() != objetivo.agencia
    ):
        raise service.transaccion_no_encontrada()
    # Mismo orden que el cobro: cliente y certificados antes que la transacción
    repo.cuenta(
        conn, vista["IdCuentaDestino"], objetivo.agencia or "", bloquear_titular=True
    )
    original = repository.obtener_transaccion(conn, id_, bloquear=True)
    if (
        original is None
        or original["Estado"] != "Completada"
        or repository.existe_reverso(conn, id_)
    ):
        raise problema(409, "YA_REVERSADA", "La transacción ya tiene un reverso.")
    if repo.redencion(conn, original["IdCuentaDestino"]):
        raise problema(
            409,
            "REVERSO_NO_SOPORTADO",
            "La cuenta ya tiene una liquidación de aportes aprobada.",
        )
    service.verificar_cuentas_del_reverso(
        conn, repository.movimientos_de_transaccion(conn, id_)
    )
    return original


class ReversarAporte:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return objetivo.id

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = PropuestaReversoAporte.model_validate(contenido)
        original = _original(conn, objetivo)
        return Plan(
            datos.model_dump(mode="json"),
            {"estado": "Completada"},
            {
                "estado": "Reversada",
                "motivo": datos.motivo,
                "monto": f"{original['Monto']:.2f}",
            },
            objetivo.id,
        )

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        datos = PropuestaReversoAporte.model_validate(contenido)
        actor = identidad.vigente(solicitante, datos.organizacion)
        actor.alcance(objetivo.agencia)
        original = _original(conn, objetivo)
        id_original = original["IdTransaccion"]
        ahora = nucleo.reloj(conn)
        fecha = nucleo.fijar_fecha_contable(conn, ahora)
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar la numeración."
            )
        espejo = reversos._insertar_espejo(
            conn,
            original,
            fecha,
            ahora,
            actor.id_interno,
            objetivo.agencia or "",
            datos.ip,
            jornada=None,
        )
        repository.vincular_solicitud(conn, espejo, id_solicitud)
        repository.registrar_motivo_reverso(conn, espejo, datos.motivo)
        reversos._invertir_partidas(conn, id_original, espejo, fecha, actor.id_interno)
        reversos._confirmar_estado_original(conn, id_original)
        libro.anular(conn, id_original, espejo)
        # El período queda cerrado: un cobro reversado no se repite
        conn.execute(
            update(COBRO)
            .where(
                COBRO.c.IdEntidad == id_actual(), COBRO.c.IdTransaccion == id_original
            )
            .values(Estado="REVERSADO")
        )


OPERACION_REVERSO = Operacion(
    CODIGO_REVERSO,
    OBJETIVO,
    "cooperativa",
    aportes.ROLES,
    "cuentas:aprobar",
    ReversarAporte(),
    tabla_auditada="Transacciones.Transaccion",
    evento_ejecucion="CTA_APORTE_REVERSADO",
    solicitud_directa=False,
)
