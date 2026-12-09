from datetime import date, datetime
from decimal import Decimal
from unittest.mock import Mock

import pytest

from app.modules.creditos import devengo


@pytest.mark.parametrize(
    ("capital", "tasa", "resultado"),
    [
        ("1200", "0.16", "0.533333"),
        ("75", "0.10", "0.020833"),
        ("0", "0.16", "0.000000"),
    ],
)
def test_devengo_seis_decimales(capital: str, tasa: str, resultado: str) -> None:
    assert devengo.interes_diario(Decimal(capital), Decimal(tasa)) == Decimal(resultado)


def test_devengo_segundo_intento_no_abre_asiento(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = 1
    asiento = Mock()
    monkeypatch.setattr(devengo, "generar_asiento", asiento)
    monkeypatch.setattr(devengo.repository, "bloquear_contabilizacion", Mock())
    assert (
        devengo.contabilizar_dia(
            conn, date(2026, 12, 9), 4, 7, datetime(2026, 12, 9, 16), []
        )
        == 0
    )
    asiento.assert_not_called()
    assert conn.execute.call_count == 1
