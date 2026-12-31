from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad
from app.modules.catalogos import horario_canal
from app.modules.seguridad.funciones_catalogo import funcion_api
from tests.sesion import simular_sesion, usuario_con_roles

_RUTA = "/api/v1/catalogos/canales/17/horario"
_CUERPO = {"abreMinuto": 480, "cierraMinuto": 1020}


def _cliente(conn, rol, monkeypatch, entidad=41):
    app = FastAPI()
    app.include_router(horario_canal.router, prefix="/api/v1/catalogos")
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles(rol))
    monkeypatch.setattr(horario_canal, "actual", lambda: Entidad(entidad))
    return TestClient(app)


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"abreMinuto": 1020, "cierraMinuto": 480},
        {"abreMinuto": 480, "cierraMinuto": None},
        {"abreMinuto": 480, "cierraMinuto": 1441},
        {"abreMinuto": "480", "cierraMinuto": 1020},
        {**_CUERPO, "idEntidad": 42},
    ],
)
def test_intervalo_invalido_no_consulta_sql(cuerpo, monkeypatch):
    conn = MagicMock(spec=Connection)
    respuesta = _cliente(conn, "ADMIN", monkeypatch).put(f"{_RUTA}/1", json=cuerpo)
    assert respuesta.status_code == 422
    conn.execute.assert_not_called()


def test_listado_usa_entidad_de_sesion_y_exige_permiso_de_edicion(monkeypatch):
    conn = MagicMock(spec=Connection)
    existe, filas = MagicMock(), MagicMock()
    existe.scalar.return_value = 1
    filas.mappings.return_value = [
        {"dia_iso": 1, "abre_minuto": None, "cierra_minuto": None}
    ]
    conn.execute.side_effect = [existe, filas]
    cliente = _cliente(conn, "ASESOR", monkeypatch, 42)
    respuesta = cliente.get(_RUTA, headers={"X-Entidad": "41"})
    assert respuesta.status_code == 200
    assert respuesta.headers["Cache-Control"] == "no-store"
    assert respuesta.json() == [{"diaIso": 1, "abreMinuto": None, "cierraMinuto": None}]
    assert conn.execute.call_args.args[1] == {"entidad": 42, "canal": 17}
    assert funcion_api("GET", _RUTA) == "catalogos.consultar"
    assert funcion_api("PUT", f"{_RUTA}/1") == "catalogos.editar"
    assert cliente.put(f"{_RUTA}/1", json=_CUERPO).status_code == 403
    assert conn.execute.call_count == 2


def test_edicion_audita_anterior_y_nuevo_solo_una_vez(monkeypatch):
    conn = MagicMock(spec=Connection)
    existe, previo = MagicMock(), MagicMock()
    existe.scalar.return_value = 1
    previo.mappings.return_value.one_or_none.side_effect = [
        {"dia_iso": 1, "abre_minuto": 540, "cierra_minuto": 1050},
        {"dia_iso": 1, "abre_minuto": 480, "cierra_minuto": 1020},
    ]
    conn.execute.side_effect = [existe, previo, MagicMock(), existe, previo]
    auditar = MagicMock()
    monkeypatch.setattr(horario_canal, "auditar", auditar)
    cliente = _cliente(conn, "ADMIN", monkeypatch)
    assert cliente.put(f"{_RUTA}/1", json=_CUERPO).json() == {"diaIso": 1, **_CUERPO}
    assert cliente.put(f"{_RUTA}/1", json=_CUERPO).status_code == 200
    assert conn.execute.call_count == 5
    evento = auditar.return_value.__enter__.return_value
    evento.confirmar.assert_called_once_with(
        conn,
        cambios={
            "antes": {"diaIso": 1, "abreMinuto": 540, "cierraMinuto": 1050},
            "despues": {"diaIso": 1, **_CUERPO},
        },
    )


def test_operaciones_por_canal_solo_lectura_y_permiso(monkeypatch):
    conn = MagicMock(spec=Connection)
    existe, filas = MagicMock(), MagicMock()
    existe.scalar.return_value = 17
    filas.mappings.return_value = [
        {"codigo": "Deposito", "nombre": "Depósito", "permitido": True},
        {"codigo": "Retiro", "nombre": "Retiro", "permitido": False},
    ]
    conn.execute.side_effect = [existe, filas]
    ruta = _RUTA.replace("/horario", "/operaciones")
    respuesta = _cliente(conn, "ASESOR", monkeypatch).get(ruta)
    assert respuesta.status_code == 200
    assert respuesta.headers["Cache-Control"] == "no-store"
    assert respuesta.json() == [
        {"codigo": "Deposito", "nombre": "Depósito", "permitido": True},
        {"codigo": "Retiro", "nombre": "Retiro", "permitido": False},
    ]
    assert conn.execute.call_args.args[1] == {"canal": 17}
    assert funcion_api("GET", ruta) == "catalogos.consultar"
    assert _cliente(conn, "CAJERO", monkeypatch).get(ruta).status_code == 403
    assert _cliente(conn, "ADMIN", monkeypatch).post(ruta, json={}).status_code == 405
    assert conn.execute.call_count == 2
