"""Elegibilidad y cotización para una revisión de las condiciones de crédito."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.creditos import pagos, resolucion, service
from app.modules.creditos.liquidacion import calcular_liquidacion
from app.modules.creditos.schemas import Simulacion, SimulacionRequest
from app.modules.parametros.general import valor


class TipoRevision(StrEnum):
    REFINANCIACION = "Refinanciacion"
    REESTRUCTURACION = "Reestructuracion"


@dataclass(frozen=True)
class PropuestaRevision:
    situacion: int
    saldo_capital: Decimal
    interes_capitalizado: Decimal
    plan: Simulacion


def _validar_maximo(conn: Connection, solicitud: int, fecha: date) -> None:
    maximo = valor(conn, "CRE_MAX_REFINANCIACIONES", fecha)
    if type(maximo) is not int or maximo < 0:
        raise problema(
            409,
            "MAX_REFINANCIACIONES_INVALIDO",
            "Configure el límite de refinanciaciones con un entero no negativo.",
        )
    aplicadas = conn.execute(
        text("""
        SELECT COUNT_BIG(*)
        FROM Credito.CreditoRefinanciacion r WITH (HOLDLOCK)
        JOIN Credito.CreditoPlanAmortizacion p WITH (HOLDLOCK)
          ON p.IdPlanCuota=r.IdPlanAmortizacionOriginal
        WHERE p.IdSolicitud=:solicitud AND r.Estado='VIGENTE'
    """),
        {"solicitud": solicitud},
    ).scalar_one()
    if aplicadas >= maximo:
        raise problema(
            409,
            "MAX_REFINANCIACIONES_ALCANZADO",
            "El crédito alcanzó el límite vigente de revisiones.",
        )


def cotizar(
    conn: Connection,
    *,
    credito: int,
    agencia: str,
    fecha: date,
    tipo: TipoRevision,
    plazo: int,
    capitalizar_interes: bool,
    ultima_situacion: int | None = None,
) -> PropuestaRevision:
    """Calcula la propuesta bajo el bloqueo del crédito dentro de la transacción llamante.

    La situación usada en la última revisión aplicada, si existe, prevalece sobre
    la evaluación original. El solicitante nunca puede aportar una capacidad libre.
    """
    fila = conn.execute(
        text("""
        SELECT c.IdCredito,c.IdCliente,c.IdSolicitud,c.FechaDesembolso,c.Estado,
               s.IdSituacion,s.IdTipoCredito,s.IdSubProducto,s.SistemaAmortizacion
        FROM Credito.Credito c WITH (UPDLOCK,HOLDLOCK)
        JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=c.IdSolicitud
        WHERE c.IdCredito=:credito AND c.IdAgencia=:agencia
    """),
        {"credito": credito, "agencia": agencia},
    ).one_or_none()
    if fila is None:
        raise problema(404, "CREDITO_NO_ENCONTRADO", "El crédito no existe.")
    if fila.Estado not in {"Vigente", "Vencido"}:
        raise problema(
            409, "CREDITO_NO_VIGENTE", "El crédito no admite revisión de condiciones."
        )

    situacion = conn.execute(
        text("""
        SELECT sf.IdSituacion,sf.CapacidadPago
        FROM Credito.SituacionFinanciera sf WITH (HOLDLOCK)
        WHERE sf.IdCliente=:cliente AND sf.EsVigente=1 AND sf.VigenteHasta>=:fecha
          AND CONVERT(date,sf.FechaDeclaracion AT TIME ZONE 'UTC'
                 AT TIME ZONE 'SA Pacific Standard Time')<=:fecha
    """),
        {"cliente": fila.IdCliente, "fecha": fecha},
    ).one_or_none()
    if situacion is None or situacion.IdSituacion <= max(
        fila.IdSituacion or 0, ultima_situacion or 0
    ):
        raise problema(
            409,
            "SITUACION_FINANCIERA_NUEVA_REQUERIDA",
            "Registre una situación financiera nueva y vigente antes de solicitar la revisión.",
        )

    _validar_maximo(conn, fila.IdSolicitud, fecha)
    liquidacion = calcular_liquidacion(
        conn, credito, fila.FechaDesembolso, fila.Estado, fecha
    )
    en_mora = any(
        cuota.vencimiento < fecha and cuota.total > 0
        for cuota in pagos._cuotas_exigibles(conn, credito, fecha)
    )
    if en_mora != (tipo is TipoRevision.REESTRUCTURACION):
        raise problema(
            409,
            "TIPO_REVISION_INCOMPATIBLE",
            "Use reestructuración para obligaciones vencidas y refinanciación si está al día.",
        )
    if liquidacion.capital_pendiente <= 0:
        raise problema(
            409, "SIN_CAPITAL_PENDIENTE", "No existe capital pendiente para revisar."
        )
    interes = liquidacion.interes_vencido if capitalizar_interes else Decimal("0.00")
    datos = SimulacionRequest.model_validate(
        {
            "idTipoCredito": fila.IdTipoCredito,
            "idSubProducto": fila.IdSubProducto,
            "monto": liquidacion.capital_pendiente + interes,
            "plazoMeses": plazo,
            "sistemaAmortizacion": fila.SistemaAmortizacion,
        }
    )
    plan = service.simular(conn, datos, fecha)
    if situacion.CapacidadPago is None:
        raise problema(
            409,
            "CAPACIDAD_NO_DISPONIBLE",
            "La situación no contiene capacidad de pago.",
        )
    resolucion._validar_capacidad(
        conn, max(c.valor for c in plan.plan), situacion.CapacidadPago, fecha
    )
    return PropuestaRevision(
        situacion.IdSituacion, liquidacion.capital_pendiente, interes, plan
    )
