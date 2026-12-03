from decimal import Decimal
from typing import Any, cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

from app.modules.cuentas import repository, service


class _Result:
    def __init__(self, filas: list[dict[str, Any]]) -> None:
        self._filas = filas

    def mappings(self) -> "_Result":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._filas[0] if self._filas else None


class _FakeConn:
    def __init__(self, *respuestas: list[dict[str, Any]]) -> None:
        self._respuestas = list(respuestas)
        self.consultas: list[tuple[str, dict[str, Any]]] = []

    def execute(self, sql: Any, params: dict[str, Any]) -> _Result:
        self.consultas.append((str(sql), params))
        return _Result(self._respuestas.pop(0))


@pytest.mark.parametrize(
    "subproducto",
    [
        None,
        {"estado_producto": "I", "estado_subproducto": "A"},
        {"estado_producto": "A", "estado_subproducto": "I"},
    ],
)
def test_e306_activar_pendiente_con_producto_o_subproducto_inactivo_falla(
    monkeypatch: pytest.MonkeyPatch,
    subproducto: dict[str, str] | None,
) -> None:
    conn = _FakeConn(
        [
            {
                "Estado": "PendienteDeposito",
                "IdCliente": 10,
                "IdSubProducto": 5,
                "MontoAperturaAplicado": Decimal("10.00"),
            }
        ]
    )
    monkeypatch.setattr(repository, "obtener_subproducto", lambda *_: subproducto)

    with pytest.raises(HTTPException) as exc:
        service.activar_si_corresponde(cast(Connection, conn), 501, Decimal("20.00"), 1)

    assert exc.value.status_code == 409
    assert "APERTURA_DESACTUALIZADA" in str(exc.value.detail)
    assert len(conn.consultas) == 1


@pytest.mark.parametrize(
    "estado",
    ["Activa", "Inactiva", "Bloqueada", "Cerrada", "Anulada"],
)
def test_e306_activar_cuenta_no_pendiente_retorna_false_sin_consultar_producto(
    monkeypatch: pytest.MonkeyPatch,
    estado: str,
) -> None:
    conn = _FakeConn(
        [
            {
                "Estado": estado,
                "IdCliente": 10,
                "IdSubProducto": 5,
                "MontoAperturaAplicado": Decimal("10.00"),
            }
        ]
    )
    obtener = Mock(side_effect=AssertionError("no debe consultar el subproducto"))
    monkeypatch.setattr(repository, "obtener_subproducto", obtener)

    resultado = service.activar_si_corresponde(
        cast(Connection, conn), 501, Decimal("20.00"), 1
    )

    assert resultado is False
    obtener.assert_not_called()
    assert len(conn.consultas) == 1
