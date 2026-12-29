from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.security import plataforma
from app.modules.catalogos import importaciones_geografia as cargas
from tests.sesion import simular_sesion, usuario_con_roles

CABECERA = b"Codigo,Nombre,Edicion,Desde,Hasta\n"
CANTON = b"0101,Canton QA,2027,2027-01-01,\n"
CABECERA_CANTON = b"010150,Cabecera QA,2027,2027-01-01,\n"


# REQ asvs 5.2.2
@pytest.mark.parametrize(
    ("nombre", "cuerpo"),
    [
        ("geografia.txt", CABECERA + CANTON),
        ("geografia.csv", b"PK\x03\x04"),
        ("geografia.csv", CABECERA + b"0101,\xff,2027,2027-01-01,\n"),
    ],
)
def test_rechaza_archivos_incompatibles(nombre, cuerpo):
    with pytest.raises(HTTPException, match="ARCHIVO_GEOGRAFIA_INVALIDO"):
        cargas.leer_csv(nombre, cuerpo)


def test_conserva_ceros_y_rechaza_formula_y_padre_ausente():
    conn = Mock()
    conn.execute.return_value.mappings.return_value = []
    datos = CABECERA + CANTON + CABECERA_CANTON + b"020151,=SALIDA,2027,2027-01-01,\n"
    filas = cargas.revisar(conn, cargas.leer_csv("qa.csv", datos))
    assert [f.codigo for f in filas[:2]] == ["0101", "010150"]
    assert [f.error for f in filas] == [None, None, "NOMBRE_GEOGRAFIA_INVALIDO"]
    filas = cargas.revisar(conn, cargas.leer_csv("qa.csv", CABECERA + CABECERA_CANTON))
    assert filas[0].error == "CANTON_GEOGRAFIA_FALTANTE"


# REQ asvs 8.3.1
@pytest.mark.parametrize("sufijo", ["", "/1/aplicar"])
def test_exige_concesion_de_plataforma_antes_de_abrir_bd(monkeypatch, sufijo):
    app = FastAPI()
    app.include_router(cargas.router)
    simular_sesion(app, usuario_con_roles("ADMIN"))
    monkeypatch.setattr(plataforma, "_consultar", lambda _: False)
    conexion = Mock(side_effect=AssertionError("es una operación de plataforma"))
    app.dependency_overrides[cooperativa] = conexion
    assert TestClient(app).post("/geografia/importaciones" + sufijo).status_code == 403
    conexion.assert_not_called()


# REQ asvs 5.2.1
def test_limita_tamano_del_csv_antes_de_persistir(monkeypatch):
    app = FastAPI()
    app.include_router(cargas.router)
    simular_sesion(app, usuario_con_roles("ADMIN"))
    monkeypatch.setattr(plataforma, "_consultar", lambda _: True)
    persistir = Mock(
        side_effect=AssertionError("un archivo excesivo no debe persistir")
    )
    monkeypatch.setattr(cargas, "_guardar_revision", persistir)
    app.dependency_overrides[cooperativa] = lambda: Mock()
    respuesta = TestClient(app).post(
        "/geografia/importaciones",
        headers={"Content-Type": "text/csv", "X-Nombre-Archivo": "qa.csv"},
        content=b"a" * (512 * 1024 + 1),
    )
    assert respuesta.status_code == 422
    assert respuesta.json()["code"] == "ARCHIVO_GEOGRAFIA_INVALIDO"
    persistir.assert_not_called()
