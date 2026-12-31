"""BPM-I01: configuración de niveles y simulador. Las reglas con datos reales están en
tests/integration/bpm_i01_sql_lab.py."""

import json
from datetime import date
from decimal import Decimal
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.modules.creditos import configuracion, configuracion_api, niveles
from app.modules.creditos.configuracion_schemas import Aprobador, Clase, Escalamiento
from tests.sesion import simular_sesion, usuario_con_roles

FECHA = date(2026, 12, 31)
NIVEL = {"nivelJerarquiaMinimo": 1}


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return cast(dict[str, str], error.value.detail)["code"]


@pytest.mark.parametrize(
    ("clase", "filas", "codigo"),
    [
        ("niveles", [{"montoDesde": "1", **NIVEL}], "HUECO_EN_NIVELES"),
        (
            "niveles",
            [
                {"montoDesde": "0", "montoHasta": "5000", **NIVEL},
                {"montoDesde": "5001", **NIVEL},
            ],
            "HUECO_EN_NIVELES",
        ),
        (
            "escalamientos",
            [{"criterio": "PEP", **NIVEL}, {"criterio": "PEP", **NIVEL}],
            "CRITERIO_DUPLICADO",
        ),
        ("escalamientos", [{"criterio": "OFICINA", **NIVEL}], "FILA_INVALIDA"),
        (
            "escalamientos",
            [{"criterio": "PEP", "idAgencia": "001", **NIVEL}],
            "FILA_INVALIDA",
        ),
        (
            "aprobadores",
            [{"idUsuario": 1, "nivelJerarquia": 1}] * 2,
            "APROBADOR_DUPLICADO",
        ),
        (
            "aprobadores",
            [{"idUsuario": 1, "nivelJerarquia": 1, "organo": "Gerencia"}],
            "FILA_INVALIDA",
        ),
        (
            "aprobadores",
            [{"idUsuario": 1, "nivelJerarquia": 1, "montoMaximo": "10"}],
            "FILA_INVALIDA",
        ),
        (
            "aprobadores",
            [{"idUsuario": 1, "nivelJerarquia": 1, "ponderacion": 0}],
            "FILA_INVALIDA",
        ),
        (
            "escalamientos",
            [
                {
                    "criterio": "PEP",
                    "nivelJerarquiaMinimo": 1,
                    "aprobacionesRequeridas": 3,
                    "ponderacionRequerida": 2,
                }
            ],
            "FILA_INVALIDA",
        ),
    ],
)
def test_configuracion_invalida(clase: Clase, filas, codigo):
    with pytest.raises(HTTPException) as error:
        configuracion.validar_filas(clase, filas)
    assert _codigo(error) == codigo


def test_configuracion_valida():
    configuracion.validar_filas(
        "niveles",
        [
            {"montoDesde": "5000.01", "montoHasta": None, **NIVEL},
            {"montoDesde": "0", "montoHasta": "5000", **NIVEL},
        ],
    )
    configuracion.validar_filas(
        "escalamientos",
        [
            {"criterio": "OFICINA", "idAgencia": "001", **NIVEL},
            {"criterio": "OFICINA", "idAgencia": "002", **NIVEL},
        ],
    )
    configuracion.validar_filas(
        "aprobadores",
        [
            {
                "idUsuario": 1,
                "nivelJerarquia": 3,
                "organo": "Gerencia",
                "montoMaximo": "10000",
                "sustento": "Reglamento interno",
            }
        ],
    )


def test_aprobadores_solo_en_el_alcance_general():
    with pytest.raises(HTTPException) as error:
        configuracion.alcance(MagicMock(), "aprobadores", 3)
    assert _codigo(error) == "ALCANCE_INVALIDO"


def test_aprobadores_y_agencias_deben_existir(monkeypatch):
    seguridad = MagicMock()
    conexion = seguridad.return_value.connect.return_value.__enter__.return_value
    conexion.execute.return_value.scalars.return_value = [1]
    monkeypatch.setattr(configuracion, "get_engine", seguridad)
    uno = Aprobador(id_usuario=1, nivel_jerarquia=1)
    configuracion._validar_aprobadores([uno])
    with pytest.raises(HTTPException) as error:
        configuracion._validar_aprobadores(
            [uno, Aprobador(id_usuario=2, nivel_jerarquia=1)]
        )
    assert _codigo(error) == "APROBADOR_NO_VALIDO"

    conn = MagicMock()
    conn.execute.return_value.scalars.return_value = ["001"]
    oficina = Escalamiento(
        criterio="OFICINA", nivel_jerarquia_minimo=2, id_agencia="002"
    )
    with pytest.raises(HTTPException) as error:
        configuracion._validar_agencias(conn, [oficina])
    assert _codigo(error) == "AGENCIA_NO_ENCONTRADA"


