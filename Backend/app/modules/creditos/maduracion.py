"""Conciliaci?n de bandas por cr?dito y resumen por agencia y subproducto."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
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
    variacion_por_credito: dict[int, dict[int, Decimal]] = field(default_factory=dict)


def preparar(
    conn: Connection,
    fecha: date,
    cartera: Iterable[tuple[BaseDevengo, bool]],
) -> dict[tuple[str, int], RepartoBandas]:
    por_subproducto: dict[tuple[str, int], dict[int, Decimal]] = defaultdict(
        lambda: defaultdict(Decimal)
    )
    por_credito: dict[tuple[str, int], dict[int, dict[int, Decimal]]] = defaultdict(
        dict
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
        grupo = (base.agencia, base.subproducto)
        acumulado = por_subproducto[grupo]
        variacion = por_credito[grupo][base.credito] = {}
        for cuenta in origen.keys() | destino.keys():
            monto = destino.get(cuenta, Decimal(0)) - origen.get(cuenta, Decimal(0))
            if monto:
                variacion[cuenta] = monto
                acumulado[cuenta] += monto
    return {
        grupo: RepartoBandas(
            {cuenta: monto for cuenta, monto in movimientos.items() if monto > 0},
            {cuenta: -monto for cuenta, monto in movimientos.items() if monto < 0},
            por_credito[grupo],
        )
        for grupo, movimientos in por_subproducto.items()
    }
