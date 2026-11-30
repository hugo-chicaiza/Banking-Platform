"""Cuentas por producto: cada consulta y cada solicitud deja log y auditoría con traceId."""

import logging

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.main import app
from app.modules.contabilidad import cuentas_producto as cp
from tests.sesion import simular_sesion, usuario_con_roles


@pytest.fixture
def cliente(monkeypatch):
    app.dependency_overrides[cooperativa] = lambda: None
    monkeypatch.setattr(cp, "clases", lambda conn, tipo: [])
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_consultar_deja_evento_y_log_con_el_trace_de_la_respuesta(
    cliente, eventos_auditados, caplog
):
    with caplog.at_level(logging.INFO, logger="app.peticiones"):
        r = cliente.get(
            "/api/v1/contabilidad/cuentas-producto/clases",
            params={"idTipoProducto": 1},
            headers={"X-Request-Id": "traza-prueba-1"},
        )

    assert r.status_code == 200
    assert r.headers["X-Request-Id"] == "traza-prueba-1"
    evento = next(e for e in eventos_auditados if e.accion == "CON_MAPEO_CONSULTADO")
    assert evento.resultado == "Exitoso"
    assert evento.tabla == "Contabilidad.CuentaProducto"
    assert "clases tipo=1" in evento.descripcion
    lineas = [m for m in caplog.records if m.name == "app.peticiones"]
    assert len(lineas) == 1
    assert lineas[0].trace_id == r.headers["X-Request-Id"]
    assert all(
        "evento=CON_MAPEO_CONSULTADO" not in m.getMessage() for m in caplog.records
    )


def test_consulta_fallida_tambien_se_audita(cliente, monkeypatch, eventos_auditados):
    def falla(conn, tipo):
        raise RuntimeError("boom")

    monkeypatch.setattr(cp, "clases", falla)
    r = TestClient(app, raise_server_exceptions=False).get(
        "/api/v1/contabilidad/cuentas-producto/clases"
    )

    assert r.status_code == 500
    evento = next(e for e in eventos_auditados if e.accion == "CON_MAPEO_CONSULTADO")
    assert evento.resultado == "Fallido"
