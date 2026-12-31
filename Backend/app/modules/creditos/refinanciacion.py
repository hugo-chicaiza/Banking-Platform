"""Elegibilidad y cotización para una revisión de las condiciones de crédito."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Connection, Row, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.creditos import niveles, pagos, resolucion, service
from app.modules.creditos.liquidacion import calcular_liquidacion
from app.modules.creditos.schemas import Simulacion, SimulacionRequest
from app.modules.parametros.general import valor


class TipoRevision(StrEnum):
    REFINANCIACION = "Refinanciacion"
    REESTRUCTURACION = "Reestructuracion"


def operacion(tipo: str) -> niveles.Operacion:
    return (
        "REFINANCIAMIENTO"
        if TipoRevision(tipo) is TipoRevision.REFINANCIACION
        else "REESTRUCTURACION"
    )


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
        SELECT
          (SELECT COUNT_BIG(*) FROM Credito.CreditoRefinanciacion r WITH (HOLDLOCK)
           JOIN Credito.CreditoPlanAmortizacion p WITH (HOLDLOCK)
             ON p.IdPlanCuota=r.IdPlanAmortizacionOriginal
           WHERE p.IdSolicitud=:solicitud AND r.Estado='VIGENTE')
          + (SELECT COUNT_BIG(*) FROM Credito.CreditoRevisionAplicada a WITH (HOLDLOCK)
             WHERE a.IdSolicitud=:solicitud)
    """),
        {"solicitud": solicitud},
    ).scalar_one()
    if aplicadas >= maximo:
        raise problema(
            409,
            "MAX_REFINANCIACIONES_ALCANZADO",
            "El crédito alcanzó el límite vigente de revisiones.",
        )


def _bloquear_credito(conn: Connection, credito: int, agencia: str) -> Row:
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
    return fila


def _documento_vigente(conn: Connection, solicitud: int) -> Row:
    documento = conn.execute(
        text("""
        SELECT TOP (1) p.VersionPlan,p.PlanEstructurado
        FROM Credito.CreditoPlanDocumento p WITH (HOLDLOCK)
        WHERE p.IdSolicitud=:solicitud
          AND EXISTS (
            SELECT 1 FROM Credito.CreditoPlanAmortizacion q WITH (HOLDLOCK)
            WHERE q.IdSolicitud=p.IdSolicitud AND q.Version=p.VersionPlan AND q.EsVigente=1
          )
          AND NOT EXISTS (
            SELECT 1 FROM Credito.CreditoAbonoPlan a WITH (HOLDLOCK)
            WHERE a.IdSolicitud=p.IdSolicitud AND a.VersionPlan=p.VersionPlan
              AND a.ReversadoDesde IS NOT NULL
          )
        ORDER BY p.VersionPlan DESC
    """),
        {"solicitud": solicitud},
    ).one_or_none()
    if documento is None:
        raise problema(
            409,
            "PLAN_VIGENTE_NO_DISPONIBLE",
            "El crédito no tiene un plan verificable.",
        )
    return documento


def consultar_plan_vigente(
    conn: Connection, credito: int, agencia: str
) -> tuple[int, Simulacion]:
    fila = _bloquear_credito(conn, credito, agencia)
    documento = _documento_vigente(conn, fila.IdSolicitud)
    try:
        plan = Simulacion.model_validate_json(documento.PlanEstructurado)
    except ValidationError:
        raise problema(
            409,
            "PLAN_VIGENTE_NO_DISPONIBLE",
            "El plan vigente no contiene una tabla de amortización verificable.",
        ) from None
    return int(documento.VersionPlan), plan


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
    fila = _bloquear_credito(conn, credito, agencia)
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
    if capitalizar_interes:
        raise problema(
            422,
            "CAPITALIZACION_NO_PERMITIDA",
            "El interés pendiente se conserva separado y no genera intereses adicionales.",
        )
    interes_previo = (
        liquidacion.interes_vencido + liquidacion.interes_ordinario_no_vencido
    )
    datos = SimulacionRequest.model_validate(
        {
            "idTipoCredito": fila.IdTipoCredito,
            "idSubProducto": fila.IdSubProducto,
            "monto": liquidacion.capital_pendiente,
            "plazoMeses": plazo,
            "sistemaAmortizacion": fila.SistemaAmortizacion,
        }
    )
    plan = service.simular(conn, datos, fecha, agencia=agencia)
    if interes_previo:
        primera, *resto = plan.plan
        primera = primera.model_copy(
            update={
                "interes": primera.interes + interes_previo,
                "valor": primera.valor + interes_previo,
            }
        )
        plan = plan.model_copy(
            update={
                "plan": [primera, *resto],
                "interes_previo_revision": interes_previo,
                "cuota_referencial": primera.valor,
                "total_intereses": plan.total_intereses + interes_previo,
                "costo_total": plan.costo_total + interes_previo,
            }
        )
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
        situacion.IdSituacion, liquidacion.capital_pendiente, Decimal(0), plan
    )


@dataclass(frozen=True)
class SolicitudCambio:
    referencia: UUID
    motivo: str
    tipo: TipoRevision
    plazo: int
    capitalizar_interes: bool


class RecepcionRevision(CamelModel):
    id_revision: int
    estado: str
    nivel_requerido: int
    aprobaciones_requeridas: int


