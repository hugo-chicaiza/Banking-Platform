from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.clientes.adjuntos_alta import confirmar


def test_confirmacion_repetida_devuelve_cliente_sin_crear_otro():
    conn = Mock()
    conn.execute.return_value.first.return_value = SimpleNamespace(
        IdCliente=25,
        HuellaConfirmacion=sha256(b"solicitud estable").digest(),
        Vigente=0,
    )
    crear = Mock()

    assert confirmar(conn, uuid4(), 1, "001", b"solicitud estable", {}, crear) == (
        25,
        True,
    )
    crear.assert_not_called()


def test_confirmacion_repetida_rechaza_una_solicitud_distinta():
    conn = Mock()
    conn.execute.return_value.first.return_value = SimpleNamespace(
        IdCliente=25, HuellaConfirmacion=sha256(b"original").digest(), Vigente=1
    )
    crear = Mock()

    with pytest.raises(HTTPException) as exc:
        confirmar(conn, uuid4(), 1, "001", b"distinta", {}, crear)

    assert exc.value.status_code == 409
    crear.assert_not_called()
