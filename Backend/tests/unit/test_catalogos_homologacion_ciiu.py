from datetime import date
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad, fijar
from app.modules.catalogos import homologacion_ciiu
from app.modules.catalogos.router import router
from app.modules.seguridad.funciones_catalogo import funcion_api
from tests.sesion import usuario_con_roles

RUTA = "/api/v1/catalogos/ciiu/homologaciones/31"
HOY = date(2026, 12, 28)
ALTA = {"sistema": "SEPS", "codigoExterno": "DEMO-31", "vigenciaDesde": "2026-12-28"}


@pytest.fixture
def conn() -> Connection:
    return MagicMock(spec=Connection)


def _cliente(conn: Connection, rol: str, entidad: int = 41) -> TestClient:
    from app.core.security.auth import usuario_actual

    def sesion():
        fijar(Entidad(entidad))
        return usuario_con_roles(rol)

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[cooperativa] = lambda: conn
    app.dependency_overrides[usuario_actual] = sesion
    return TestClient(app)


def test_listado_usa_entidad_de_sesion_y_prohibe_cache(conn, monkeypatch):
    monkeypatch.setattr(homologacion_ciiu, "hoy", lambda: HOY)
    vigente, lista = MagicMock(), MagicMock()
    vigente.scalar.return_value = 1
    lista.mappings.return_value = [
        {
            "id_homologacion": 7,
            "sistema": "SEPS",
            "codigo_externo": "DEMO-31",
            "vigencia_desde": HOY,
            "vigencia_hasta": None,
        }
    ]
    conn.execute.side_effect = [vigente, lista]
    respuesta = _cliente(conn, "ASESOR", 42).get(RUTA, headers={"X-Entidad": "41"})
    assert respuesta.status_code == 200
    assert respuesta.headers["Cache-Control"] == "no-store"
    assert respuesta.json()[0]["idHomologacion"] == 7
    assert conn.execute.call_args.args[1] == {
        "entidad": 42,
        "actividad": 31,
        "desde": HOY,
        "hasta": HOY,
    }


def test_consulta_de_historial_incluye_vigencias_anteriores_y_no_acepta_otra_entidad(
    conn, monkeypatch
):
    monkeypatch.setattr(homologacion_ciiu, "hoy", lambda: HOY)
    existe, lista = MagicMock(), MagicMock()
    existe.scalar.return_value = 1
    lista.mappings.return_value = [
        {
            "id_homologacion": 7,
            "sistema": "SEPS",
            "codigo_externo": "SEPS-ANTERIOR",
            "vigencia_desde": date(2026, 1, 1),
            "vigencia_hasta": date(2026, 12, 27),
        }
    ]
    conn.execute.side_effect = [existe, lista]
    cliente = _cliente(conn, "SUPERVISOR", 42)
    manipulada = cliente.get(RUTA, params={"anio": 2026, "idEntidad": 41})
    assert manipulada.status_code == 400
    assert cliente.get(RUTA, params={"anio": 10000}).status_code == 422
    conn.execute.assert_not_called()

    resultado = cliente.get(RUTA, params={"anio": 2026})
    assert resultado.status_code == 200
    assert resultado.json()[0]["vigenciaHasta"] == "2026-12-27"
    assert conn.execute.call_args_list[0].args[0] is homologacion_ciiu._EXISTE_DIVISION
    assert conn.execute.call_args.args[1] == {
        "entidad": 42,
        "actividad": 31,
        "desde": date(2026, 1, 1),
        "hasta": date(2026, 12, 31),
    }


def test_escritura_exige_permisos_y_rechaza_entidad_en_cuerpo(conn):
    assert funcion_api("GET", RUTA) == "catalogos.consultar"
    assert funcion_api("POST", RUTA) == "catalogos.crear"
    assert _cliente(conn, "ASESOR").post(RUTA, json=ALTA).status_code == 403
    assert (
        _cliente(conn, "ADMIN").post(RUTA, json={**ALTA, "idEntidad": 42}).status_code
        == 422
    )
    conn.execute.assert_not_called()


def test_vigencia_y_solape_se_resuelven_antes_de_insertar(conn, monkeypatch):
    monkeypatch.setattr(homologacion_ciiu, "hoy", lambda: HOY)
    inexistente, vigente, solape = MagicMock(), MagicMock(), MagicMock()
    inexistente.scalar.return_value = None
    vigente.scalar.return_value = 1
    solape.scalar.return_value = 1
    conn.execute.side_effect = [inexistente, vigente, solape]
    cliente = _cliente(conn, "ADMIN")
    assert cliente.get(RUTA).status_code == 404
    assert cliente.post(RUTA, json=ALTA).status_code == 409
    assert conn.execute.call_count == 3