def test_en_un_encargo_cuenta_el_delegante_sin_su_organo(monkeypatch):
    monkeypatch.setattr(
        niveles,
        "_aprobadores",
        lambda *_: [
            Aprobador(id_usuario=5, nivel_jerarquia=4, organo="ConsejoAdministracion")
        ],
    )
    conn = MagicMock()
    assert niveles.por_quien_decide(conn, 9, 5, 7, FECHA) == niveles.Quien(4)
    assert niveles.por_quien_decide(conn, 9, None, 7, FECHA) == niveles.Quien(0)
    assert niveles.nivel_visible(conn, 9, [5], 7, FECHA) == 4
    exigencia = niveles.Exigencia(1, 1, ("ConsejoAdministracion",))
    with pytest.raises(HTTPException) as error:
        niveles.comprobar(exigencia, niveles.Quien(4), Decimal(1))
    assert _codigo(error) == "APROBACION_ORGANO_REQUERIDA"


@pytest.fixture
def cliente(monkeypatch):
    app = FastAPI()
    app.include_router(configuracion_api.router)
    app.dependency_overrides[cooperativa] = lambda: MagicMock()
    simular_sesion(app, usuario_con_roles("ADMIN"))
    monkeypatch.setattr(configuracion, "alcance", lambda *_: {})
    monkeypatch.setattr(configuracion, "fecha_contable", lambda _: FECHA)
    monkeypatch.setattr(
        niveles,
        "_banda",
        lambda _c, monto, *_: niveles.Exigencia(1 if monto <= 5000 else 2, 1),
    )
    monkeypatch.setattr(configuracion, "vigente", lambda *_: None)
    return TestClient(app)


def test_simulador(cliente):
    def simular(**parametros):
        r = cliente.get("/creditos/niveles-aprobacion", params=parametros)
        assert r.status_code == 200, r.text
        return r.json()

    assert simular(monto="8000", idTipoCredito=1) == {
        "nivelRequerido": 2,
        "aprobacionesRequeridas": 1,
        "ponderacionRequerida": 1,
        "organosRequeridos": [],
        "motivos": ["MONTO"],
    }
    cupo = simular(monto="3000", criterio="SUJETO_CUPO")
    assert cupo["organosRequeridos"] == ["ConsejoAdministracion"]
    assert cupo["motivos"] == ["MONTO", "SUJETO_CUPO"]
    revision = simular(monto="3000", operacion="REFINANCIAMIENTO")
    assert revision["organosRequeridos"] == ["ConsejoAdministracion", "Gerencia"]
    original = simular(monto="3000", operacion="NOVACION", originalConsejo="true")
    assert original["motivos"] == ["MONTO", "NOVACION", "ORIGINAL_CONSEJO"]


@pytest.mark.parametrize(
    "parametros",
    [
        {},
        {"monto": "0"},
        {"monto": "1", "criterio": "OTRO"},
        {"monto": "1", "operacion": "OTRA"},
        {"monto": "1", "idAgencia": "1"},
    ],
)
def test_simulador_rechaza_parametros_invalidos(cliente, parametros):
    r = cliente.get("/creditos/niveles-aprobacion", params=parametros)
    assert r.status_code == 400


def test_la_constancia_es_json():
    exigencia = niveles.Exigencia(2, 2, ("Gerencia",), ("MONTO", "PEP"))
    assert json.loads(exigencia.constancia()) == {
        "nivel": 2,
        "votos": 2,
        "ponderacion": 2,
        "organos": ["Gerencia"],
        "motivos": ["MONTO", "PEP"],
    }


@pytest.mark.parametrize(
    ("firmas", "completa"),
    [
        ([], False),
        ([3], False),  # suma suficiente, pero una sola persona
        ([1, 1], False),  # dos personas, suma insuficiente
        ([2, 1], True),
        ([1, 1, 1], True),
    ],
)
def test_la_ponderacion_se_suma_a_las_firmas_sin_reemplazarlas(firmas, completa):
    exigencia = niveles.Exigencia(1, 2, ponderacion_minima=3)
    assert exigencia.completa(firmas) is completa


def test_sin_ponderacion_configurada_bastan_las_firmas():
    assert niveles.Exigencia(1, 2).completa([1, 1])
    filas = configuracion.validar_filas(
        "niveles", [{"montoDesde": "0", "montoHasta": None, **NIVEL}]
    )
    # Las versiones ya guardadas se leen igual que antes
    assert "ponderacionRequerida" not in filas[0].model_dump(by_alias=True)
