"""Conciliaci?n de bandas por cr?dito y resumen por agencia y subproducto."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.creditos.cartera_devengo import _cartera_destino, _cartera_origen
from app.modules.creditos.devengo import BaseDevengo


@dataclass(frozen=True)
class RepartoBandas:
    debitos: dict[int, Decimal]
    creditos: dict[int, Decimal]


def preparar(
    conn: Connection,
    fecha: date,
    cartera: Iterable[tuple[BaseDevengo, bool]],
) -> dict[tuple[str, int], RepartoBandas]:
    por_subproducto: dict[tuple[str, int], dict[int, Decimal]] = defaultdict(
        lambda: defaultdict(Decimal)
    )
    vistos: set[int] = set()
    for base, suspendida in cartera:
        if base.credito in vistos:
            raise problema(
                409, "COHORTE_CARTERA_DUPLICADA", "El cr?dito se repite en el cierre."
            )
        vistos.add(base.credito)
        origen = _cartera_origen(conn, base.credito, fecha)
        destino = _cartera_destino(conn, base, fecha, suspendida)
        if (
            sum(origen.values(), Decimal(0)) != base.saldo
            or sum(destino.values(), Decimal(0)) != base.saldo
        ):
            raise problema(
                409,
                "BANDAS_CAPITAL_NO_CONCILIADO",
                "El mayor o el plan vigente difieren del capital al corte.",
            )
        acumulado = por_subproducto[(base.agencia, base.subproducto)]
        for cuenta, monto in origen.items():
            acumulado[cuenta] -= monto
        for cuenta, monto in destino.items():
            acumulado[cuenta] += monto
    return {
        grupo: RepartoBandas(
            {cuenta: monto for cuenta, monto in movimientos.items() if monto > 0},
            {cuenta: -monto for cuenta, monto in movimientos.items() if monto < 0},
        )
        for grupo, movimientos in por_subproducto.items()
    }
