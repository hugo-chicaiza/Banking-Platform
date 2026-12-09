from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos import maduracion
from app.modules.creditos.devengo import BaseDevengo


def test_maduracion_concilia_por_credito_y_netea_solo_en_el_mismo_subproducto(
    monkeypatch,
):
    uno = BaseDevengo(1, "001", 4, "ORIGINAL", Decimal(100), Decimal("0.16"))
    dos = BaseDevengo(2, "001", 4, "ORIGINAL", Decimal(80), Decimal("0.16"))
    tres = BaseDevengo(3, "002", 4, "ORIGINAL", Decimal(10), Decimal("0.16"))
    monkeypatch.setattr(
        maduracion,
        "_cartera_origen",
        lambda _c, credito, _f: {
            1: {11: Decimal(100)},
            2: {12: Decimal(80)},
            3: {11: Decimal(10)},
        }[credito],
    )
    monkeypatch.setattr(
        maduracion,
        "_cartera_destino",
        lambda _c, base, _f, _s: {
            1: {12: Decimal(100)},
            2: {11: Decimal(80)},
            3: {12: Decimal(10)},
        }[base.credito],
    )
    grupos = maduracion.preparar(
        Mock(), date(2026, 12, 31), [(uno, False), (dos, False), (tres, False)]
    )
    assert grupos == {
        ("001", 4): maduracion.RepartoBandas(
            {12: Decimal(20)},
            {11: Decimal(20)},
            {
                1: {11: Decimal(-100), 12: Decimal(100)},
                2: {12: Decimal(-80), 11: Decimal(80)},
            },
        ),
        ("002", 4): maduracion.RepartoBandas(
            {12: Decimal(10)},
            {11: Decimal(10)},
            {3: {11: Decimal(-10), 12: Decimal(10)}},
        ),
    }
    with pytest.raises(HTTPException, match="COHORTE_CARTERA_DUPLICADA"):
        maduracion.preparar(Mock(), date(2026, 12, 31), [(uno, False), (uno, False)])
