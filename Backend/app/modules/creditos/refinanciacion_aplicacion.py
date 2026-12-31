"""Aplica el plan y la reclasificación de una revisión autorizada."""

from datetime import date
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy import Connection, Row, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.contabilidad import repository
from app.modules.contabilidad.service import (
    ahora_ecuador,
    fijar_fecha_contable_actual,
)
from app.modules.creditos import (
    cartera_devengo,
    devengo_cierre,
    niveles,
    plan_versionado,
    refinanciacion,
    refinanciacion_decision,
    resolucion,
)
from app.modules.creditos.devengo import BaseDevengo
from app.modules.creditos.liquidacion import calcular_liquidacion
from app.modules.creditos.refinanciacion_cartera import (
    reclasificar_capital,
    trasladar_interes,
    trasladar_provision,
)
from app.modules.creditos.schemas import Simulacion


class AplicacionRevision(CamelModel):
    id_revision: int
    version_plan: int
    id_asiento: int


def _precondiciones(
    conn: Connection, fila: Row, credito: int, fecha: date
) -> Simulacion:
    if fila.CapitalizaInteres or fila.InteresCapitalizado:
        raise problema(
            409,
            "CAPITALIZACION_NO_PERMITIDA",
            "El interés pendiente debe permanecer separado del capital.",
        )
    if fila.FechaContable != fecha:
        raise problema(
            409,
            "REVISION_FECHA_DESACTUALIZADA",
            "La fecha de la propuesta cambió. Registre una nueva revisión con fechas vigentes.",
        )
    if (
        fila.EstadoCredito not in ("Vigente", "Vencido")
        or fila.CapitalPendiente != fila.Capital
    ):
        raise problema(
            409, "PLAN_REVISION_DESACTUALIZADO", "El saldo o la vigencia cambiaron."
        )
    if (fila.EstadoCartera == "NoDevenga") != bool(fila.Suspendida):
        raise problema(
            409,
            "REVISION_INTERES_SUSPENDIDO",
            "La suspensión vigente no coincide con el historial contable.",
        )
    actual = refinanciacion._documento_vigente(conn, fila.IdSolicitud)
    if (
        actual.VersionPlan != fila.VersionPlanOrigen
        or fila.VersionOperativa != actual.VersionPlan
    ):
        raise problema(
            409, "PLAN_REVISION_DESACTUALIZADO", "La versión vigente cambió."
        )
    try:
        plan = Simulacion.model_validate_json(fila.PlanPropuesto)
    except ValidationError:
        raise problema(
            409, "PLAN_NO_DISPONIBLE", "El plan autorizado no es verificable."
        ) from None
    if (
        not plan.plan
        or plan.plan[0].vencimiento <= fecha
        or plan.plan[0].saldo_inicial != fila.Capital
        or sum((q.capital for q in plan.plan), Decimal(0)) != fila.Capital
        or plan.tasa_nominal_anual != fila.TasaNominalAnual
    ):
        raise problema(
            409,
            "REVISION_PLAN_NO_CONCILIADO",
            "El capital, la tasa o las fechas del plan requieren una propuesta actualizada.",
        )

    inicio_devengo = devengo_cierre._inicio(conn, fecha)
    if inicio_devengo is not None:
        desde = max(inicio_devengo, fila.FechaDesembolso)
        pendientes = conn.execute(
            text("""
            SELECT TOP(1) 1 FROM Contabilidad.FechaContable f WITH (HOLDLOCK)
            WHERE f.EsDiaContable=1 AND f.Fecha>=:desde AND f.Fecha<:fecha
              AND NOT EXISTS(
                SELECT 1 FROM Credito.CreditoDevengoDia d WITH (HOLDLOCK)
                WHERE d.IdFechaContable=f.IdFechaContable
              )
            """),
            {"desde": desde, "fecha": fecha},
        ).scalar_one_or_none()
        if pendientes is not None:
            raise problema(
                409,
                "DEVENGO_REVISION_PENDIENTE",
                "Procese el devengo pendiente anterior a la revisión.",
            )

    liquidacion = calcular_liquidacion(
        conn, credito, fila.FechaDesembolso, fila.EstadoCredito, fecha
    )
    if liquidacion.capital_pendiente != fila.Capital:
        raise problema(
            409, "REVISION_CAPITAL_NO_CONCILIADO", "El capital del plan no coincide."
        )
    if (
        liquidacion.mora_pendiente
        or liquidacion.seguros_vencidos
        or liquidacion.impuestos_vencidos
    ):
        raise problema(
            409,
            "REVISION_RUBROS_PENDIENTES",
            "Concilie los recargos, impuestos o seguros pendientes antes de aplicar.",
        )
    interes = liquidacion.interes_vencido + liquidacion.interes_ordinario_no_vencido
    saldo = (
        cartera_devengo.interes_suspendido_pendiente(conn, credito, fecha)
        if fila.Suspendida
        else cartera_devengo._saldo_interes_para_suspender(conn, credito, fecha).total
    )
    if (
        interes != (plan.interes_previo_revision or 0)
        or saldo != interes
        or plan.plan[0].interes < interes
    ):
        raise problema(
            409,
            "REVISION_INTERES_NO_CONCILIADO",
            "El interés del plan debe coincidir con el saldo contractual y el devengo contable.",
        )
    return plan