def _recepcion(fila: Row) -> RecepcionRevision:
    return RecepcionRevision(
        id_revision=fila.IdRevision,
        estado=fila.Estado,
        nivel_requerido=fila.NivelRequerido,
        aprobaciones_requeridas=fila.AprobacionesRequeridas,
    )


def solicitar(
    conn: Connection,
    *,
    credito: int,
    agencia: str,
    actor: int,
    fecha: date,
    datos: SolicitudCambio,
) -> tuple[RecepcionRevision, bool]:
    """Congela condiciones y nivel de aprobación sin modificar el crédito vigente."""
    titular = _bloquear_credito(conn, credito, agencia)
    parametros = {"credito": credito, "referencia": str(datos.referencia)}
    existente = conn.execute(
        text("""
        SELECT IdRevision,CASE WHEN FechaContable<:fecha AND Estado IN ('PENDIENTE','PENDIENTE_APLICACION')
                   THEN 'VENCIDA' ELSE Estado END AS Estado,
               NivelRequerido,AprobacionesRequeridas,CreadoPor,
               Tipo,PlazoMeses,CapitalizaInteres,Motivo
        FROM Credito.CreditoRevisionSolicitud WITH (UPDLOCK,HOLDLOCK)
        WHERE IdCredito=:credito AND Referencia=CAST(:referencia AS uniqueidentifier)
    """),
        {**parametros, "fecha": fecha},
    ).one_or_none()
    if existente is not None:
        if existente.CreadoPor != actor:
            raise problema(404, "REVISION_NO_ENCONTRADA", "La revisión no existe.")
        if (
            existente.Tipo,
            existente.PlazoMeses,
            existente.CapitalizaInteres,
            existente.Motivo,
        ) != (datos.tipo, datos.plazo, datos.capitalizar_interes, datos.motivo):
            raise problema(
                409,
                "REFERENCIA_REVISION_REUTILIZADA",
                "La referencia ya identifica una solicitud con otras condiciones.",
            )
        return _recepcion(existente), False

    estado = conn.execute(
        text("""
        SELECT MAX(CASE WHEN Estado='APLICADA' THEN IdSituacion END) AS UltimaSituacion,
               MAX(CASE WHEN Estado IN ('PENDIENTE','PENDIENTE_APLICACION') AND FechaContable>=:fecha THEN 1 ELSE 0 END) AS Pendiente,
               MAX(CASE WHEN Estado IN ('PENDIENTE','PENDIENTE_APLICACION') AND FechaContable<:fecha THEN 1 ELSE 0 END) AS Vencida
        FROM Credito.CreditoRevisionSolicitud WITH (UPDLOCK,HOLDLOCK)
        WHERE IdCredito=:credito
    """),
        {"credito": credito, "fecha": fecha},
    ).one()
    if estado.Pendiente:
        raise problema(
            409, "REVISION_PENDIENTE", "El crédito ya tiene una revisión pendiente."
        )

    propuesta = cotizar(
        conn,
        credito=credito,
        agencia=agencia,
        fecha=fecha,
        tipo=datos.tipo,
        plazo=datos.plazo,
        capitalizar_interes=datos.capitalizar_interes,
        ultima_situacion=estado.UltimaSituacion,
    )
    version = int(_documento_vigente(conn, titular.IdSolicitud).VersionPlan)
    exigencia = niveles.exigir(
        conn,
        titular.IdSolicitud,
        propuesta.saldo_capital + propuesta.interes_capitalizado,
        fecha,
        agencia,
        operacion(datos.tipo),
    )
    if estado.Vencida:
        conn.execute(
            text("""
            UPDATE Credito.CreditoRevisionSolicitud SET Estado='VENCIDA'
            WHERE IdCredito=:credito AND FechaContable<:fecha
              AND Estado IN ('PENDIENTE','PENDIENTE_APLICACION')
            """),
            {"credito": credito, "fecha": fecha},
        )
    fila = conn.execute(
        text("""
        INSERT Credito.CreditoRevisionSolicitud(
            IdCredito,IdSolicitud,IdSituacion,VersionPlanOrigen,Referencia,Tipo,
            PlazoMeses,CapitalizaInteres,Motivo,Capital,InteresCapitalizado,
            PlanPropuesto,NivelRequerido,AprobacionesRequeridas,FechaContable,CreadoPor)
        OUTPUT inserted.IdRevision,inserted.Estado,inserted.NivelRequerido,
               inserted.AprobacionesRequeridas
        VALUES(:credito,:solicitud,:situacion,:version,CAST(:referencia AS uniqueidentifier),
               :tipo,:plazo,:capitaliza,:motivo,:capital,:interes,:plan,:nivel,:votos,:fecha,:actor)
    """),
        {
            **parametros,
            "solicitud": titular.IdSolicitud,
            "situacion": propuesta.situacion,
            "version": version,
            "tipo": datos.tipo.value,
            "plazo": datos.plazo,
            "capitaliza": datos.capitalizar_interes,
            "motivo": datos.motivo,
            "capital": propuesta.saldo_capital,
            "interes": propuesta.interes_capitalizado,
            "plan": propuesta.plan.model_dump_json(by_alias=True),
            "nivel": exigencia.nivel,
            "votos": exigencia.votos,
            "fecha": fecha,
            "actor": actor,
        },
    ).one()
    return _recepcion(fila), True
