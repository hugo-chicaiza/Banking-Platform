from datetime import date
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.security import operador
from app.modules.creditos import garantes, garantes_api
from app.modules.creditos.garantes_schemas import GaranteBienCreate, validar_vinculo
from tests.sesion import simular_sesion, usuario_con_roles


@pytest.mark.parametrize(
    ("cambio", "codigo"),
    [
        ({"mismo_deudor": True}, "GARANTE_ES_DEUDOR"),
        ({"nacimiento": date(2008, 12, 1)}, "GARANTE_MENOR_EDAD"),
        ({"consentimiento_vigente": False}, "CONSENTIMIENTO_GARANTE_REQUERIDO"),
        ({"creditos_vigentes": 2}, "GARANTE_EXCEDE_LIMITE"),
    ],
)
def test_reglas_de_vinculacion(cambio, codigo):
    base = {
        "mismo_deudor": False,
        "nacimiento": date(2008, 11, 30),
        "hoy": date(2026, 11, 30),
        "consentimiento_vigente": True,
        "creditos_vigentes": 1,
        "max_creditos": 2,
    }
    validar_vinculo(**base)
    with pytest.raises(HTTPException) as error:
        validar_vinculo(**(base | cambio))
    assert cast(dict[str, object], error.value.detail)["code"] == codigo


def test_inmueble_exige_escritura():
    bien = GaranteBienCreate.model_validate(
        {"tipoBien": "Inmueble", "descripcion": "Casa", "valorAvaluo": "10000"}
    )
    with pytest.raises(HTTPException) as error:
        bien.validar_escritura()
    assert cast(dict[str, object], error.value.detail)["code"] == "ESCRITURA_INCOMPLETA"


def test_endpoints_de_alta_consulta_bienes_y_vinculo(monkeypatch):
    app = FastAPI()
    app.include_router(garantes_api.router)
    simular_sesion(app, usuario_con_roles("ASESOR"))
    conn = MagicMock()
    app.dependency_overrides[cooperativa] = lambda: conn
    fila = {
        "id_garante": 7,
        "nombres": "Persona de prueba",
        "apellidos": None,
        "es_externo": False,
    }
    conn.execute.return_value.mappings.return_value = mock_filas = MagicMock()
    mock_filas.one.return_value = fila
    mock_filas.__iter__.return_value = iter([fila])
    conn.execute.return_value.scalar_one.return_value = 12
    alta = MagicMock(return_value=7)
    vinculo = MagicMock()
    eventos = MagicMock()
    monkeypatch.setattr(garantes, "registrar", alta)
    monkeypatch.setattr(garantes, "vincular", vinculo)
    monkeypatch.setattr(operador, "encolar_evento", eventos)
    monkeypatch.setattr(garantes_api.solicitudes_api, "detalle", MagicMock())
    with TestClient(app) as api:
        listado = api.get("/creditos/garantes")
        assert listado.json() == [
            {
                "idGarante": 7,
                "nombres": "Persona de prueba",
                "apellidos": None,
                "esExterno": False,
            }
        ]
        assert listado.headers["Cache-Control"] == "no-store"
        assert (
            api.post(
                "/creditos/garantes", json={"esExterno": False, "idCliente": 3}
            ).status_code
            == 201
        )
        bien = api.post(
            "/creditos/garantes/7/bienes",
            json={"tipoBien": "Otro", "descripcion": "Equipo", "valorAvaluo": "50"},
        )
        assert bien.status_code == 201
        assert bien.json()["idGaranteBien"] == 12
        assert (
            api.post(
                "/creditos/solicitudes/9/garantes", json={"idGarante": 7}
            ).status_code
            == 204
        )
    vinculo.assert_called_once_with(conn, 9, 7, "001")
    assert [llamada.kwargs["codigo"] for llamada in eventos.call_args_list] == [
        "CRE_GARANTE_REGISTRADO",
        "CRE_GARANTE_BIEN_REGISTRADO",
        "CRE_GARANTE_VINCULADO",
    ]
