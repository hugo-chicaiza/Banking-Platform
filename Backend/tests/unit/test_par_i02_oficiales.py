from datetime import date
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.security import plataforma
from app.modules.catalogos import oficiales
from tests.sesion import simular_sesion, usuario_con_roles

CSV = b"Codigo,Nombre,Padre\nA,Seccion,\nA01,Division,A\nA011,Grupo,A01\nA0111,Clase,A011\n"
FUENTE = "https://aplicaciones2.ecuadorencifras.gob.ec/SIN/descargas/ciiu.xlsx"


# REQ asvs 5.2.2
@pytest.mark.parametrize(
    ("nombre", "contenido"),
    [("ciiu.xls", CSV), ("ciiu.csv", b"PK\x03\x04"), ("ciiu.csv", CSV + b"\xff")],
)
def test_importacion_oficial_exige_extension_y_contenido_csv(nombre, contenido):
    with pytest.raises(HTTPException, match="CSV_OFICIAL_INVALIDO"):
        oficiales.leer_csv(nombre, contenido, "ciiu")


def test_jerarquia_ciiu_y_formulas():
    correcto = oficiales.leer_csv("ciiu.csv", CSV, "ciiu")
    assert all(f.error is None for f in correcto)
    datos = CSV + b"A0111.1,=SUMA(1),A0111\nA0111.11,Actividad,A0111\n"
    revision = oficiales.leer_csv("ciiu.csv", datos, "ciiu")
    assert [f.error for f in revision[-2:]] == [
        "NOMBRE_INVALIDO",
        "PADRE_CIIU_INVALIDO",
    ]


def test_fuente_seps_debe_ser_oficial():
    with pytest.raises(HTTPException, match="EDICION_OFICIAL_INVALIDA"):
        oficiales.validar_edicion("seps-t01", "1", FUENTE, date(2027, 1, 1))


# REQ asvs 8.3.1
@pytest.mark.parametrize("ruta", ["/ciiu/importaciones", "/importaciones/1/aplicar"])
def test_concesion_antes_de_abrir_sql(monkeypatch, ruta):
    app = FastAPI()
    app.include_router(oficiales.router)
    simular_sesion(app, usuario_con_roles("ADMIN"))
    monkeypatch.setattr(plataforma, "_consultar", lambda _: False)
    conexion = Mock(
        side_effect=AssertionError("La consulta requiere concesión de plataforma")
    )
    app.dependency_overrides[cooperativa] = conexion
    assert TestClient(app).post("/oficiales" + ruta).status_code == 403
    conexion.assert_not_called()
