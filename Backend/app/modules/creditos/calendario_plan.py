"""Regla de calendario del subproducto aplicada a un plan de crédito (PAR-I03, #867).

El plan guarda la regla con la que se calculó. El desembolso y el abono a capital usan esa,
no la vigente del producto: un cambio posterior no altera un crédito ya otorgado.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import Connection

from app.modules.creditos import amortizacion
from app.modules.creditos.schemas import (
    CuotaSimulada,
    ReglaCalendarioPlan,
    Simulacion,
    SistemaAmortizacion,
)
from app.modules.parametros import feriados_repository
from app.modules.parametros.calendario import (
    DIAS_MES_COMPLETO,
    REGLA_BASE,
    ConteoMeses,
    Desplazamiento,
    Periodo,
    Regla,
    periodos,
    rango_feriados,
)


def documentar(regla: Regla, inicio: date) -> ReglaCalendarioPlan | None:
    """None con la regla de siempre: esos planes conservan su formato."""
    if regla == REGLA_BASE:
        return None
    return ReglaCalendarioPlan.model_validate(
        {
            "desplazamiento": regla.desplazamiento,
            "base_dias": regla.base_dias,
            "conteo_meses": regla.conteo_meses,
            "inicio": inicio,
        }
    )


def regla_de(plan: Simulacion) -> Regla:
    guardada = plan.regla_calendario
    if guardada is None:
        return REGLA_BASE
    return Regla(guardada.desplazamiento, guardada.base_dias, guardada.conteo_meses)


def contractual(cuota: CuotaSimulada) -> date:
    return cuota.vencimiento_original or cuota.vencimiento


def fechas(
    conn: Connection,
    regla: Regla,
    *,
    inicio: date,
    primer_vencimiento: date,
    plazo_meses: int,
    agencia: str | None,
) -> list[Periodo]:
    """Los feriados solo se leen si la regla mueve fechas."""
    feriados: frozenset[date] = frozenset()
    if regla.desplazamiento is not Desplazamiento.NINGUNO:
        feriados = feriados_repository.dias_feriados(
            conn, *rango_feriados(primer_vencimiento, plazo_meses), agencia
        )
    return periodos(inicio, primer_vencimiento, plazo_meses, regla, feriados)


def dias_del_plan(plan: Simulacion) -> list[int]:
    """Días con los que se calculó el interés de cada cuota."""
    guardada = plan.regla_calendario
    if guardada is None or guardada.conteo_meses is ConteoMeses.COMPLETOS:
        return [DIAS_MES_COMPLETO] * len(plan.plan)
    dias, anterior = [], guardada.inicio
    for cuota in plan.plan:
        fecha = contractual(cuota)
        dias.append((fecha - anterior).days)
        anterior = fecha
    return dias


def movida(periodo: Periodo) -> date | None:
    """Fecha contractual si el vencimiento se movió."""
    if periodo.contractual == periodo.vencimiento:
        return None
    return periodo.contractual


def recalcular(
    aprobado: Simulacion,
    nuevas: Sequence[Periodo],
    inicio: date,
    sistema: SistemaAmortizacion,
) -> Simulacion:
    """Pasa el plan aprobado a las fechas del desembolso. Con días reales, si cambian los
    días de algún período, el interés se recalcula con la misma tasa, plazo y seguros."""
    regla = regla_de(aprobado)
    documento = documentar(regla, inicio)
    if [p.dias for p in nuevas] == dias_del_plan(aprobado):
        cuotas = [
            cuota.model_copy(
                update={
                    "vencimiento": p.vencimiento,
                    "vencimiento_original": movida(p),
                }
            )
            for cuota, p in zip(aprobado.plan, nuevas, strict=True)
        ]
        return aprobado.model_copy(
            update={"plan": cuotas, "regla_calendario": documento}
        )
    condiciones = aprobado.condiciones_seguro
    cuotas = amortizacion.calcular_plan(
        monto=sum((c.capital for c in aprobado.plan), Decimal(0)),
        plazo_meses=len(aprobado.plan),
        tasa_nominal_anual=aprobado.tasa_nominal_anual,
        sistema=sistema,
        primer_vencimiento=nuevas[0].contractual,
        seguros=[r.model_dump() for r in condiciones.rubros] if condiciones else [],
        impuestos=[{"tipo_calculo": "Fijo", "valor": aprobado.total_impuestos}],
        fechas=nuevas,
        base_dias=regla.base_dias,
    )
    return aprobado.model_copy(
        update={
            "plan": cuotas,
            "regla_calendario": documento,
            "cuota_referencial": cuotas[0].valor,
            "total_intereses": sum((c.interes for c in cuotas), Decimal(0)),
            "total_seguros": sum((c.total_seguros for c in cuotas), Decimal(0)),
            "costo_total": sum((c.valor for c in cuotas), Decimal(0)),
        }
    )


def al_desembolso(
    conn: Connection,
    aprobado: Simulacion,
    *,
    fecha: date,
    primer_vencimiento: date,
    sistema: str,
    agencia: str,
) -> Simulacion:
    """El plan aprobado con las fechas que resultan de la fecha real del desembolso."""
    if aprobado.regla_calendario is None:
        return aprobado
    nuevas = fechas(
        conn,
        regla_de(aprobado),
        inicio=fecha,
        primer_vencimiento=primer_vencimiento,
        plazo_meses=len(aprobado.plan),
        agencia=agencia,
    )
    return recalcular(aprobado, nuevas, fecha, SistemaAmortizacion(sistema.upper()))


def regla_pendiente(documento: Simulacion, primera: int) -> ReglaCalendarioPlan | None:
    """La regla del plan contando desde la fecha contractual de la cuota anterior a la
    primera pendiente. Si el documento ya no la tiene, vale el inicio que guardó."""
    regla = documento.regla_calendario
    if regla is None:
        return None
    inicio = next(
        (contractual(c) for c in documento.plan if c.numero == primera - 1),
        regla.inicio,
    )
    return regla.model_copy(update={"inicio": inicio})


def periodos_pendientes(
    documento: Simulacion,
    regla: ReglaCalendarioPlan | None,
    cuotas: Sequence[tuple[int, date]],
) -> list[Periodo]:
    """Períodos de las cuotas pendientes (número y vencimiento) con las fechas ya pactadas."""
    if regla is None:
        return [Periodo(fecha, fecha, DIAS_MES_COMPLETO) for _, fecha in cuotas]
    pactadas = {c.numero: contractual(c) for c in documento.plan}
    anterior = regla.inicio
    resultado: list[Periodo] = []
    for numero, vencimiento in cuotas:
        fecha = pactadas.get(numero, vencimiento)
        reales = regla.conteo_meses is ConteoMeses.REALES
        dias = (fecha - anterior).days if reales else DIAS_MES_COMPLETO
        resultado.append(Periodo(fecha, vencimiento, dias))
        anterior = fecha
    return resultado