def _condicion(tipo: str) -> str:
    return (
        "Refinanciada"
        if tipo == refinanciacion.TipoRevision.REFINANCIACION
        else "Reestructurada"
    )


def _versionar(
    conn: Connection, fila: Row, credito: int, fecha: date, actor: int, plan: Simulacion
) -> int:
    minima = conn.execute(
        text("""
        SELECT COALESCE(MAX(Version),0)+1 FROM Credito.CreditoPlanAmortizacion WITH (UPDLOCK,HOLDLOCK)
        WHERE IdSolicitud=:solicitud
        """),
        {"solicitud": fila.IdSolicitud},
    ).scalar_one()
    version = plan_versionado.guardar_plan(
        conn,
        fila.IdSolicitud,
        plan,
        fecha,
        version_minima=minima,
    )
    params = {
        "solicitud": fila.IdSolicitud,
        "version": version,
        "credito": credito,
        "fecha": fecha,
        "motivo": fila.Tipo,
        "actor": actor,
        "interes_previo": plan.interes_previo_revision or Decimal(0),
    }
    anteriores = conn.execute(
        text("""
        UPDATE Credito.CreditoCuota SET ReemplazadaDesde=:fecha
        WHERE IdCredito=:credito AND ReemplazadaDesde IS NULL
        """),
        params,
    )
    if anteriores.rowcount < 1:
        raise problema(
            409, "PLAN_VIGENTE_NO_DISPONIBLE", "No hay cuotas vigentes para versionar."
        )
    conn.execute(
        text("""
        UPDATE Credito.CreditoPlanAmortizacion SET EsVigente=0
        WHERE IdSolicitud=:solicitud AND EsVigente=1;
        UPDATE Credito.CreditoResumen SET EsVigente=0
        WHERE IdSolicitud=:solicitud AND EsVigente=1;
        """),
        params,
    )
    conn.execute(
        text("""
        INSERT Credito.CreditoResumen(IdSolicitud,Version,NumeroTotalCuotas,Vencimiento,
           Capital,Interes,TotalSeguros,TotalImpuestos,SaldoFinal,RegistradoPor)
        VALUES(:solicitud,:version,:cantidad,:vencimiento,:capital,:interes,:seguros,:impuestos,0,:actor)
        """),
        {
            **params,
            "cantidad": len(plan.plan),
            "vencimiento": plan.plan[-1].vencimiento,
            "capital": fila.Capital,
            "interes": plan.total_intereses,
            "seguros": plan.total_seguros,
            "impuestos": plan.total_impuestos,
        },
    )
    conn.execute(
        text("""
        INSERT Credito.CreditoPlanAmortizacion(IdSolicitud,Version,Numero,Vencimiento,
           SaldoInicial,Capital,Interes,TotalSeguros,TotalImpuestos,Valor,SaldoFinal,MotivoVersion)
        VALUES(:solicitud,:version,:numero,:vencimiento,:saldo_inicial,:capital,:interes,
           :total_seguros,:total_impuestos,:valor,:saldo_final,:motivo)
        """),
        [{**params, **cuota.model_dump()} for cuota in plan.plan],
    )
    conn.execute(
        text("""
        INSERT Credito.CreditoCuota(IdSolicitud,IdPlanCuota,Numero,Vencimiento,CapitalOriginal,
           Interes,TotalSeguros,TotalImpuestos,IdCredito,VigenteDesde,InteresDevengadoAlInicio)
        SELECT IdSolicitud,IdPlanCuota,Numero,Vencimiento,Capital,Interes,TotalSeguros,
           TotalImpuestos,:credito,:fecha,CASE WHEN Numero=1 THEN :interes_previo END
        FROM Credito.CreditoPlanAmortizacion WHERE IdSolicitud=:solicitud AND Version=:version
        """),
        params,
    )
    return version


