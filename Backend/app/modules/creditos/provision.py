"""C?lculo mensual de la provisi?n de cartera con un cat?logo confirmado."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.creditos import configuracion
from app.modules.creditos.configuracion_schemas import Categoria

CENTAVO = Decimal("0.01")


@dataclass(frozen=True)
class ProvisionMes:
    categoria: str
    porcentaje: Decimal
    requerida: Decimal
    aumento: Decimal
    liberar_ejercicio: Decimal
    recuperar_anteriores: Decimal


def calcular(
    *,
    capital: Decimal,
    dias_mora: int,
    categorias: list[Categoria],
    provision_ejercicio: Decimal,
    provision_anteriores: Decimal,
) -> ProvisionMes:
    for saldo in (capital, provision_ejercicio, provision_anteriores):
        if not saldo.is_finite() or saldo < 0 or saldo != saldo.quantize(CENTAVO):
            raise problema(
                409,
                "PROVISION_NO_CONCILIADA",
                "El monto debe ser no negativo y estar conciliado a centavos.",
            )
    if dias_mora < 0:
        raise problema(
            409, "PROVISION_NO_CONCILIADA", "Los d?as de mora no son v?lidos."
        )
    aplicables = [
        fila
        for fila in categorias
        if fila.dias_desde <= dias_mora
        and (fila.dias_hasta is None or dias_mora <= fila.dias_hasta)
    ]
    if len(aplicables) != 1:
        raise problema(
            409,
            "CATEGORIA_RIESGO_NO_DETERMINADA",
            "Debe existir una sola categor?a vigente para los d?as de mora.",
        )
    categoria = aplicables[0]
    requerida = (capital * categoria.porcentaje_provision / 100).quantize(
        CENTAVO, rounding=ROUND_HALF_UP
    )
    diferencia = requerida - provision_ejercicio - provision_anteriores
    liberar = max(-diferencia, Decimal(0))
    actual = min(liberar, provision_ejercicio)
    return ProvisionMes(
        categoria.categoria,
        categoria.porcentaje_provision,
        requerida,
        max(diferencia, Decimal(0)),
        actual,
        liberar - actual,
    )


def calcular_vigente(
    conn: Connection,
    *,
    tipo_credito: int,
    corte: date,
    capital: Decimal,
    dias_mora: int,
    provision_ejercicio: Decimal,
    provision_anteriores: Decimal,
) -> ProvisionMes:
    filas = (
        configuracion.vigente(
            conn, "categorias", tipo_credito, corte, solo_confirmadas=True
        )
        or []
    )
    return calcular(
        capital=capital,
        dias_mora=dias_mora,
        categorias=[Categoria.model_validate(fila) for fila in filas],
        provision_ejercicio=provision_ejercicio,
        provision_anteriores=provision_anteriores,
    )
