"""Cálculo y persistencia de una revisión del plan por abono a capital."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.creditos import amortizacion, calendario_plan, plan_versionado
from app.modules.creditos.devengo_contractual import interes_del_periodo
from app.modules.creditos.schemas import CuotaSimulada, Simulacion, SistemaAmortizacion
from app.modules.parametros import calendario


class ModalidadAbono(StrEnum):
    CUOTA = "ReducirCuota"
    PLAZO = "ReducirPlazo"


@dataclass(frozen=True)
class RevisionAbono:
    solicitud: int
    fecha: date
    modalidad: ModalidadAbono
    monto: Decimal
    ids_cuota: tuple[int, ...]
    version_anterior: int
    interes_previo: Decimal
    anterior: list[CuotaSimulada]
    nuevo: Simulacion

    @property
    def huella(self) -> str:
        texto = (
            f"{self.fecha}:{self.modalidad}:{self.version_anterior}:{self.ids_cuota}:"
            f"{self.nuevo.model_dump_json()}"
        )
        return sha256(texto.encode()).hexdigest()


def calcular(
    conn: Connection,
    credito: int,
    fecha: date,
    monto: Decimal,
    modalidad: ModalidadAbono,
) -> RevisionAbono:
    datos = conn.execute(
        text("""
            SELECT c.IdSolicitud,c.CapitalPendiente,c.TasaNominalAnual,c.FechaDesembolso,
                   s.SistemaAmortizacion,p.VersionPlan,p.PlanEstructurado
            FROM Credito.Credito c WITH (UPDLOCK,HOLDLOCK)
            JOIN Credito.CreditoSolicitud s WITH (UPDLOCK,HOLDLOCK) ON s.IdSolicitud=c.IdSolicitud
            OUTER APPLY (
                SELECT TOP (1) d.VersionPlan,d.PlanEstructurado
                FROM Credito.CreditoPlanDocumento d WITH (HOLDLOCK)
                WHERE d.IdSolicitud=c.IdSolicitud AND NOT EXISTS (
                  SELECT 1 FROM Credito.CreditoAbonoPlan a WHERE a.IdSolicitud=d.IdSolicitud
                    AND a.VersionPlan=d.VersionPlan AND a.ReversadoDesde IS NOT NULL
                ) ORDER BY d.VersionPlan DESC
            ) p
            WHERE c.IdCredito=:credito
        """),
        {"credito": credito},
    ).one()
    capital = datos.CapitalPendiente
    if monto >= capital or monto <= 0:
        raise problema(
            422,
            "ABONO_MONTO_INVALIDO",
            "El abono debe ser menor que el saldo de capital.",
        )
    filas = conn.execute(
        text("""
            SELECT IdCuota,Numero,Vencimiento,VigenteDesde,InteresDevengadoAlInicio,
                   CapitalOriginal-CapitalAbonado AS Capital,
                   Interes-InteresPagado AS Interes,TotalSeguros-SegurosPagados AS Seguros,
                   TotalImpuestos-ImpuestosPagados AS Impuestos
            FROM Credito.CreditoCuota WITH (UPDLOCK,HOLDLOCK)
            WHERE IdCredito=:credito AND ReemplazadaDesde IS NULL
              AND Estado NOT IN ('PAGADA','CANCELADA')
            ORDER BY Numero,IdCuota
        """),
        {"credito": credito},
    ).all()
    if not filas or filas[0].Vencimiento <= fecha:
        raise problema(
            409,
            "ABONO_CUOTAS_EXIGIBLES",
            "Pague las obligaciones exigibles antes de abonar a capital.",
        )
    if (
        sum((f.Capital for f in filas), Decimal(0)) != capital
        or not datos.PlanEstructurado
    ):
        raise problema(
            409,
            "ABONO_PLAN_INCONSISTENTE",
            "No se pudo conciliar el saldo con el plan vigente.",
        )
    plan_documental = Simulacion.model_validate_json(datos.PlanEstructurado)
    seguros = (
        [r.model_dump() for r in plan_documental.condiciones_seguro.rubros]
        if plan_documental.condiciones_seguro
        else []
    )
    if any(f.Seguros for f in filas) and not seguros:
        raise problema(
            409,
            "ABONO_SEGURO_NO_CONCILIADO",
            "El plan no identifica las condiciones del seguro.",
        )
    anterior: list[CuotaSimulada] = []
    saldo = capital
    for fila in filas:
        anterior.append(
            CuotaSimulada(
                numero=fila.Numero,
                vencimiento=fila.Vencimiento,
                saldo_inicial=saldo,
                capital=fila.Capital,
                interes=fila.Interes,
                total_seguros=fila.Seguros,
                total_impuestos=fila.Impuestos,
                valor=fila.Capital + fila.Interes + fila.Seguros + fila.Impuestos,
                saldo_final=saldo - fila.Capital,
            )
        )
        saldo -= fila.Capital
    inicio = (
        conn.execute(
            text("""
            SELECT MAX(Vencimiento) FROM Credito.CreditoCuota WITH (HOLDLOCK)
            WHERE IdCredito=:credito AND ReemplazadaDesde IS NULL AND Vencimiento<:primera
        """),
            {"credito": credito, "primera": filas[0].Vencimiento},
        ).scalar_one()
        or datos.FechaDesembolso
    )
    # En un nuevo abono, el plan actual ya incorpora el interés del tramo anterior.
    regla = calendario_plan.regla_pendiente(plan_documental, filas[0].Numero)
    base_dias = regla.base_dias if regla else calendario.BASE_360
    fechas = calendario_plan.periodos_pendientes(
        plan_documental, regla, [(f.Numero, f.Vencimiento) for f in filas]
    )
    nuevo_mes = calendario.interes_simple(
        capital - monto, datos.TasaNominalAnual, fechas[0].dias, base_dias
    )
    vencimiento = filas[0].Vencimiento
    arrastre = filas[0].InteresDevengadoAlInicio
    inicio_actual = filas[0].VigenteDesde if arrastre is not None else inicio
    arrastre = arrastre or Decimal(0)
    interes_previo = arrastre + interes_del_periodo(
        inicio_actual, vencimiento, fecha, filas[0].Interes - arrastre
    )
    interes_inicial = (
        interes_previo
        + nuevo_mes
        - interes_del_periodo(inicio, vencimiento, fecha, nuevo_mes)
    )
    cuota_fija = (
        filas[0].Capital + filas[0].Interes
        if modalidad is ModalidadAbono.PLAZO
        else None
    )
    try:
        recalculadas = amortizacion.recalcular_capital_interes_abono(
            capital_pendiente=capital,
            abono_capital=monto,
            plazo_restante=len(filas),
            tasa_nominal_anual=datos.TasaNominalAnual,
            sistema=SistemaAmortizacion(datos.SistemaAmortizacion),
            primer_vencimiento=vencimiento,
            cuota_francesa_fija=cuota_fija,
            interes_primer_periodo=interes_inicial,
            seguros=seguros,
            fechas=fechas,
            base_dias=base_dias,
        )
    except ValueError as error:
        raise problema(422, "ABONO_MODALIDAD_NO_APLICABLE", str(error)) from error
    impuestos = sum((f.Impuestos for f in filas), Decimal(0))
    cuotas = []
    acumulado = Decimal(0)
    for orden, cuota in enumerate(recalculadas, start=1):
        corte = amortizacion.redondear(impuestos * orden / len(recalculadas))
        impuesto = corte - acumulado
        acumulado = corte
        cuotas.append(
            cuota.model_copy(
                update={
                    "numero": filas[orden - 1].Numero,
                    "total_impuestos": impuesto,
                    "valor": cuota.valor + impuesto,
                }
            )
        )
    if modalidad is ModalidadAbono.CUOTA and cuotas[0].valor >= anterior[0].valor:
        raise problema(
            422,
            "ABONO_NO_REDUCE_CUOTA",
            "El monto indicado no reduce el importe de la cuota.",
        )
    if modalidad is ModalidadAbono.PLAZO and cuotas[0].valor != anterior[0].valor:
        raise problema(
            422,
            "ABONO_CUOTA_TOTAL_NO_CONSERVADA",
            "Los cargos del plan impiden conservar el total de la cuota con esta modalidad.",
        )
    nuevo = Simulacion(
        tasa_nominal_anual=datos.TasaNominalAnual,
        cuota_referencial=cuotas[0].valor,
        total_intereses=sum((q.interes for q in cuotas), Decimal(0)),
        total_seguros=sum((q.total_seguros for q in cuotas), Decimal(0)),
        total_impuestos=impuestos,
        costo_total=sum((q.valor for q in cuotas), Decimal(0)),
        plan=cuotas,
        condiciones_seguro=plan_documental.condiciones_seguro,
        regla_calendario=regla,
    )
    return RevisionAbono(
        datos.IdSolicitud,
        fecha,
        modalidad,
        monto,
        tuple(f.IdCuota for f in filas),
        datos.VersionPlan,
        interes_previo,
        anterior,
        nuevo,
    )


def guardar(
    conn: Connection,
    credito: int,
    transaccion: int,
    actor: int,
    revision: RevisionAbono,
) -> int:
    solicitud = revision.solicitud
    plan = revision.nuevo
    version_minima = conn.execute(
        text("""
            SELECT COALESCE(MAX(Version),0)+1 FROM Credito.CreditoPlanAmortizacion WITH (UPDLOCK,HOLDLOCK)
            WHERE IdSolicitud=:solicitud
        """),
        {"solicitud": solicitud},
    ).scalar_one()
    version_anterior = conn.execute(
        text("""
            SELECT MAX(Version) FROM Credito.CreditoPlanAmortizacion WITH (UPDLOCK,HOLDLOCK)
            WHERE IdSolicitud=:solicitud AND EsVigente=1
        """),
        {"solicitud": solicitud},
    ).scalar_one()
    if version_anterior is None:
        raise problema(
            409,
            "ABONO_PLAN_INCONSISTENTE",
            "No se encontró la versión operativa del plan.",
        )
    version = plan_versionado.guardar_plan(
        conn, solicitud, plan, revision.fecha, version_minima=version_minima
    )
    parametros = {
        "solicitud": solicitud,
        "version": version,
        "fecha": revision.fecha,
        "credito": credito,
        "desde": plan.plan[0].numero,
        "motivo": revision.modalidad.value,
        "interes_previo": revision.interes_previo,
    }
    reemplazadas = conn.execute(
        text("""
        UPDATE Credito.CreditoCuota SET ReemplazadaDesde=:fecha
        WHERE IdCredito=:credito AND Numero>=:desde AND ReemplazadaDesde IS NULL
    """),
        parametros,
    )
    if reemplazadas.rowcount != len(revision.ids_cuota):
        raise problema(
            409,
            "ABONO_PLAN_DESACTUALIZADO",
            "Las cuotas cambiaron antes de aplicar el abono.",
        )
    conn.execute(
        text("""
        UPDATE Credito.CreditoPlanAmortizacion SET EsVigente=0
        WHERE IdSolicitud=:solicitud AND EsVigente=1;
        UPDATE Credito.CreditoResumen SET EsVigente=0 WHERE IdSolicitud=:solicitud AND EsVigente=1;
    """),
        parametros,
    )
    conn.execute(
        text("""
        INSERT Credito.CreditoResumen(IdSolicitud,Version,NumeroTotalCuotas,Vencimiento,
            Capital,Interes,TotalSeguros,TotalImpuestos,SaldoFinal,RegistradoPor)
        VALUES(:solicitud,:version,:cantidad,:vencimiento,:capital,:interes,:seguros,:impuestos,0,:actor)
    """),
        {
            **parametros,
            "cantidad": len(plan.plan),
            "vencimiento": plan.plan[-1].vencimiento,
            "capital": plan.plan[0].saldo_inicial,
            "interes": plan.total_intereses,
            "seguros": plan.total_seguros,
            "impuestos": plan.total_impuestos,
            "actor": actor,
        },
    )
    conn.execute(
        text("""
        INSERT Credito.CreditoPlanAmortizacion(IdSolicitud,Version,Numero,Vencimiento,SaldoInicial,
            Capital,Interes,TotalSeguros,TotalImpuestos,Valor,SaldoFinal,MotivoVersion)
        VALUES(:solicitud,:version,:numero,:vencimiento,:saldo_inicial,
            :capital,:interes,:total_seguros,:total_impuestos,:valor,:saldo_final,:motivo)
    """),
        [{**parametros, **cuota.model_dump()} for cuota in plan.plan],
    )
    conn.execute(
        text("""
        INSERT Credito.CreditoCuota(IdSolicitud,IdPlanCuota,Numero,Vencimiento,CapitalOriginal,
            Interes,TotalSeguros,TotalImpuestos,IdCredito,VigenteDesde,InteresDevengadoAlInicio)
        SELECT IdSolicitud,IdPlanCuota,Numero,Vencimiento,Capital,Interes,TotalSeguros,
               TotalImpuestos,:credito,:fecha,CASE WHEN Numero=:desde THEN :interes_previo END
        FROM Credito.CreditoPlanAmortizacion WHERE IdSolicitud=:solicitud AND Version=:version;
        INSERT Credito.CreditoAbonoPlan(IdTransaccion,IdCredito,IdSolicitud,VersionPlan,
            Modalidad,Motivo,VersionAnterior,VigenteDesde)
        VALUES(:transaccion,:credito,:solicitud,:version,:motivo,:detalle,:version_anterior,:fecha);
    """),
        {
            **parametros,
            "transaccion": transaccion,
            "version_anterior": version_anterior,
            "detalle": f"Abono a capital: {revision.modalidad.value}",
        },
    )
    conn.execute(
        text("""
            INSERT Credito.CreditoAbonoCuotaAnterior(IdTransaccion,IdCuota)
            VALUES(:transaccion,:cuota)
        """),
        [{"transaccion": transaccion, "cuota": id_} for id_ in revision.ids_cuota],
    )
    return version


def reversar_plan(
    conn: Connection, transaccion: int, credito: int, fecha: date
) -> None:
    datos = conn.execute(
        text("""
        SELECT a.IdSolicitud,a.VersionPlan,a.VersionAnterior
        FROM Credito.CreditoAbonoPlan a WITH (UPDLOCK,HOLDLOCK)
        WHERE a.IdTransaccion=:transaccion AND a.IdCredito=:credito AND a.ReversadoDesde IS NULL
          AND a.VigenteDesde<=:fecha AND EXISTS (
            SELECT 1 FROM Credito.CreditoPlanAmortizacion p WITH (UPDLOCK,HOLDLOCK)
            WHERE p.IdSolicitud=a.IdSolicitud AND p.Version=a.VersionPlan AND p.EsVigente=1
          )
    """),
        {"transaccion": transaccion, "credito": credito, "fecha": fecha},
    ).one_or_none()
    if datos is None:
        raise problema(
            409,
            "REVERSO_ABONO_PLAN_DESACTUALIZADO",
            "Solo puede reversarse el último plan vigente.",
        )
    args = {
        "transaccion": transaccion,
        "credito": credito,
        "fecha": fecha,
        "solicitud": datos.IdSolicitud,
        "version": datos.VersionPlan,
        "anterior": datos.VersionAnterior,
    }
    conn.execute(
        text("""
        UPDATE q SET ReemplazadaDesde=:fecha FROM Credito.CreditoCuota q
        JOIN Credito.CreditoPlanAmortizacion p ON p.IdPlanCuota=q.IdPlanCuota
        WHERE q.IdCredito=:credito AND p.Version=:version AND q.ReemplazadaDesde IS NULL;
        UPDATE q SET ReemplazadaDesde=NULL FROM Credito.CreditoCuota q
        JOIN Credito.CreditoAbonoCuotaAnterior a ON a.IdCuota=q.IdCuota
        WHERE a.IdTransaccion=:transaccion AND q.IdCredito=:credito;
        UPDATE Credito.CreditoPlanAmortizacion SET EsVigente=0
        WHERE IdSolicitud=:solicitud AND Version=:version;
        UPDATE Credito.CreditoPlanAmortizacion SET EsVigente=1
        WHERE IdSolicitud=:solicitud AND Version=:anterior;
        UPDATE Credito.CreditoResumen SET EsVigente=0 WHERE IdSolicitud=:solicitud AND Version=:version;
        UPDATE Credito.CreditoResumen SET EsVigente=1 WHERE IdSolicitud=:solicitud AND Version=:anterior;
        UPDATE Credito.CreditoAbonoPlan SET ReversadoDesde=:fecha WHERE IdTransaccion=:transaccion;
    """),
        args,
    )
