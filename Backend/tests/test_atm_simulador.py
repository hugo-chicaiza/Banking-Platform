"""Simulador de ATM: el PIN Block solo se arma en development, con el HSM simulado."""
# pyright: reportArgumentType=false, reportCallIssue=false

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, Response

from app.modules.atm import simulador_router as sim
from tests.tarjetas_hsm import HSM, PAN


def _entrada(pin="4827", pan=PAN):
    return sim.PinBlockSimuladoRequest.model_validate(
        {"numeroTarjeta": pan, "pin": pin}
    )


class _Ajustes:
    def __init__(self, entorno):
        self.app_env = entorno


def _entorno(monkeypatch, entorno):
    monkeypatch.setattr(sim, "get_settings", lambda: _Ajustes(entorno))


def test_fuera_de_development_es_404(monkeypatch):
    _entorno(monkeypatch, "staging")
    with pytest.raises(HTTPException) as e:
        sim.pin_block_simulado(_entrada(), Response(), None)
    assert e.value.status_code == 404


def test_pin_block_valido_con_el_hsm_simulado(monkeypatch):
    _entorno(monkeypatch, "development")
    monkeypatch.setattr(sim, "obtener_hsm", lambda: HSM)
    respuesta = Response()
    r = sim.pin_block_simulado(_entrada(), respuesta, None)
    assert len(r.encrypted_pin_block) == 32
    assert respuesta.headers["cache-control"] == "no-store"
    assert "4827" not in repr(_entrada())


@pytest.mark.parametrize("pin", ["12", "abcd", "12345"])
def test_pin_invalido_es_400(monkeypatch, pin):
    _entorno(monkeypatch, "development")
    with pytest.raises(HTTPException) as e:
        sim.pin_block_simulado(_entrada(pin=pin), Response(), None)
    assert e.value.status_code == 400


def test_pan_prueba_fuera_de_development_es_404(monkeypatch):
    _entorno(monkeypatch, "staging")
    with pytest.raises(HTTPException) as e:
        sim.pan_prueba(1, Response(), None, MagicMock())
    assert e.value.status_code == 404


def test_pan_prueba_con_el_hsm_simulado(monkeypatch):
    _entorno(monkeypatch, "development")
    monkeypatch.setattr(sim, "obtener_hsm", lambda: HSM)
    conn = MagicMock()
    monkeypatch.setattr(
        sim,
        "pan_de_prueba",
        lambda c, id_t, hsm: PAN if c is conn and id_t == 7 and hsm is HSM else "",
    )
    respuesta = Response()
    r = sim.pan_prueba(7, respuesta, None, conn)
    assert r.numero_tarjeta == PAN
    assert respuesta.headers["cache-control"] == "no-store"
