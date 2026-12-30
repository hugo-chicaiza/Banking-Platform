"""SEG-030. Correlación del desafío y de la revelación hasta la escritura SQL."""

import logging
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.core.config.logs import trace_id_actual
from app.core.database import entidad
from app.core.database.db import cooperativa
from app.core.security import audit
from app.core.security.auth import usuario_actual
from app.main import app
from app.modules.cuentas import router as api
from tests.sesion import USUARIO

RUTA = "/api/v1/cuentas/42/revelacion"
NUMERO = "0012345678"
PRUEBA = {"idDesafio": "reto", "codigo": "123456", "comprobante": "prueba_privada"}


@pytest.fixture
def entorno(monkeypatch):
    def identidad():
        entidad.fijar(entidad.Entidad(alcance.id))
        return replace(USUARIO, roles=("SUPERVISOR",), permisos=("cuentas-ver-numero",))

    alcance = SimpleNamespace(id=1)
    motor = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, usuario_actual, identidad)
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: None)
    monkeypatch.setattr(api, "get_engine", lambda _: motor)
    monkeypatch.setattr(
        api.funciones,
        "efectivos",
        lambda _: SimpleNamespace(funciones={"cuentas.verNumero", "cuentas.consultar"}),
    )
    monkeypatch.setattr(
        api.service,
        "obtener_cuenta",
        lambda *a, **kw: SimpleNamespace(numero_cuenta=NUMERO),
    )
    monkeypatch.setattr(api, "agencia_de_consulta", lambda *_: "001")
    monkeypatch.setattr(audit, "completar", lambda *_: (1, "001"))
    return (
        TestClient(app, raise_server_exceptions=False),
        alcance,
        motor.begin.return_value.__enter__.return_value,
    )


def test_revelacion_correlacion_y_aislamiento(entorno, monkeypatch, caplog):
    cliente, alcance, conn = entorno
    llamadas = []

    def verificar(_usuario, _accion, recurso, *_):
        llamadas.append((entidad.id_actual(), recurso, trace_id_actual.get()))
        return recurso == "1:42"

    monkeypatch.setattr(api.mfa, "verificar", verificar)
    for i, e in enumerate((1, 2, 1)):
        alcance.id = e
        caplog.clear()
        conn.execute.reset_mock()
        traza = f"cuenta-seg030-{i}"
        with caplog.at_level(logging.INFO, logger="app.peticiones"):
            r = cliente.post(RUTA, json=PRUEBA, headers={"X-Request-Id": traza})
        assert r.headers["X-Request-Id"] == traza
        assert llamadas[-1] == (e, f"{e}:42", traza)
        assert any(
            getattr(rec, "trace_id", None) == traza
            for rec in caplog.records
            if rec.name == "app.peticiones"
        )
        conn.execute.assert_called_once()
        escritura = conn.execute.call_args.args[1]
        assert escritura["correlacion"] == traza
        assert escritura["accion"] == "CTA_CONSULTA"
        assert escritura["resultado"] == ("Exitoso" if e == 1 else "Fallido")
        for privado in (NUMERO, PRUEBA["codigo"], PRUEBA["comprobante"]):
            assert privado not in caplog.text and privado not in str(escritura)
            if e == 2:
                assert privado not in r.text
        if e == 2:
            assert r.status_code == 403
            assert r.json()["traceId"] == traza
            assert r.json()["code"] == "MFA_INVALIDO"
        else:
            assert r.status_code == 200 and r.json()["numeroCuenta"] == NUMERO
            assert r.headers["cache-control"] == "no-store"


def test_error_desafio_y_validacion_sin_filtraciones(entorno, monkeypatch):
    cliente, _, conn = entorno

    def fallo(*_):
        raise RuntimeError("interno_privado")

    monkeypatch.setattr(api.mfa, "pedir_desafio", fallo)
    for ruta, datos, status in [
        (RUTA + "/desafio", None, 500),
        (RUTA, {**PRUEBA, "codigo": "codigo_privado"}, 400),
    ]:
        r = cliente.post(ruta, json=datos)
        assert r.status_code == status
        assert r.json()["traceId"] == r.headers["X-Request-Id"]
        assert "privado" not in r.text and NUMERO not in r.text
    conn.execute.assert_not_called()


def test_reto_de_otra_entidad_no_llega_al_proveedor(entorno, monkeypatch):
    cliente, alcance, conn = entorno
    proveedor = MagicMock()
    proveedor.mfa.challenge_factor.return_value.id = "reto"
    monkeypatch.setattr(api.mfa, "get_workos", lambda: proveedor)
    monkeypatch.setattr(api.mfa, "_factores", lambda _: ["factor"])
    monkeypatch.setattr(api.mfa, "_clave", lambda: bytes(32))
    reto = cliente.post(RUTA + "/desafio")
    assert reto.status_code == 200
    assert reto.headers["cache-control"] == "no-store"
    alcance.id = 2
    prueba = {**PRUEBA, "comprobante": reto.json()["comprobante"]}
    r = cliente.post(RUTA, json=prueba)
    proveedor.mfa.verify_challenge.assert_not_called()
    assert r.status_code == 403 and r.json()["code"] == "MFA_INVALIDO"
    assert r.json()["traceId"] == r.headers["X-Request-Id"]
    assert r.headers["X-Request-Id"] != reto.headers["X-Request-Id"]
    assert conn.execute.call_args.args[1]["correlacion"] == r.json()["traceId"]


def test_fallo_de_auditoria_impide_revelar(entorno, monkeypatch, caplog):
    cliente, _, conn = entorno
    monkeypatch.setattr(api.mfa, "verificar", lambda *_: True)
    conn.execute.side_effect = RuntimeError("interno_privado")
    r = cliente.post(RUTA, json=PRUEBA)
    assert r.status_code == 500
    assert r.json()["traceId"] == r.headers["X-Request-Id"]
    assert r.headers["cache-control"] == "no-store"
    for dato in ("interno_privado", NUMERO, PRUEBA["comprobante"]):
        assert dato not in r.text and dato not in caplog.text
