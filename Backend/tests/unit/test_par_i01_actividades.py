"""PAR-006: la matriz de actividades por tipo de oficina y su aplicación en el núcleo."""

from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos.desembolso_sis import AdaptadorDesembolso
from app.modules.organizacion import actividades
from app.modules.transacciones import nucleo, sistema


def _fila(transaccion: str, permitida: bool, producto: int | None = None) -> dict:
    return {
        "Codigo": "AGENCIA-NORTE",
        "TipoAgencia": "Ventanilla",
        "CodigoTransaccion": transaccion,
        "IdProducto": producto,
        "Permitida": permitida,
    }


def _verificar(
    monkeypatch: pytest.MonkeyPatch,
    filas: list[dict[str, Any]],
    producto: int | None = 7,
) -> None:
    monkeypatch.setattr(actividades, "_reglas", lambda *_: filas)
    monkeypatch.setattr(actividades, "_producto", lambda *_: producto)
    actividades.verificar(MagicMock(), "005", "Desembolso_Credito", lambda: 1)


@pytest.mark.parametrize(
    "filas",
    [
        [],  # tipo sin configurar: la instalación no se bloquea
        [_fila("Desembolso_Credito", True)],
        [_fila("Desembolso_Credito", False), _fila("Desembolso_Credito", True, 7)],
    ],
)
def test_admite(monkeypatch: pytest.MonkeyPatch, filas: list[dict]) -> None:
    _verificar(monkeypatch, filas)


@pytest.mark.parametrize(
    "filas",
    [
        [_fila("Deposito", True)],  # configurado y sin permiso para desembolsar
        [_fila("Desembolso_Credito", False)],
        [_fila("Desembolso_Credito", True), _fila("Desembolso_Credito", False, 7)],
        [_fila("Desembolso_Credito", True, 8)],  # permiso de otro producto
    ],
)
def test_rechaza_con_motivo(
    monkeypatch: pytest.MonkeyPatch, filas: list[dict]
) -> None:
    with pytest.raises(HTTPException) as error:
        _verificar(monkeypatch, filas)
    assert error.value.status_code == 409
    detalle: Any = error.value.detail
    assert detalle["code"] == "ACTIVIDAD_NO_PERMITIDA_EN_OFICINA"
    assert "AGENCIA-NORTE (Ventanilla)" in str(detalle)


def test_alcance_por_adaptador() -> None:
    """Los procesos automáticos quedan fuera; el desembolso no guarda el rechazo."""
    assert nucleo.AdaptadorCanal.aplica_matriz
    assert not sistema.AdaptadorSistema.aplica_matriz
    assert AdaptadorDesembolso.aplica_matriz
    assert not AdaptadorDesembolso.persiste_rechazo_matriz
