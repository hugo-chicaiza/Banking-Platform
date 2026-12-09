"""Reclasificación por auxiliares de una revisión, con verificación del mayor."""

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.contabilidad.asientos import OperacionContable
from app.modules.creditos.cartera_devengo import (
    _asentar,
    _auxiliar_cuota,
    _bandas_vigentes,
    _cartera_origen,
)
from app.modules.creditos.devengo import BaseDevengo
from app.modules.creditos.schemas import Simulacion


def reclasificar_capital(
    conn: Connection,
    *,
    revision: int,
    base: BaseDevengo,
    condicion: str,
    fecha: date,
    id_fecha: int,
    actor: int,
    instante: datetime,
    plan: Simulacion,
    suspendida: bool,
) -> int:
    """Aplica un traslado de principal sin recaudo ni reconocimiento de interés.

    El consumidor debe mantener el bloqueo contable y del crédito, y persistir
    la atribución del asiento junto con la revisión dentro de esta transacción.
    """
    origen = _cartera_origen(conn, base.credito, fecha)
    if sum(origen.values(), Decimal(0)) != base.saldo:
        raise problema(
            409,
            "REVISION_CARTERA_NO_CONCILIADA",
            "El principal no coincide con los auxiliares.",
        )
    if sum((cuota.capital for cuota in plan.plan), Decimal(0)) != base.saldo:
        raise problema(
            409,
            "REVISION_CAPITALIZACION_NO_CONCILIADA",
            "La capitalización requiere una contrapartida de interés identificada.",
        )
    bandas = _bandas_vigentes(conn, fecha)
    destino: dict[int, Decimal] = defaultdict(Decimal)
    for cuota in plan.plan:
        if cuota.capital:
            auxiliar = _auxiliar_cuota(
                conn,
                subproducto=base.subproducto,
                condicion=condicion,
                fecha=fecha,
                vencimiento=cuota.vencimiento,
                suspendida=suspendida,
                bandas=bandas,
            )
            destino[auxiliar] += cuota.capital
    cuentas = origen.keys() | destino.keys()
    debitos = {
        cuenta: destino.get(cuenta, Decimal(0)) - origen.get(cuenta, Decimal(0))
        for cuenta in cuentas
    }
    creditos = {cuenta: -monto for cuenta, monto in debitos.items() if monto < 0}
    debitos = {cuenta: monto for cuenta, monto in debitos.items() if monto > 0}
    importe = sum(debitos.values(), Decimal(0))
    if importe <= 0 or sum(creditos.values(), Decimal(0)) != importe:
        raise problema(
            409,
            "REVISION_ASIENTO_INVALIDO",
            "La revisión no tiene un traslado de principal conciliado.",
        )
    return _asentar(
        conn,
        OperacionContable(
            "CREDITO_RECLASIFICACION",
            f"CRE-REVISION:{revision}",
            base.agencia,
            id_fecha,
            actor,
            instante,
            {"CAPITAL_ORIGEN": importe, "CAPITAL_DESTINO": importe},
            distribuciones={
                ("PRODUCTO", "CARTERA", "CAPITAL_DESTINO"): debitos,
                ("PRODUCTO", "CARTERA", "CAPITAL_ORIGEN"): creditos,
            },
        ),
        {
            **{("DEBITO", cuenta): monto for cuenta, monto in debitos.items()},
            **{("CREDITO", cuenta): monto for cuenta, monto in creditos.items()},
        },
    )
