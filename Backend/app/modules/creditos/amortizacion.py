"""Cálculo puro de la tabla de amortización (CRE-02). No toca la base de datos.

Supuestos de negocio (confirmar con el equipo):
- Tasa mensual = tasa nominal anual / 12, sobre el saldo pendiente. Un subproducto con
  días reales usa tasa × días del período / base (PAR-I03, `parametros/calendario.py`).
- Seguro "Porcentaje": valor% del saldo inicial de cada cuota. "Fijo": valor por cuota.
- Impuesto "Porcentaje": valor% del monto del crédito, cobrado una vez y repartido
  en partes iguales entre las cuotas. "Fijo": valor total repartido igual.
- Todo se redondea a 2 decimales (mitad hacia arriba). La última cuota absorbe la
  diferencia de redondeo para que el saldo final sea exactamente 0.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from app.modules.creditos.schemas import CuotaSimulada, SistemaAmortizacion
from app.modules.parametros.calendario import (
    BASE_360,
    Periodo,
    periodos,
    redondear,
    sumar_meses,
    tasa_periodo,
)

__all__ = [
    "calcular_plan",
    "recalcular_capital_interes_abono",
    "redondear",
    "sumar_meses",
]

_CIEN = Decimal(100)
_PORCENTAJE = "porcentaje"


def _cuota_francesa(monto: Decimal, tasas: Sequence[Decimal]) -> Decimal:
    """Cuota igual en todos los períodos, aunque la tasa cambie con sus días."""
    tasa, plazo = tasas[0], len(tasas)
    if any(otra != tasa for otra in tasas):
        factor, valor_presente = Decimal(1), Decimal(0)
        for otra in tasas:
            factor *= 1 + otra
            valor_presente += 1 / factor
        return monto / valor_presente
    if tasa == 0:
        return monto / plazo
    factor = (1 + tasa) ** plazo
    return monto * tasa * factor / (factor - 1)


def _es_porcentaje(rubro: dict[str, Any]) -> bool:
    return str(rubro["tipo_calculo"]).strip().lower() == _PORCENTAJE


def _seguro_por_cuota(rubro: dict[str, Any], saldo_inicial: Decimal) -> Decimal:
    valor = Decimal(rubro["valor"])
    if _es_porcentaje(rubro):
        return redondear(saldo_inicial * valor / _CIEN)
    return redondear(valor)


def _impuesto_total(rubro: dict[str, Any], monto: Decimal) -> Decimal:
    valor = Decimal(rubro["valor"])
    if _es_porcentaje(rubro):
        return redondear(monto * valor / _CIEN)
    return redondear(valor)


def calcular_plan(
    *,
    monto: Decimal,
    plazo_meses: int,
    tasa_nominal_anual: Decimal,
    sistema: SistemaAmortizacion,
    primer_vencimiento: date,
    seguros: Sequence[dict[str, Any]],
    impuestos: Sequence[dict[str, Any]],
    cuota_francesa_fija: Decimal | None = None,
    interes_primer_periodo: Decimal | None = None,
    fechas: Sequence[Periodo] | None = None,
    base_dias: int = BASE_360,
) -> list[CuotaSimulada]:
    """Sin `fechas`, cada cuota es de un mes completo y vence en su día contractual."""
    fechas = fechas or periodos(primer_vencimiento, primer_vencimiento, plazo_meses)
    tasas = [
        tasa_periodo(tasa_nominal_anual, periodo.dias, base_dias) for periodo in fechas
    ]
    base_cuota = monto
    if interes_primer_periodo is not None:
        diferencia = interes_primer_periodo - monto * tasas[0]
        base_cuota += diferencia / (1 + tasas[0])
    cuota_francesa = (
        (cuota_francesa_fija or redondear(_cuota_francesa(base_cuota, tasas)))
        if sistema is SistemaAmortizacion.FRANCES
        else Decimal(0)
    )
    capital_aleman = redondear(monto / plazo_meses)

    impuesto_total = sum((_impuesto_total(r, monto) for r in impuestos), Decimal(0))
    impuesto_por_cuota = redondear(impuesto_total / plazo_meses)

    plan: list[CuotaSimulada] = []
    saldo = monto
    impuesto_acumulado = Decimal(0)
    for numero, (periodo, tasa) in enumerate(zip(fechas, tasas, strict=True), start=1):
        ultima = numero == plazo_meses
        interes = (
            interes_primer_periodo
            if numero == 1 and interes_primer_periodo is not None
            else redondear(saldo * tasa)
        )
        if ultima:
            capital = saldo
        elif sistema is SistemaAmortizacion.FRANCES:
            capital = min(cuota_francesa - interes, saldo)
        else:
            capital = min(capital_aleman, saldo)
        total_seguros = sum((_seguro_por_cuota(r, saldo) for r in seguros), Decimal(0))
        total_impuestos = (
            impuesto_total - impuesto_acumulado if ultima else impuesto_por_cuota
        )
        impuesto_acumulado += total_impuestos
        saldo_final = saldo - capital
        plan.append(
            CuotaSimulada(
                numero=numero,
                vencimiento=periodo.vencimiento,
                vencimiento_original=(
                    periodo.contractual
                    if periodo.contractual != periodo.vencimiento
                    else None
                ),
                saldo_inicial=saldo,
                capital=capital,
                interes=interes,
                total_seguros=total_seguros,
                total_impuestos=total_impuestos,
                valor=capital + interes + total_seguros + total_impuestos,
                saldo_final=saldo_final,
            )
        )
        saldo = saldo_final
    return plan


def recalcular_capital_interes_abono(
    *,
    capital_pendiente: Decimal,
    abono_capital: Decimal,
    plazo_restante: int,
    tasa_nominal_anual: Decimal,
    sistema: SistemaAmortizacion,
    primer_vencimiento: date,
    cuota_francesa_fija: Decimal | None = None,
    interes_primer_periodo: Decimal | None = None,
    seguros: Sequence[dict[str, Any]] = (),
    fechas: Sequence[Periodo] | None = None,
    base_dias: int = BASE_360,
) -> list[CuotaSimulada]:
    """Reamortiza capital e interes; los rubros pendientes se concilian aparte."""
    if (
        not capital_pendiente.is_finite()
        or not abono_capital.is_finite()
        or not tasa_nominal_anual.is_finite()
        or not 0 < abono_capital < capital_pendiente
        or abono_capital != redondear(abono_capital)
        or capital_pendiente != redondear(capital_pendiente)
        or tasa_nominal_anual < 0
        or not 1 <= plazo_restante <= 600
    ):
        raise ValueError("Condiciones del abono a capital incompatibles.")
    saldo = capital_pendiente - abono_capital
    plazo = plazo_restante
    fechas = fechas or periodos(primer_vencimiento, primer_vencimiento, plazo_restante)
    if cuota_francesa_fija is not None:
        if (
            sistema is not SistemaAmortizacion.FRANCES
            or not cuota_francesa_fija.is_finite()
            or cuota_francesa_fija <= 0
            or cuota_francesa_fija != redondear(cuota_francesa_fija)
        ):
            raise ValueError(
                "La cuota fija requiere un plan frances y un valor valido."
            )
        restante = saldo
        for plazo in range(1, plazo_restante):
            tasa = tasa_periodo(tasa_nominal_anual, fechas[plazo - 1].dias, base_dias)
            interes = (
                interes_primer_periodo
                if plazo == 1 and interes_primer_periodo is not None
                else redondear(restante * tasa)
            )
            capital = cuota_francesa_fija - interes
            if capital <= 0:
                raise ValueError("La cuota fija no amortiza capital.")
            restante -= capital
            if restante <= 0:
                break
        else:
            raise ValueError("El abono no reduce el plazo con la cuota indicada.")
    plan = calcular_plan(
        monto=saldo,
        plazo_meses=plazo,
        tasa_nominal_anual=tasa_nominal_anual,
        sistema=sistema,
        primer_vencimiento=primer_vencimiento,
        seguros=seguros,
        impuestos=(),
        cuota_francesa_fija=cuota_francesa_fija,
        interes_primer_periodo=interes_primer_periodo,
        fechas=fechas[:plazo],
        base_dias=base_dias,
    )
    if any(cuota.capital <= 0 for cuota in plan):
        raise ValueError("El nuevo plan contiene cuotas sin amortizacion.")
    return plan
