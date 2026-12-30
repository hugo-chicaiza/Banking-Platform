"""CLI-I02.4 · Buscar por nombre parecido y por teléfono (#934)."""

import re
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.main import app
from app.modules.clientes import repository
from app.modules.clientes.parecidos import (
    GRUPOS,
    LETRAS,
    PALABRAS,
    SONIDOS,
    clave_sonido,
    numero_nacional,
    patrones_sonido,
)
from tests.sesion import simular_sesion, usuario_con_roles

RUTA = "/api/v1/clientes/busqueda"


def _consulta(**filtros: Any) -> tuple[str, dict[str, object]]:
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = []
    repository.consultar_clientes(cast(Connection, conn), **filtros)
    sentencia, parametros = conn.execute.call_args.args
    return str(sentencia), parametros


@pytest.fixture
def http(monkeypatch: pytest.MonkeyPatch):
    simular_sesion(app, usuario_con_roles("ASESOR"))
    app.dependency_overrides[cooperativa] = lambda: MagicMock()
    llamada = MagicMock(return_value=([], 0))
    monkeypatch.setattr(repository, "consultar_clientes", llamada)
    yield TestClient(app), llamada
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "nombres",
    [
        ("González", "Gonzales", "GONSALEZ", "Gonza\u0301lez"),
        ("Jiménez", "Giménez", "Ximenes"),
        ("Quishpe", "Kishpe", "Quispe"),
        ("Christian", "Cristian", "Kristian"),
        ("Yánez", "Llanes", "Iañez"),
        ("Vásquez", "Básques", "Vazquez"),
        ("Cevallos", "Zeballos", "Sevayos"),
        ("Stephanny", "Stefany"),
        ("Hernández", "Ernandes"),
    ],
)
def test_los_nombres_que_suenan_igual_dan_la_misma_clave(nombres):
    assert len({clave_sonido(nombre) for nombre in nombres}) == 1


def test_la_ch_no_se_confunde_con_la_c():
    assert clave_sonido("Chávez") != clave_sonido("Cávez")


def test_la_clave_no_deja_comodines_ni_compara_por_una_o_dos_letras():
    assert clave_sonido("mar%_[a]^") == "MAR A"
    assert clave_sonido("a b") is None
    assert clave_sonido("%%%") is None


def test_la_consulta_aplica_las_mismas_reglas_en_el_mismo_orden():
    sql, _ = _consulta(nombre="Gonzales")
    expresion = sql[sql.index("TRANSLATE((' ' + NombreBusqueda)") :]
    expresion = expresion[: expresion.index(" AS clave")]
    letras, sonidos = re.findall(r"^\s+'(.*)'[,)]$", expresion, re.MULTILINE)
    assert (letras.replace("''", "'"), sonidos) == (LETRAS, SONIDOS)
    assert tuple(re.findall(r", '([^']+)', '([^']*)'\)", expresion)) == GRUPOS
    assert len(LETRAS) == len(SONIDOS)


def test_lo_buscado_va_en_parametros_y_lo_exacto_sale_primero():
    sql, parametros = _consulta(nombre="Gonzales María")
    assert parametros["nombre_inicio"] == "GONZALES MARÍA%"
    assert (parametros["sonido_1"], parametros["sonido_2"]) == (
        "% GONSALES%",
        "% MARIA%",
    )
    assert parametros["sonido_3"] is None
    assert "GONSALES" not in sql
    assert re.search(r"OVER \(ORDER BY\s+tal_cual DESC,", sql)


def test_un_nombre_largo_no_pierde_palabras():
    patrones = patrones_sonido("Asociación de Producción Agrícola La Esperanza del Sur")
    assert len(patrones) == PALABRAS
    assert patrones[-1] == "% ESPERANSA DEL SUR%"
    sql, _ = _consulta(nombre="Gonzales")
    assert set(re.findall(r"clave LIKE :(\w+)", sql)) == {
        f"sonido_{i}" for i in range(1, PALABRAS + 1)
    }


def test_sin_nombre_no_se_busca_por_parecido():
    _, parametros = _consulta(estado="Activo")
    assert parametros["sonido_1"] is None
    assert parametros["telefono"] is None


@pytest.mark.parametrize(
    ("escrito", "clave"),
    [
        ("0991234567", "991234567"),
        ("+593 99 123-4567", "991234567"),
        ("00593991234567", "991234567"),
        ("+593 (0)99 123 4567", "991234567"),
        ("(02) 234-5678", "22345678"),
        ("2345678", "2345678"),
        ("5931234", "5931234"),
        ("+57 300 123 4567", "573001234567"),
    ],
)
def test_el_telefono_se_compara_sin_prefijos_ni_signos(escrito, clave):
    assert numero_nacional(escrito) == clave
    assert _consulta(telefono=escrito)[1]["telefono"] == f"%{clave}"


def test_el_telefono_basta_como_filtro_y_viaja_en_el_cuerpo(http):
    cliente, llamada = http
    respuesta = cliente.post(RUTA, json={"telefono": " 099 123 4567 "})
    assert respuesta.status_code == 200
    assert llamada.call_args.kwargs["telefono"] == "099 123 4567"
    assert "parameters" not in app.openapi()["paths"][RUTA]["post"]


@pytest.mark.parametrize(
    "telefono", ["", "099123", "+593 0 99123", "09912345ab", "%991234567", "1" * 26]
)
def test_un_telefono_incompleto_o_con_otros_signos_se_rechaza(http, telefono):
    cliente, llamada = http
    respuesta = cliente.post(RUTA, json={"telefono": telefono})
    assert (respuesta.status_code, respuesta.json()["code"]) == (400, "DATOS_INVALIDOS")
    llamada.assert_not_called()
