from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.api.middleware import TraceIdMiddleware
from app.core.config.logs import trace_id_actual
from app.core.database.db import cooperativa
from app.modules.creditos.solicitudes_api import router
from tests.sesion import simular_sesion, usuario_con_roles


def test_consulta_de_solicitudes_correlaciona_respuesta_y_log(monkeypatch):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.add_middleware(TraceIdMiddleware)
    simular_sesion(app, usuario_con_roles("ASESOR"))
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = []
    app.dependency_overrides[cooperativa] = lambda: conn
    trazas = []
    monkeypatch.setattr(
        "app.core.api.middleware.logger.info",
        lambda *args: trazas.append(trace_id_actual.get()),
    )

    with TestClient(app) as api:
        listado = api.get("/api/v1/creditos/solicitudes")
        historial = api.get("/api/v1/creditos/solicitudes/7/historial")

    assert listado.status_code == 200
    assert listado.headers["Cache-Control"] == "no-store"
    assert historial.status_code == 404
    assert historial.json()["traceId"] == historial.headers["X-Request-Id"]
    assert trazas == [
        listado.headers["X-Request-Id"],
        historial.headers["X-Request-Id"],
    ]
    assert trazas[0] != trazas[1]
    assert conn.execute.call_count == 2
    assert conn.execute.call_args.args[1]["agencia"] == "001"
    assert conn.execute.call_args.args[1]["actor"] == 1
