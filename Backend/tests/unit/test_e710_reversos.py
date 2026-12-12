"""E7-08 sobre E7-10: el aporte se reversa como depósito; la redención no se reversa."""

from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.registro import Objetivo
from app.modules.transacciones import repository as repo
from app.modules.transacciones import reversos


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return cast(dict[str, str], error.value.detail)["code"]


def _original(tipo: str, **cambios: Any) -> dict[str, Any]:
    return {
        "IdTransaccion": 10,
        "TipoTransaccion": tipo,
        "TipoOperacion": "Normal",
        "Estado": "Completada",
        "AgenciaOperacion": "001",
        "IdJornadaCaja": 5,
        "IdTarjeta": None,
        "IdTerminal": None,
        "IdCuentaDestino": None,
        "IdCuenta": 501,
        "Monto": Decimal(50),
        **cambios,
    }


def _preparar(monkeypatch: pytest.MonkeyPatch, original: dict[str, Any]) -> MagicMock:
    monkeypatch.setattr(repo, "obtener_transaccion", Mock(return_value=original))
    monkeypatch.setattr(repo, "existe_reverso", Mock(return_value=False))
    conn = MagicMock()
    conn.scalar.return_value = None
    return conn


def test_aporte_es_reversable_y_cuenta_como_ingreso() -> None:
    assert reversos.APORTE in reversos.REVERSABLES
    assert reversos.APORTE in reversos.INGRESOS
    assert "Redencion_Certificado" not in reversos.REVERSABLES


def test_operacion_original_admite_el_aporte(monkeypatch: pytest.MonkeyPatch) -> None:
    original = _original("Aporte_Certificado")
    conn = _preparar(monkeypatch, original)
    assert reversos._operacion_original(conn, 10, "001") is original


def test_redencion_pagada_no_es_reversable(monkeypatch: pytest.MonkeyPatch) -> None:
    conn = _preparar(monkeypatch, _original("Redencion_Certificado"))
    with pytest.raises(HTTPException) as error:
        reversos._operacion_original(conn, 10, "001")
    assert _codigo(error) == "REVERSO_NO_SOPORTADO"
    conn.scalar.assert_not_called()


def test_catalogo_puede_prohibir_el_reverso_del_aporte(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _preparar(monkeypatch, _original("Aporte_Certificado"))
    conn.scalar.return_value = 1
    with pytest.raises(HTTPException) as error:
        reversos._operacion_original(conn, 10, "001")
    assert _codigo(error) == "REVERSO_NO_SOPORTADO"


def test_cuenta_activada_evalua_el_aporte_y_no_la_redencion() -> None:
    conn = MagicMock()
    conn.scalar.return_value = 1
    assert reversos._cuenta_activada(conn, _original("Aporte_Certificado")) == 501
    conn.reset_mock()
    assert reversos._cuenta_activada(conn, _original("Redencion_Certificado")) is None
    conn.scalar.assert_not_called()


@pytest.mark.parametrize(("liquidada", "bloquea"), [(True, True), (False, False)])
def test_aporte_con_liquidacion_aprobada_no_se_reversa(
    monkeypatch: pytest.MonkeyPatch, liquidada: bool, bloquea: bool
) -> None:
    original = _original("Aporte_Certificado")
    _preparar(monkeypatch, original)
    monkeypatch.setattr(reversos, "_jornada_solicitante", Mock(return_value=5))
    monkeypatch.setattr(reversos, "_operacion_original", Mock(return_value=original))
    monkeypatch.setattr(reversos, "_redencion_aprobada", Mock(return_value=liquidada))
    efectivo = Mock(return_value=None)
    monkeypatch.setattr(repo, "movimiento_caja_de_transaccion", efectivo)
    datos = reversos.PropuestaReverso(
        motivo="x", desglose=None, id_solicitante=7, organizacion="o", ip="::1"
    )
    with pytest.raises(HTTPException) as error:
        reversos._validar_reverso(
            MagicMock(), Objetivo("Transaccion", "10", "001"), datos
        )
    if bloquea:
        assert _codigo(error) == "REVERSO_NO_SOPORTADO"
        efectivo.assert_not_called()
    else:
        # Sigue la validación común del efectivo, igual que en un depósito.
        assert _codigo(error) == "TRANSACCION_INCONSISTENTE"
        efectivo.assert_called_once()
