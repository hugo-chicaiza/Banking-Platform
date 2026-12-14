from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.clientes import adjuntos_alta as alta


def test_confirmar_repeticion_no_invoca_alta():
    conn = MagicMock()
    conn.exec_driver_sql.return_value.scalar.return_value = 1
    conn.execute.return_value.first.return_value = SimpleNamespace(
        IdCliente=17, HuellaConfirmacion=sha256(b"solicitud").digest(), Vigente=False
    )
    crear = MagicMock()
    assert alta.confirmar(conn, uuid4(), 4, "001", b"solicitud", {}, crear) == (
        17,
        True,
    )
    crear.assert_not_called()
    conn.commit.assert_not_called()


def test_confirmar_rechaza_repeticion_con_cambios():
    conn = MagicMock()
    conn.exec_driver_sql.return_value.scalar.return_value = 1
    conn.execute.return_value.first.return_value = SimpleNamespace(
        IdCliente=17, HuellaConfirmacion=sha256(b"original").digest(), Vigente=True
    )
    crear = MagicMock()
    with pytest.raises(HTTPException) as exc:
        alta.confirmar(conn, uuid4(), 4, "001", b"distinta", {}, crear)
    assert exc.value.status_code == 409
    crear.assert_not_called()


def test_iniciar_sin_migracion_devuelve_503():
    conn = MagicMock()
    conn.exec_driver_sql.return_value.scalar.return_value = None
    with pytest.raises(HTTPException) as exc:
        alta.iniciar(conn, 4, "001")
    assert exc.value.status_code == 503
    conn.execute.assert_not_called()
