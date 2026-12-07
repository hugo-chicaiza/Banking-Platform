from datetime import date
from unittest.mock import Mock

import pytest

from app.modules.creditos import vencimientos_cuotas
from app.modules.creditos.vencimientos_cuotas import dias_mora


@pytest.mark.parametrize(
    ("fecha", "vencimiento", "gracia", "esperado"),
    [
        (date(2026, 12, 4), date(2026, 12, 4), 0, 0),
        (date(2026, 12, 5), date(2026, 12, 4), 0, 1),
        (date(2026, 12, 7), date(2026, 12, 4), 3, 0),
        (date(2026, 12, 8), date(2026, 12, 4), 3, 1),
        (date(2026, 12, 3), date(2026, 12, 4), 0, 0),
        (date(2026, 12, 8), None, 0, 0),
    ],
)
def test_dias_mora_respeta_vencimiento_y_gracia(
    fecha: date, vencimiento: date | None, gracia: int, esperado: int
) -> None:
    assert dias_mora(fecha, vencimiento, gracia) == esperado


def test_dias_mora_satura_en_el_limite_del_esquema() -> None:
    assert dias_mora(date(2200, 1, 1), date(1900, 1, 1), 0) == 32767


def test_rechaza_gracia_negativa() -> None:
    with pytest.raises(ValueError, match="no pueden ser negativos"):
        dias_mora(date(2026, 12, 5), date(2026, 12, 4), -1)


def test_no_usa_condiciones_pendientes_de_confirmacion(monkeypatch) -> None:
    conn = Mock()
    llamada = Mock(return_value=None)
    monkeypatch.setattr(vencimientos_cuotas.configuracion, "vigente", llamada)

    gracia = vencimientos_cuotas._gracia_confirmada(
        conn, 120, date(2026, 12, 4)
    )

    assert gracia is None
    llamada.assert_called_once_with(
        conn,
        "condiciones",
        120,
        date(2026, 12, 4),
        solo_confirmadas=True,
    )
