from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos import refinanciacion_cartera as cartera
from app.modules.creditos.devengo import BaseDevengo
from app.modules.creditos.schemas import Simulacion

FECHA = date(2026, 12, 9)
BASE = BaseDevengo(7, "001", 3, "ORIGINAL", Decimal(100), Decimal("0.12"))


@pytest.mark.parametrize("capital_nuevo", [100, 105])
def test_reclasificacion_netea_auxiliares_y_bloquea_interes_sin_contrapartida(
    monkeypatch, capital_nuevo
):
    conn = Mock()
    monkeypatch.setattr(
        cartera, "_cartera_origen", lambda *_: {10: Decimal(40), 11: Decimal(60)}
    )
    monkeypatch.setattr(cartera, "_bandas_vigentes", lambda *_: {})
    monkeypatch.setattr(cartera, "_auxiliar_cuota", Mock(return_value=11))
    asentar = Mock(return_value=81)
    monkeypatch.setattr(cartera, "_asentar", asentar)
    plan = cast(
        Simulacion,
        SimpleNamespace(
            plan=[
                SimpleNamespace(capital=Decimal(capital_nuevo), vencimiento=FECHA),
            ]
        ),
    )
    parametros = {
        "revision": 9,
        "base": BASE,
        "condicion": "REFINANCIADA",
        "fecha": FECHA,
        "id_fecha": 2,
        "actor": 5,
        "instante": datetime(2026, 12, 9),
        "plan": plan,
        "suspendida": False,
    }
    if capital_nuevo != 100:
        with pytest.raises(
            HTTPException, match="REVISION_CAPITALIZACION_NO_CONCILIADA"
        ):
            cartera.reclasificar_capital(conn, **parametros)
        asentar.assert_not_called()
        return
    assert cartera.reclasificar_capital(conn, **parametros) == 81
    assert asentar.call_args.args[2] == {
        ("DEBITO", 11): Decimal(40),
        ("CREDITO", 10): Decimal(40),
    }
