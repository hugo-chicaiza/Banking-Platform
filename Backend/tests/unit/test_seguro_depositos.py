"""E4-09 (#506): cálculo del Seguro de Depósitos del mes y precondición del cierre mensual.

Sin base de datos: se simulan el repositorio y los parámetros E0-09.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.api.errors import problema
from app.core.database.db import cooperativa
from app.main import app
from app.modules.auth import agencias
from app.modules.contabilidad import cierre_mensual, seguro_depositos
from app.modules.contabilidad import cierre_mensual_repository as repo_mes
from app.modules.contabilidad import seguro_depositos_repository as repo
from app.modules.parametros import general
from tests.sesion import simular_sesion, usuario_con_roles

_URL = "/api/v1/contabilidad/periodos/2026/6/seguro-depositos"
_MES = cierre_mensual.Mes(2026, 6)
_CORTE = date(2026, 6, 30)


def _codigo(error: pytest.ExceptionInfo) -> str:
    assert isinstance(error.value, HTTPException)
    return cast(dict[str, str], error.value.detail)["code"]


@pytest.fixture
def conn():
    conexion = MagicMock()
    conexion.begin.return_value.__enter__.return_value = None
    conexion.begin.return_value.__exit__.return_value = False
    return conexion


@pytest.fixture
def datos(monkeypatch):
    """Junio de 2026 con tres clientes; cada prueba cambia lo que necesita."""
    estado: dict = {
        "periodo": {"estado": "ABIERTO", "fecha_cierre": None},
        "corte": _CORTE,
        "parametros": {
            seguro_depositos.PRIMA_FIJA: Decimal("0.6"),
            seguro_depositos.PRIMA_VARIABLE: Decimal("0.3"),
            seguro_depositos.COBERTURA: Decimal(15000),
        },
        "clientes": [
            {"id_cliente": 1, "cuentas": 2, "saldo": Decimal("20000.00")},
            {"id_cliente": 2, "cuentas": 1, "saldo": Decimal("15000.00")},
            {"id_cliente": 3, "cuentas": 1, "saldo": Decimal("1000.50")},
        ],
        "saldo_anterior": Decimal("3000.00"),
        "asientos": {},
        "pendiente": Decimal(0),
        "fechas_parametro": [],
        "consultas_corte": [],
    }

    def valor(conn, clave, fecha, agencia=None):
        estado["fechas_parametro"].append(fecha)
        if clave not in estado["parametros"]:
            raise problema(404, "VALOR_NO_DISPONIBLE", "Sin valor.")
        return estado["parametros"][clave]

    def clientes(conn, corte):
        estado["consultas_corte"].append(corte)
        return estado["clientes"]

    monkeypatch.setattr(general, "valor", valor)
    monkeypatch.setattr(repo_mes, "periodo", lambda c, a, m, **k: estado["periodo"])
    monkeypatch.setattr(repo, "ultimo_dia_contable", lambda c, d, h: estado["corte"])
    monkeypatch.setattr(repo, "depositos_por_cliente", clientes)
    monkeypatch.setattr(
        repo, "saldo_no_cubiertos", lambda c, antes: estado["saldo_anterior"]
    )
    monkeypatch.setattr(repo, "asientos_por_clave", lambda c, p, n: estado["asientos"])
    monkeypatch.setattr(
        repo, "contribucion_pendiente", lambda c, d, h: estado["pendiente"]
    )
    return estado


@pytest.fixture
def client(conn, monkeypatch):
    monkeypatch.setattr(
        agencias,
        "contexto_usuario",
        lambda usuario: SimpleNamespace(
            alcance_global="ADMIN" in usuario.roles, acceso_todas_agencias=False
        ),
    )
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Cálculo
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("base", "tasa", "esperado"),
    [
        (Decimal("36001.50"), Decimal("0.6"), Decimal("18.00")),
        (Decimal(1000), Decimal("0.3"), Decimal("0.25")),
        # 0.125 sube al centavo (ROUND_HALF_UP), no al par
        (Decimal(500), Decimal("0.3"), Decimal("0.13")),
        (Decimal(0), Decimal("0.6"), Decimal("0.00")),
    ],
)
def test_prima_mensual_es_la_doceava_parte_redondeada(base, tasa, esperado):
    assert seguro_depositos.prima_mensual(base, tasa) == esperado


def test_claves_de_evento_del_mes():
    assert seguro_depositos.clave_prima(_MES) == "CON_PRIMA_SEGURO_DEPOSITOS:2026-06"
    assert (
        seguro_depositos.clave_no_cubiertos(_MES)
        == "CON_DEPOSITOS_NO_CUBIERTOS:2026-06"
    )


def test_calculo_del_mes(conn, datos):
    r = seguro_depositos.calcular(conn, _MES)

    assert r["fecha_corte"] == _CORTE
    assert r["base"] == Decimal("36000.50")
    assert r["clientes"] == 3
    assert r["cuentas"] == 4
    assert r["prima_fija"] == Decimal("18.00")  # 36000.50 x 0.6 / 1200
    assert r["prima_variable"] == Decimal("9.00")  # 36000.50 x 0.3 / 1200
    assert r["prima_total"] == Decimal("27.00")
    # Solo el cliente 1 supera la cobertura; el 2 queda justo en ella
    assert r["clientes_no_cubiertos"] == 1
    assert r["total_no_cubierto"] == Decimal("5000.00")
    assert r["saldo_no_cubierto_anterior"] == Decimal("3000.00")
    assert r["ajuste_no_cubierto"] == Decimal("2000.00")
    assert r["asiento_prima"] is None
    assert r["asiento_no_cubiertos"] is None
    # Saldos y parámetros a la fecha de corte (el último día contable)
    assert datos["consultas_corte"] == [_CORTE]
    assert set(datos["fechas_parametro"]) == {_CORTE}


def test_ajuste_negativo_cuando_bajan_los_no_cubiertos(conn, datos):
    datos["saldo_anterior"] = Decimal("8000.00")

    r = seguro_depositos.calcular(conn, _MES)

    assert r["ajuste_no_cubierto"] == Decimal("-3000.00")


def test_mes_sin_depositos(conn, datos):
    datos["clientes"] = []
    datos["saldo_anterior"] = Decimal(0)

    r = seguro_depositos.calcular(conn, _MES)

    assert r["base"] == 0
    assert r["prima_total"] == 0
    assert r["clientes"] == 0
    assert r["clientes_no_cubiertos"] == 0
    assert r["ajuste_no_cubierto"] == 0


def test_muestra_los_asientos_ya_registrados(conn, datos):
    asiento = {
        "clave": "CON_PRIMA_SEGURO_DEPOSITOS:2026-06",
        "id_asiento": 77,
        "numero_asiento": "ASI-77",
        "estado": "CONTABILIZADO",
    }
    datos["asientos"] = {asiento["clave"]: asiento}

    r = seguro_depositos.calcular(conn, _MES)

    assert r["asiento_prima"] == asiento
    assert r["asiento_no_cubiertos"] is None


def test_parametros_sin_valor_dan_409_con_las_claves(conn, datos):
    del datos["parametros"][seguro_depositos.PRIMA_VARIABLE]
    del datos["parametros"][seguro_depositos.COBERTURA]

    with pytest.raises(HTTPException) as error:
        seguro_depositos.calcular(conn, _MES)

    assert error.value.status_code == 409
    detalle = cast(dict, error.value.detail)
    assert detalle["code"] == "PARAMETRO_SIN_VALOR"
    assert detalle["bloqueos"] == [
        seguro_depositos.PRIMA_VARIABLE,
        seguro_depositos.COBERTURA,
    ]


def test_parametro_inexistente_o_inactivo_tambien_da_409(conn, monkeypatch):
    def valor(conn, clave, fecha, agencia=None):
        raise problema(404, "PARAMETRO_NO_ENCONTRADO", "No existe.")

    monkeypatch.setattr(general, "valor", valor)

    with pytest.raises(HTTPException) as error:
        seguro_depositos.parametros_vigentes(conn, _CORTE)

    assert _codigo(error) == "PARAMETRO_SIN_VALOR"
    assert cast(dict, error.value.detail)["bloqueos"] == list(
        seguro_depositos.PARAMETROS
    )


def test_parametro_con_otro_tipo_cuenta_como_sin_valor(conn, monkeypatch):
    monkeypatch.setattr(general, "valor", lambda c, clave, f, agencia=None: "0.6")

    with pytest.raises(HTTPException) as error:
        seguro_depositos.parametros_vigentes(conn, _CORTE)

    assert _codigo(error) == "PARAMETRO_SIN_VALOR"


def test_otro_error_del_parametro_no_se_oculta(conn, monkeypatch):
    def valor(conn, clave, fecha, agencia=None):
        raise problema(500, "ERROR_INTERNO", "Falla.")

    monkeypatch.setattr(general, "valor", valor)

    with pytest.raises(HTTPException) as error:
        seguro_depositos.parametros_vigentes(conn, _CORTE)

    assert error.value.status_code == 500


def test_mes_sin_dias_contables_da_409(conn, datos):
    datos["corte"] = None

    with pytest.raises(HTTPException) as error:
        seguro_depositos.calcular(conn, _MES)

    assert error.value.status_code == 409
    assert _codigo(error) == "MES_SIN_DIAS_CONTABLES"


def test_consultar_mes_inexistente_da_404(conn, datos):
    datos["periodo"] = None

    with pytest.raises(HTTPException) as error:
        seguro_depositos.consultar(conn, _MES)

    assert error.value.status_code == 404
    assert _codigo(error) == "PERIODO_NO_ENCONTRADO"


# ---------------------------------------------------------------------------
# Ruta
# ---------------------------------------------------------------------------


def test_get_devuelve_el_calculo_en_camel_case(client, datos):
    r = client.get(_URL)

    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["fechaCorte"] == "2026-06-30"
    assert cuerpo["base"] == 36000.5
    assert cuerpo["primaTotal"] == 27.0
    assert cuerpo["tasaPrimaFija"] == 0.6
    assert cuerpo["clientesNoCubiertos"] == 1
    assert cuerpo["ajusteNoCubierto"] == 2000.0
    assert cuerpo["asientoPrima"] is None


def test_get_sin_parametros_da_409_con_bloqueos(client, datos):
    datos["parametros"] = {}

    r = client.get(_URL)

    assert r.status_code == 409
    assert r.json()["code"] == "PARAMETRO_SIN_VALOR"
    assert r.json()["bloqueos"] == list(seguro_depositos.PARAMETROS)


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/contabilidad/periodos/1999/6/seguro-depositos",
        "/api/v1/contabilidad/periodos/2026/13/seguro-depositos",
    ],
)
def test_get_con_mes_fuera_de_rango_da_400(client, datos, url):
    r = client.get(url)

    assert r.status_code == 400
    assert r.json()["code"] == "DATOS_INVALIDOS"


def test_get_rechaza_parametros_de_consulta(client, datos):
    r = client.get(_URL + "?extra=1")

    assert r.status_code == 400


@pytest.mark.parametrize("rol", ["CAJERO", "OFICIAL_CREDITO"])
def test_get_exige_rol_contable(client, datos, rol):
    simular_sesion(app, usuario_con_roles(rol))

    r = client.get(_URL)

    assert r.status_code == 403


# ---------------------------------------------------------------------------
# Precondición del cierre mensual (criterio 4)
# ---------------------------------------------------------------------------


def test_la_precondicion_queda_registrada_una_sola_vez():
    codigos = [p.codigo for p in cierre_mensual.PASOS]

    assert codigos.count(seguro_depositos.PASO_CONTRIBUCION) == 1
    seguro_depositos.registrar()
    assert [p.codigo for p in cierre_mensual.PASOS] == codigos


def test_contribucion_pagada(conn, datos):
    r = seguro_depositos.PASO.verificar(conn, _MES)

    assert r.estado == "OK"


def test_contribucion_pagada_de_mas_no_bloquea(conn, datos):
    datos["pendiente"] = Decimal(-5)

    assert seguro_depositos.PASO.verificar(conn, _MES).estado == "OK"


def test_contribucion_pendiente_bloquea_el_cierre(conn, datos):
    datos["pendiente"] = Decimal("27.004")

    r = seguro_depositos.PASO.verificar(conn, _MES)

    assert r.estado == "FALLIDO"
    assert r.cantidad == 1
    assert r.detalle is not None and "27.00" in r.detalle


def test_sin_plantilla_de_la_prima_no_se_puede_verificar(conn, datos):
    datos["pendiente"] = None

    r = seguro_depositos.PASO.verificar(conn, _MES)

    assert r.estado == "NO_DISPONIBLE"
