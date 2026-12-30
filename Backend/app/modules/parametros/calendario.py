"""Cálculo único de días, vencimientos e intereses de créditos y cuentas (PAR-I03, #867).

No toca la base de datos: quien llama entrega la regla vigente del subproducto y los
feriados de su agencia. Convenciones:

- Un mes completo cuenta 30 días. Con base 360, tasa × 30 / 360 es tasa / 12.
- Con días reales, cada período mide los días entre sus fechas contractuales. Mover un
  vencimiento por feriado no cambia esos días ni el valor de la cuota.
- No es hábil el sábado, el domingo ni el feriado nacional o de la ciudad de la agencia.
  Cada vencimiento se mueve desde su propia fecha contractual, sin arrastrar el anterior.
"""

import calendar
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

BASE_360 = 360
BASE_365 = 365
BASES = frozenset({BASE_360, BASE_365})
DIAS_MES_COMPLETO = 30
# Días que se leen a cada lado del plan para poder mover su primera y su última fecha
MARGEN_FERIADOS = timedelta(days=60)

_CENTAVO = Decimal("0.01")
_MILLONESIMO = Decimal("0.000001")
_UN_DIA = timedelta(days=1)
_SABADO = 5


class Desplazamiento(StrEnum):
    """Qué hace un vencimiento que cae en un día no hábil."""

    NINGUNO = "NINGUNO"
    SIGUIENTE = "SIGUIENTE"
    ANTERIOR = "ANTERIOR"


class ConteoMeses(StrEnum):
    COMPLETOS = "COMPLETOS"
    REALES = "REALES"


@dataclass(frozen=True)
class Regla:
    """Sin una regla registrada rige la de siempre: 360, meses completos y sin mover."""

    desplazamiento: Desplazamiento = Desplazamiento.NINGUNO
    base_dias: int = BASE_360
    conteo_meses: ConteoMeses = ConteoMeses.COMPLETOS

    def __post_init__(self) -> None:
        if self.base_dias not in BASES:
            raise ValueError("La base de cálculo debe ser de 360 o 365 días.")


REGLA_BASE = Regla()


@dataclass(frozen=True)
class Periodo:
    contractual: date
    vencimiento: date
    dias: int


def redondear(valor: Decimal) -> Decimal:
    return valor.quantize(_CENTAVO, rounding=ROUND_HALF_UP)


def sumar_meses(base: date, meses: int) -> date:
    """Suma meses calendario; si el día no existe, usa el último del mes (31-ene → 28-feb)."""
    indice = base.month - 1 + meses
    anio = base.year + indice // 12
    mes = indice % 12 + 1
    return date(anio, mes, min(base.day, calendar.monthrange(anio, mes)[1]))


def es_habil(fecha: date, feriados: Collection[date]) -> bool:
    return fecha.weekday() < _SABADO and fecha not in feriados


def mover(
    fecha: date, desplazamiento: Desplazamiento, feriados: Collection[date]
) -> date:
    if desplazamiento is Desplazamiento.NINGUNO:
        return fecha
    paso = _UN_DIA if desplazamiento is Desplazamiento.SIGUIENTE else -_UN_DIA
    while not es_habil(fecha, feriados):
        fecha += paso
    return fecha


def rango_feriados(primer_vencimiento: date, plazo_meses: int) -> tuple[date, date]:
    """Rango que hay que leer para mover todas las fechas del plan."""
    ultimo = sumar_meses(primer_vencimiento, plazo_meses - 1)
    return primer_vencimiento - MARGEN_FERIADOS, ultimo + MARGEN_FERIADOS


def periodos(
    inicio: date,
    primer_vencimiento: date,
    plazo_meses: int,
    regla: Regla = REGLA_BASE,
    feriados: Collection[date] = frozenset(),
) -> list[Periodo]:
    """Fechas y días de cada cuota mensual. El primer período cuenta desde `inicio`."""
    resultado: list[Periodo] = []
    anterior = inicio
    for numero in range(plazo_meses):
        contractual = sumar_meses(primer_vencimiento, numero)
        dias = DIAS_MES_COMPLETO
        if regla.conteo_meses is ConteoMeses.REALES:
            dias = (contractual - anterior).days
            if dias <= 0:
                raise ValueError("El primer vencimiento debe ser posterior al inicio.")
        resultado.append(
            Periodo(
                contractual, mover(contractual, regla.desplazamiento, feriados), dias
            )
        )
        anterior = contractual
    return resultado


def _validar(capital: Decimal, tasa_anual: Decimal, dias: int, base_dias: int) -> None:
    if not capital.is_finite() or not tasa_anual.is_finite():
        raise ValueError("El capital y la tasa deben ser finitos.")
    if dias < 0 or base_dias not in BASES:
        raise ValueError("Los días o la base de cálculo no son válidos.")


def tasa_periodo(
    tasa_anual: Decimal, dias: int = DIAS_MES_COMPLETO, base_dias: int = BASE_360
) -> Decimal:
    _validar(Decimal(0), tasa_anual, dias, base_dias)
    return tasa_anual * dias / base_dias


def interes_simple(
    capital: Decimal, tasa_anual: Decimal, dias: int, base_dias: int = BASE_360
) -> Decimal:
    """Interés de `dias` a centavos. La tasa va en tanto por uno: 10 % es 0,10."""
    _validar(capital, tasa_anual, dias, base_dias)
    return redondear(capital * tasa_anual * dias / base_dias)


def interes_diario(
    capital: Decimal, tasa_anual: Decimal, base_dias: int = BASE_360
) -> Decimal:
    """Interés de un día a seis decimales, para acumular sin perder centavos."""
    _validar(capital, tasa_anual, 1, base_dias)
    return (capital * tasa_anual / base_dias).quantize(
        _MILLONESIMO, rounding=ROUND_HALF_UP
    )
