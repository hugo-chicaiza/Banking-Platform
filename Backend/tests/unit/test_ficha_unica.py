"""CLI-I02.2 · Reglas del aviso de fichas parecidas y del garante repetido."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.modules.clientes import ficha_unica
from app.modules.clientes.schemas import ParecidosBody
from app.modules.creditos import garantes

PERSONA = {"nombres": "Ana", "apellidos": "Prueba"}


@pytest.mark.parametrize(
    ("nombres", "apellidos", "ficha", "igual"),
    [
        ("María José", "González", "Maria Gonsales", True),
        ("González", "María", "María José González Pérez", True),
        ("María de los Ángeles", "Pérez", "José de los Pérez", False),
        ("Ana", "De la Torre", "Ana de la Cruz", False),
        # Una palabra no hace de nombre y de apellido a la vez
        ("Santiago", "Santiago", "Santiago Prueba", False),
        ("Santiago", "Santiago", "Santiago Santiago", True),
        # Sin una palabra que comparar no hay parecido
        ("Li", "Wu", "Li Wu", False),
    ],
)
def test_coinciden_un_nombre_y_un_apellido(nombres, apellidos, ficha, igual):
    palabras = [ficha_unica._palabras(texto) for texto in (nombres, apellidos, ficha)]
    assert ficha_unica._mismo_nombre(*palabras) is igual


@pytest.mark.parametrize(
    "datos",
    [
        PERSONA,
        PERSONA | {"telefonoCelular": "123"},
        PERSONA | {"fechaNacimiento": "1990-01-01", "identificacion": "X"},
        {"nombres": "Ana", "fechaNacimiento": "1990-01-01"},
    ],
)
def test_pide_con_que_comparar_y_nada_mas(datos):
    with pytest.raises(ValidationError):
        ParecidosBody.model_validate(datos)


def test_sin_sesion_no_se_consulta():
    with TestClient(app) as api:
        respuesta = api.post("/api/v1/clientes/validaciones/parecidos", json=PERSONA)
    assert respuesta.status_code == 401


@pytest.mark.parametrize(
    ("documento", "equivalente"),
    [
        ("0100000009", "0100000009001"),  # dato-sintetico
        ("0100000009001", "0100000009"),  # dato-sintetico
        # Otro establecimiento, otro dígito o un pasaporte no se convierten
        ("0100000009002", "0100000009002"),  # dato-sintetico
        ("0100000001", "0100000001"),
        ("SINT01", "SINT01"),
    ],
)
def test_cedula_y_ruc_del_garante_son_la_misma_persona(documento, equivalente):
    assert garantes._equivalente(documento) == equivalente