def aplicar(
    conn: Connection,
    *,
    credito: int,
    revision: int,
    agencia: str,
    actor: int,
    nivel: int,
) -> tuple[AplicacionRevision, bool]:
    if not conn.in_transaction():
        raise RuntimeError("La refinanciación requiere una transacción activa.")
    repository.bloquear_contabilizacion(conn)
    refinanciacion._bloquear_credito(conn, credito, agencia)
    params = {
        "credito": credito,
        "revision": revision,
        "agencia": agencia,
        "actor": actor,
    }
    fila = conn.execute(
        text("""
        SELECT r.*,c.Estado AS EstadoCredito,c.EstadoCartera,c.Condicion,c.IdSubProducto,
               c.FechaDesembolso,c.TasaNominalAnual,c.CapitalPendiente,susp.Suspendida,
               vigente.VersionOperativa,s.IdGarante,cl.Identificacion
        FROM Credito.CreditoRevisionSolicitud r WITH (UPDLOCK,HOLDLOCK)
        JOIN Credito.Credito c ON c.IdCredito=r.IdCredito
        JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=r.IdSolicitud
        JOIN Clientes.Cliente cl WITH (HOLDLOCK) ON cl.IdCliente=c.IdCliente
        OUTER APPLY (
            SELECT TOP (1) e.Suspendida FROM Credito.CreditoCarteraEvento e
            JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
            WHERE e.IdCredito=:credito ORDER BY f.Fecha DESC
        ) susp
        OUTER APPLY (
            SELECT MAX(p.Version) AS VersionOperativa FROM Credito.CreditoPlanAmortizacion p
            WHERE p.IdSolicitud=r.IdSolicitud AND p.EsVigente=1
        ) vigente
        WHERE r.IdCredito=:credito AND r.IdRevision=:revision AND c.IdAgencia=:agencia
        """),
        params,
    ).one_or_none()
    if fila is None:
        raise problema(404, "REVISION_NO_ENCONTRADA", "La revisión no existe.")
    resolucion._excluir_participantes(conn, fila._mapping, actor)
    propio = niveles.aprobador(conn, actor, nivel, fila.FechaContable).nivel
    if propio < fila.NivelRequerido:
        raise problema(
            403, "NIVEL_INSUFICIENTE", "El nivel no permite aplicar esta revisión."
        )
    if fila.Estado == "APLICADA":
        previa = conn.execute(
            text(
                "SELECT VersionPlan,IdAsiento FROM Credito.CreditoRevisionAplicada WHERE IdRevision=:revision"
            ),
            params,
        ).one()
        return AplicacionRevision(
            id_revision=revision,
            version_plan=previa.VersionPlan,
            id_asiento=previa.IdAsiento,
        ), False
    if fila.Estado != "PENDIENTE_APLICACION":
        raise problema(
            409, "REVISION_NO_AUTORIZADA", "La revisión todavía no puede aplicarse."
        )
    calendario = fijar_fecha_contable_actual(conn)
    fecha, id_fecha = calendario["fecha"], calendario["id_fecha_contable"]
    if repository.dia_cerrado(conn, id_fecha):
        raise problema(409, "REVISION_DIA_CERRADO", "El día contable está cerrado.")
    exigencia = refinanciacion_decision.exigencia_vigente(
        conn,
        solicitud=fila.IdSolicitud,
        monto=fila.Capital + fila.InteresCapitalizado,
        tipo=fila.Tipo,
        nivel=fila.NivelRequerido,
        votos=fila.AprobacionesRequeridas,
        fecha=fecha,
        agencia=agencia,
    )
    # Aplicar ejecuta lo ya aprobado: pide el nivel, no el órgano
    if niveles.aprobador(conn, actor, nivel, fecha).nivel < exigencia.nivel:
        raise problema(
            403,
            "NIVEL_INSUFICIENTE",
            "El nivel vigente no permite aplicar esta revisión.",
        )
    votos = conn.execute(
        text("""
        SELECT Decision,NivelJerarquia,Organo,COALESCE(Ponderacion,1) AS Ponderacion,
               CONVERT(int,JSON_VALUE(Motivos,'$.ponderacion')) AS PonderacionRequerida
        FROM Credito.CreditoRevisionVoto WITH (HOLDLOCK)
        WHERE IdRevision=:revision AND Decision='APROBAR'
        """),
        {"revision": revision},
    ).all()
    exigencia, firmas = refinanciacion_decision.con_votos(exigencia, votos)
    if not exigencia.completa(firmas):
        raise problema(
            409,
            "QUORUM_REVISION_DESACTUALIZADO",
            "La revisión requiere un nuevo quórum conforme a la política vigente.",
        )
    refinanciacion._validar_maximo(conn, fila.IdSolicitud, fecha)
    plan = _precondiciones(conn, fila, credito, fecha)
    condicion = _condicion(fila.Tipo)
    base = BaseDevengo(
        credito,
        agencia,
        fila.IdSubProducto,
        fila.Condicion.upper(),
        fila.Capital,
        fila.TasaNominalAnual,
    )
    instante = ahora_ecuador()
    asiento = reclasificar_capital(
        conn,
        revision=revision,
        base=base,
        condicion=condicion.upper(),
        fecha=fecha,
        id_fecha=id_fecha,
        actor=actor,
        instante=instante,
        plan=plan,
        suspendida=bool(fila.Suspendida),
    )
    version = _versionar(conn, fila, credito, fecha, actor, plan)
    conn.execute(
        text("""
        INSERT Credito.CreditoRevisionAplicada(IdRevision,IdSolicitud,VersionPlan,FechaContable,
            IdAsiento,CondicionAnterior,CondicionNueva,AplicadoPor)
        VALUES(:revision,:solicitud,:version,:fecha,:asiento,:anterior,:nueva,:actor);
        UPDATE Credito.Credito SET Condicion=:condicion,Estado='Vigente',EstadoCartera=:cartera
        WHERE IdCredito=:credito;
        UPDATE Credito.CreditoRevisionSolicitud SET Estado='APLICADA'
        WHERE IdRevision=:revision AND Estado='PENDIENTE_APLICACION';
        """),
        {
            **params,
            "solicitud": fila.IdSolicitud,
            "version": version,
            "fecha": fecha,
            "asiento": asiento,
            "anterior": fila.Condicion.upper(),
            "nueva": condicion.upper(),
            "condicion": condicion,
            "cartera": "NoDevenga" if fila.Suspendida else "PorVencer",
        },
    )
    if plan.interes_previo_revision and not fila.Suspendida:
        trasladar_interes(
            conn,
            revision=revision,
            base=base,
            condicion=condicion.upper(),
            fecha=fecha,
            id_fecha=id_fecha,
            actor=actor,
            instante=instante,
            monto=plan.interes_previo_revision,
        )
    trasladar_provision(
        conn,
        revision=revision,
        base=base,
        condicion=condicion.upper(),
        fecha=fecha,
        id_fecha=id_fecha,
        actor=actor,
        instante=instante,
    )
    return AplicacionRevision(
        id_revision=revision, version_plan=version, id_asiento=asiento
    ), True
