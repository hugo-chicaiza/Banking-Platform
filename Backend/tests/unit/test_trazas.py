"""Traza por grupo: productos, catálogos, clientes, usuarios y accesos dejan log con el
traceId de la respuesta, y las consultas sensibles además quedan auditadas."""

import logging

import pytest
from fastapi.testclient import TestClient

from app.core.config.logs import trace_id_actual
from app.core.database.db import cooperativa, seguridad
from app.core.trazabilidad import SIN_TRAZA, en_traza_vigente
from app.main import app
from app.modules.catalogos import repository as catalogos_repo
from app.modules.clientes import service as clientes_service
from app.modules.clientes.schemas import PageCliente
from app.modules.productos import service as productos_service
from app.modules.seguridad import service as seguridad_service
from tests.sesion import simular_sesion, usuario_con_roles

TRAZA = {"X-Request-Id": "traza-grupo-1"}


@pytest.fixture
def cliente():
    app.dependency_overrides[cooperativa] = lambda: None
    app.dependency_overrides[seguridad] = lambda: None
    simular_sesion(app, usuario_con_roles("ADMIN"))
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def _lineas(caplog, evento: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if f"evento={evento} " in r.getMessage()]


def test_productos_deja_log_con_el_trace_y_sin_auditar(
    cliente, monkeypatch, eventos_auditados, caplog
):
    monkeypatch.setattr(productos_service, "listar_productos", lambda conn: [])
    with caplog.at_level(logging.INFO, logger="app.trazas"):
        r = cliente.get("/api/v1/productos", headers=TRAZA)

    assert r.status_code == 200
    assert r.headers["X-Request-Id"] == "traza-grupo-1"
    (linea,) = _lineas(caplog, "PRD_CONSULTA")
    assert "ruta=/api/v1/productos" in linea.getMessage()
    assert "resultado=Exitoso" in linea.getMessage()
    assert getattr(linea, "trace_id", None) == "traza-grupo-1"
    assert not [e for e in eventos_auditados if e.accion.endswith("_CONSULTADO")]


def test_catalogo_fallido_queda_en_el_log(cliente, monkeypatch, caplog):
    def falla(conn):
        raise RuntimeError("boom")

    monkeypatch.setattr(catalogos_repo, "listar_paises", falla)
    with caplog.at_level(logging.INFO, logger="app.trazas"):
        r = cliente.get("/api/v1/catalogos/paises", headers=TRAZA)

    assert r.status_code == 500
    (linea,) = _lineas(caplog, "CAT_CONSULTA")
    assert linea.levelno == logging.WARNING
    assert "status=500 resultado=Fallido motivo=ERROR_INTERNO" in linea.getMessage()


def test_busqueda_de_clientes_se_audita_con_el_trace(
    cliente, monkeypatch, eventos_auditados, caplog
):
    monkeypatch.setattr(
        clientes_service,
        "listar_clientes",
        lambda conn, filtros: PageCliente(items=[], total=0, page=1, page_size=20),
    )
    with caplog.at_level(logging.INFO, logger="app.trazas"):
        r = cliente.post(
            "/api/v1/clientes/busqueda", json={"nombre": "perez"}, headers=TRAZA
        )

    assert r.status_code == 200, r.text
    evento = next(e for e in eventos_auditados if e.accion == "CLI_CONSULTADO")
    assert evento.resultado == "Exitoso"
    assert "perez" not in evento.descripcion
    (linea,) = _lineas(caplog, "CLI_CONSULTA")
    assert "perez" not in linea.getMessage()


def test_roles_y_accesos_se_auditan(cliente, monkeypatch, eventos_auditados, caplog):
    monkeypatch.setattr(seguridad_service, "listar_roles", list)
    with caplog.at_level(logging.INFO, logger="app.trazas"):
        r = cliente.get("/api/v1/seguridad/roles", headers=TRAZA)

    assert r.status_code == 200
    evento = next(e for e in eventos_auditados if e.accion == "SEG_CONSULTADO")
    assert evento.descripcion and "/api/v1/seguridad/roles" in evento.descripcion
    assert _lineas(caplog, "SEG_CONSULTA")


def test_operacion_deja_log_de_operacion(cliente, caplog):
    with caplog.at_level(logging.INFO, logger="app.trazas"):
        cliente.post("/api/v1/productos", json={}, headers=TRAZA)

    (linea,) = _lineas(caplog, "PRD_OPERACION")
    assert "metodo=POST" in linea.getMessage()


@pytest.mark.parametrize(
    ("url", "evento"),
    [
        ("/api/v1/auditoria/eventos/busqueda", "AUD_CONSULTA"),
        ("/api/v1/auditoria/verificaciones", "AUD_OPERACION"),
        ("/api/v1/sistema/tareas/AUD_ARCHIVAR/ejecuciones", "SIS_OPERACION"),
    ],
)
def test_auditoria_y_monitor_dejan_log_con_el_trace(cliente, caplog, url, evento):
    # Cuerpo vacío: basta el rechazo para comprobar que la petición queda trazada
    with caplog.at_level(logging.INFO, logger="app.trazas"):
        cliente.post(url, json={}, headers=TRAZA)

    (linea,) = _lineas(caplog, evento)
    assert getattr(linea, "trace_id", None) == "traza-grupo-1"


def test_tarea_fuera_de_una_peticion_abre_su_propia_traza():
    with en_traza_vigente() as propia:
        assert trace_id_actual.get() == propia != SIN_TRAZA
        with en_traza_vigente() as anidada:
            assert anidada == propia
    assert trace_id_actual.get() == SIN_TRAZA
