"""Interés ordinario acumulado dentro de un período del plan contractual."""

from datetime import date
from decimal import Decimal

from app.modules.creditos.amortizacion import redondear


def interes_del_periodo(
    inicio: date, vencimiento: date, corte: date, interes_contractual: Decimal
) -> Decimal:
    """Prorratea el interés pactado por los días reales del período del plan."""
    dias = (vencimiento - inicio).days
    if dias <= 0 or not interes_contractual.is_finite() or interes_contractual < 0:
        raise ValueError("Período contractual inválido.")
    transcurridos = min(dias, max(0, (corte - inicio).days))
    return redondear(interes_contractual * Decimal(transcurridos) / Decimal(dias))
