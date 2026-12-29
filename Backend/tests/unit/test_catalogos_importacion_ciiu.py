"""Regresiones del contrato de carga de divisiones CIIU."""

from datetime import date
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.security import plataforma
from app.core.security.secciones import seccion_api
from app.modules.catalogos import importaciones_ciiu as carga
from app.modules.seguridad.funciones_catalogo import funcion_api
from tests.sesion import simular_sesion, usuario_con_roles

CABECERA = b"Codigo,Descripcion,Seccion,Version,Desde,Hasta\r\n"
FILA = "99,División sintética,U,4.0,2026-12-29,\r\n".encode()


# REQ asvs 5.2.2
@pytest.mark.parametrize(
    ("nombre", "contenido"),
    [
        ("ciiu.txt", CABECERA + FILA),
        ("ciiu.csv", b"%PDF-1.7"),
        ("ciiu.csv", CABECERA + b"\xff"),
        ("ciiu.csv", CABECERA + b"99,\x00,U,4.0,2026-12-29,\n"),
        ("ciiu.csv", CABECERA + b'99,"fila, U,4.0,2026-12-29,\n'),
    ],
)
def test_valida_extension_y_contenido_csv(nombre: str, contenido: bytes) -> None:
    with pytest.raises(HTTPException) as error:
        carga.leer_csv(nombre, contenido)
    assert error.value.status_code == 422


def test_revision_conserva_fecha_futura_y_rechaza_formula_y_duplicado() -> None:
    conn = Mock()
    conn.execute.return_value.mappings.return_value = [
        {
            "Codigo": "U",
            "Id": 1,
            "Estado": "A",
            "Nivel": 1,
            "Padre": None,
            "Descripcion": "Sección sintética",
            "Desde": date.min,
            "Hasta": None,
        }
    ]
    filas = carga.leer_csv(
        "ciiu.csv",
        CABECERA + FILA + b"98,=1+1,U,4.0,2026-12-29,\n",
    )
    assert [row["error"] for row in carga._revisar(conn, filas)] == [
        None,
        "DESCRIPCION_INVALIDA",
    ]
    assert filas[0]["Desde"] == "2026-12-29"
    assert [row["error"] for row in carga._revisar(conn, [filas[0], filas[0]])] == [
        "FILA_DUPLICADA",
        "FILA_DUPLICADA",
    ]


# REQ asvs 8.3.1
@pytest.mark.parametrize("ruta", ["", "/1/aplicar"])
def test_admin_de_cooperativa_no_publica_catalogo_compartido(monkeypatch, ruta):
    ruta_api = "/api/v1/catalogos/ciiu/importaciones" + ruta
    assert funcion_api("POST", ruta_api) == "catalogos.crear"
    assert seccion_api("POST", ruta_api) == "catalogos.consultar"
    app = FastAPI()
    app.include_router(carga.router)
    simular_sesion(app, usuario_con_roles("ADMIN"))
    monkeypatch.setattr(plataforma, "_consultar", lambda _: False)
    conexion = Mock(side_effect=AssertionError("no debe abrir CooperativaDB"))
    app.dependency_overrides[cooperativa] = conexion

    respuesta = TestClient(app).post("/ciiu/importaciones" + ruta)

    assert respuesta.status_code == 403
    conexion.assert_not_called()
