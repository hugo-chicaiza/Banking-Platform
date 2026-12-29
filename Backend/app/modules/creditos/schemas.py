from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from app.core.api.schemas import CamelModel, Money, ValidarDecimal
from app.modules.parametros.calendario import ConteoMeses, Desplazamiento

# CRE-01 · Condiciones vigentes de un tipo de crédito


class RubroCredito(CamelModel):
    """Un seguro o un impuesto que aplica al tipo de crédito."""

    id: int
    codigo: str
    nombre: str
    tipo_calculo: str  # "Fijo" o "Porcentaje"
    valor: Money
    obligatorio: bool


class CondicionesCredito(CamelModel):
    """Tasa vigente, plazo máximo, seguros e impuestos de un tipo de crédito."""

    id_tipo_credito: int
    tasa_nominal_anual: Money
    plazo_maximo_meses: int
    recargo_mora_sobre_tasa: Money
    monto_minimo: Money | None
    monto_maximo: Money | None
    seguros: list[RubroCredito]
    impuestos: list[RubroCredito]


# CRE-02 · Simulación de la tabla de amortización


class SistemaAmortizacion(StrEnum):
    FRANCES = "FRANCES"  # cuota fija
    ALEMAN = "ALEMAN"  # capital fijo


class SimulacionRequest(CamelModel):
    """Body de POST /api/v1/creditos/simulaciones (CRE-02)."""

    model_config = ConfigDict(extra="forbid", validate_by_name=False)

    id_tipo_credito: int = Field(gt=0, le=2147483647)
    # Obligatorio uno de los dos: rige la tasa vinculada (la del subproducto antes que
    # la del producto); una tasa sin vincular no aplica
    id_producto: int | None = Field(default=None, gt=0, le=2147483647)
    id_sub_producto: int | None = Field(default=None, gt=0, le=2147483647)
    monto: Annotated[
        Decimal, Field(gt=0, max_digits=18, decimal_places=2), ValidarDecimal
    ]
    plazo_meses: int = Field(strict=True, gt=0, le=600)
    sistema_amortizacion: SistemaAmortizacion
    fecha_primer_vencimiento: date | None = None


class CuotaSimulada(CamelModel):
    numero: int
    vencimiento: date
    saldo_inicial: Money
    capital: Money
    interes: Money
    total_seguros: Money
    total_impuestos: Money
    valor: Money  # capital + interés + seguros + impuestos
    saldo_final: Money
    # Fecha contractual, sólo si el vencimiento se movió por caer en un día no hábil
    vencimiento_original: date | None = Field(
        default=None, exclude_if=lambda valor: valor is None
    )


class CondicionesSeguro(CamelModel):
    huella: str
    rubros: list[RubroCredito]


class ReglaCalendarioPlan(CamelModel):
    """Regla con la que se calculó el plan. Se guarda con él: un cambio posterior del
    producto no altera un crédito ya otorgado."""

    desplazamiento: Desplazamiento
    base_dias: Literal[360, 365]
    conteo_meses: ConteoMeses
    inicio: date  # desde aquí se cuentan los días de la primera cuota


class Simulacion(CamelModel):
    tasa_nominal_anual: Money
    cuota_referencial: Money  # valor de la primera cuota
    total_intereses: Money
    total_seguros: Money
    total_impuestos: Money
    costo_total: Money  # suma de todas las cuotas (total a pagar)
    plan: list[CuotaSimulada]
    interes_previo_revision: Money | None = Field(
        default=None, exclude_if=lambda valor: valor is None
    )
    condiciones_seguro: CondicionesSeguro | None = Field(
        default=None, exclude_if=lambda valor: valor is None
    )
    # Ausente cuando rige la regla de siempre: base 360, meses completos y sin mover fechas
    regla_calendario: ReglaCalendarioPlan | None = Field(
        default=None, exclude_if=lambda valor: valor is None
    )
