"""D10 · Banderas de ventanilla sensibles y bandera de transferencias (sin BD)."""

from collections.abc import Iterator
from datetime import datetime
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.core.api.errors import problema
from app.modules.atm.retiros_nucleo import AdaptadorATM
from app.modules.caja import service, transferencias
from app.modules.caja.router import router
from app.modules.caja.schemas import TransferenciaVentanilla
from app.modules.transacciones import nucleo
from app.modules.transacciones import repository as trx_repo
from tests.caja_contexto import BASE, TRANSACCION, Contexto, code, crear_contexto
from tests.caja_ventanilla import CUERPO_DEPOSITO, preparar_ventanilla
from tests.sesion import usuario_con_roles

APAGADA = problema(404, "FUNCION_NO_DISPONIBLE", "La funcion no esta disponible.")


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(monkeypatch, router)


def _apagar(monkeypatch: pytest.MonkeyPatch) -> Mock:
    verificar = Mock(side_effect=APAGADA)
    monkeypatch.setattr(service, "verificar_funcion", verificar)
    return verificar


def test_funcion_apagada_devuelve_la_operacion_ya_registrada(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apagar la bandera no impide reconciliar: la repetición devuelve el original."""
    preparar_ventanilla(ctx)
    verificar = _apagar(monkeypatch)
    ctx.fake("buscar_por_clave", TRANSACCION, trx_repo)

    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)

    assert r.status_code == 200, r.text
    assert r.headers["idempotent-replay"] == "true"
    assert r.json()["idTransaccion"] == TRANSACCION["IdTransaccion"]
    verificar.assert_called_once()
    assert not ctx.llamadas["insertar_transaccion"]
    assert not ctx.llamadas.get("aplicar_movimiento_cuenta")


def test_funcion_apagada_rechaza_una_operacion_nueva(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    preparar_ventanilla(ctx)
    _apagar(monkeypatch)

    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)

    assert r.status_code == 404, r.text
    assert code(r) == "FUNCION_NO_DISPONIBLE"
    assert ctx.llamadas["buscar_por_clave"]
    assert not ctx.llamadas["insertar_transaccion"]
    assert not ctx.llamadas.get("aplicar_movimiento_cuenta")


def test_funcion_apagada_con_catalogo_incompleto_sigue_en_404(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La búsqueda de la repetición nunca cambia el 404 por un 503 o un 500."""
    preparar_ventanilla(ctx)
    _apagar(monkeypatch)
    ctx.fake("codigo_canal", "SIS", trx_repo)

    r = ctx.cliente.post(f"{BASE}/jornadas/55/depositos", json=CUERPO_DEPOSITO)

    assert r.status_code == 404, r.text
    assert code(r) == "FUNCION_NO_DISPONIBLE"
    assert not ctx.llamadas["buscar_por_clave"]
    assert not ctx.llamadas["insertar_transaccion"]


def _transferencia(usuario=None) -> transferencias.AdaptadorTransferencia:
    datos = TransferenciaVentanilla.model_validate(
        {
            "numeroCuentaDestino": "AH000004",
            "idCuenta": 3,
            "idClientePresentante": 19,
            "monto": "80.00",
            "registroUnico": "D10QA0000001",
        }
    )
    return transferencias.AdaptadorTransferencia(
        MagicMock(), usuario or usuario_con_roles("CAJERO"), 1, 55, datos, b"", ""
    )


def test_transferencia_consulta_su_bandera_en_la_agencia_de_origen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verificar = Mock()
    monkeypatch.setattr(transferencias, "verificar_funcion", verificar)
    conn = MagicMock()
    instante = datetime(2026, 12, 14, 9, 30)

    adaptador = _transferencia()
    adaptador.preparar(conn, instante)

    verificar.assert_called_once_with(
        conn, "FUNCION_CAJA_TRANSFERENCIA", instante.date(), "001"
    )
    assert adaptador.fecha_hora == instante


def test_transferencia_apagada_responde_404_antes_de_tocar_cuentas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(transferencias, "verificar_funcion", Mock(side_effect=APAGADA))
    destino = Mock(side_effect=AssertionError("no debe consultarse el destino"))
    monkeypatch.setattr(transferencias, "_id_destino", destino)

    with pytest.raises(HTTPException, match="FUNCION_NO_DISPONIBLE") as error:
        _transferencia().preparar(MagicMock(), datetime(2026, 12, 14, 9, 30))

    assert error.value.status_code == 404
    destino.assert_not_called()


def test_transferencia_no_usa_la_bandera_del_retiro(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La transferencia hereda el adaptador del retiro, pero solo exige su bandera."""
    retiro = Mock(side_effect=AssertionError("no aplica FUNCION_CAJA_RETIRO"))
    monkeypatch.setattr(service, "verificar_funcion", retiro)
    monkeypatch.setattr(transferencias, "verificar_funcion", Mock())

    _transferencia().preparar(MagicMock(), datetime(2026, 12, 14, 9, 30))

    retiro.assert_not_called()


def test_solo_ventanilla_repite_con_la_funcion_apagada() -> None:
    assert nucleo.AdaptadorCanal.repite_con_funcion_apagada is False
    assert AdaptadorATM.repite_con_funcion_apagada is False
    assert service.AdaptadorVentanilla.repite_con_funcion_apagada is True
    assert transferencias.AdaptadorTransferencia.repite_con_funcion_apagada is True


@pytest.mark.parametrize(
    ("error", "esperado"),
    [
        (APAGADA, True),
        (problema(404, "CUENTA_NO_ENCONTRADA", "x"), False),
        (problema(503, "FUNCION_NO_DISPONIBLE", "x"), False),
        (HTTPException(404, "FUNCION_NO_DISPONIBLE"), False),
    ],
)
def test_solo_el_404_de_funcion_activa_la_repeticion(
    error: HTTPException, esperado: bool
) -> None:
    assert nucleo._funcion_apagada(error) is esperado
