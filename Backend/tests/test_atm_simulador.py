"""Simulador de ATM: el PIN Block solo se arma en development, con el HSM simulado."""
# pyright: reportArgumentType=false, reportCallIssue=false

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
