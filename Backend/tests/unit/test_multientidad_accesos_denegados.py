"""Accesos denegados con varias cooperativas: cada uno queda en la bitácora que le toca."""

from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.api.middleware import TraceIdMiddleware
from app.core.database import entidad
from app.core.database.entidad import Entidad
from app.core.security import audit, auth

A, B = Entidad(1, "org_uno"), Entidad(2, "org_dos")


@pytest.fixture
def bitacoras(monkeypatch, eventos_auditados):
    plataforma: list[audit.EventoAuditoria] = []
    cooperativas: list[tuple[int, audit.EventoAuditoria]] = []
    monkeypatch.setattr(
        audit, "_persistir", lambda e: cooperativas.append((entidad.id_actual(), e))
    )
    monkeypatch.setattr(audit, "_persistir_sin_entidad", plataforma.append)

    def registro(*filas):
        monkeypatch.setattr(entidad, "_leer_registro", lambda: list(filas))
        entidad.reiniciar_registro()

    yield registro, cooperativas, plataforma
    entidad.reiniciar_registro()


def _cliente() -> TestClient:
    app = FastAPI()
    app.add_middleware(audit.AccesoDenegadoMiddleware)
    app.add_middleware(TraceIdMiddleware)

    @app.get("/api/sin-sesion")
    def sin_sesion():
        raise HTTPException(401)

    @app.get("/api/organizacion/{organizacion}")
    def organizacion(organizacion: str):
        auth._fijar_entidad(organizacion)
        raise HTTPException(403)

    return TestClient(app)


@pytest.mark.parametrize(
    "ruta,estado",
    [("/api/sin-sesion", 401), ("/api/organizacion/org_ajena", 403)],
)
def test_sin_cooperativa_resuelta_va_a_la_bitacora_de_plataforma(
    bitacoras, ruta, estado
):
    registro, cooperativas, plataforma = bitacoras
    registro(A, B)
    assert _cliente().get(ruta).status_code == estado
    assert cooperativas == []
    assert [e.descripcion.split()[0] for e in plataforma] == [str(estado)]


def test_con_cooperativa_resuelta_va_a_su_bitacora(bitacoras):
    registro, cooperativas, plataforma = bitacoras
    registro(A, B)
    assert _cliente().get("/api/organizacion/org_dos").status_code == 403
    assert [i for i, _ in cooperativas] == [2]
    assert plataforma == []


def test_con_una_sola_activa_sigue_en_su_bitacora(bitacoras):
    registro, cooperativas, plataforma = bitacoras
    registro(A)
    assert _cliente().get("/api/sin-sesion").status_code == 401
    assert [i for i, _ in cooperativas] == [1]
    assert plataforma == []


def test_la_bitacora_de_plataforma_solo_inserta(monkeypatch):
    conn = MagicMock()

    @contextmanager
    def begin():
        yield conn

    monkeypatch.setattr(audit, "get_engine", lambda _: MagicMock(begin=begin))
    audit._persistir_sin_entidad(
        audit.EventoAuditoria(
            "ACCESO_DENEGADO", None, None, "Fallido", None, "8.8.8.8", "x" * 600
        )
    )
    sql, parametros = conn.execute.call_args.args
    assert "INSERT Auditoria.AccesoSinEntidad" in str(sql)
    assert conn.execute.call_count == 1 and len(parametros["descripcion"]) == 500
