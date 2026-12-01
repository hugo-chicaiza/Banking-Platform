from datetime import date
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.transacciones.numeracion import (
    reservar_comprobante_ventanilla,
    reservar_secuencial_diario,
)


def test_reserva_numero_con_agencia_y_canal():
    conn = MagicMock()
    conn.execute.return_value.scalar_one_or_none.return_value = 126

    assert reservar_comprobante_ventanilla(conn, "001", 4) == "VEN-001-0000126"
    assert conn.execute.call_args.args[1] == {
        "agencia": "001",
        "canal": 4,
        "patron": "VEN-001-%",
    }
    conn.commit.assert_not_called()


@pytest.mark.parametrize(
    ("agencia", "codigo"),
    [("0_1", "NUMERACION_NO_DISPONIBLE"), ("001", "NUMERACION_AGOTADA")],
)
def test_reserva_rechaza_agencia_invalida_o_contador_agotado(agencia, codigo):
    conn = MagicMock()
    conn.execute.return_value.scalar_one_or_none.return_value = None

    with pytest.raises(HTTPException) as error:
        reservar_comprobante_ventanilla(conn, agencia, 4)

    assert cast(dict[str, object], error.value.detail)["code"] == codigo


def test_secuencia_diaria_propaga_agotamiento_y_no_hace_commit():
    conn = MagicMock()
    conn.execute.return_value.scalar_one_or_none.side_effect = [23, None]
    fecha = date(2026, 12, 1)
    assert reservar_secuencial_diario(conn, fecha, 19) == 23
    assert conn.execute.call_args.args[1] == {"fecha": fecha, "siguiente": 19}
    with pytest.raises(HTTPException) as error:
        reservar_secuencial_diario(conn, fecha, 24)
    assert cast(dict[str, object], error.value.detail)["code"] == "NUMERACION_AGOTADA"
    conn.commit.assert_not_called()
