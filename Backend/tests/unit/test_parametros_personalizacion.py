from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.database.db import cooperativa
from app.core.security.secciones import seccion_api
from app.modules.parametros import personalizacion_api, router
from tests.sesion import simular_sesion, usuario_con_roles

_BASE = "/api/v1/parametros/personalizacion"


@pytest.mark.parametrize(
    "ruta",
    ["/etiquetas/cliente/es", "/ayuda/socios/1.0/es"],
)
def test_un_asesor_no_configura_etiquetas_o_ayuda(ruta):
    app = FastAPI()
    app.include_router(router.router, prefix="/api/v1")
    simular_sesion(app, usuario_con_roles("ASESOR"))
    conexion = Mock(side_effect=AssertionError("El control debe anteceder a SQL"))
    app.dependency_overrides[cooperativa] = conexion
    respuesta = TestClient(app).put(f"{_BASE}{ruta}", json={"texto": "Texto"})
    assert respuesta.status_code == 403
    conexion.assert_not_called()
    assert seccion_api("PUT", f"{_BASE}{ruta}") == "parametros.consultar"


@pytest.mark.parametrize(
    "datos",
    [
        {"texto": "texto", "idEntidad": 99},
        {"texto": "texto", "manualClave": "../privado"},
        {"texto": "texto", "manualClave": "https://ejemplo.test/manual"},
        {"texto": "ayuda\u0000"},
    ],
)
def test_ayuda_rechaza_entidad_explicita_manuales_externos_y_control(datos):
    with pytest.raises(ValidationError):
        personalizacion_api.TextoAyuda.model_validate(datos)


def test_texto_aplica_longitud_real_de_columna_nvarchar():
    with pytest.raises(ValidationError):
        personalizacion_api.TextoEtiqueta(texto="𐍈" * 101)
