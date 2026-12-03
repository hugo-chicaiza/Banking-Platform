"""E4-09 (#506): Seguro de Depósitos.

Cálculo del mes, consulta GET, precondición del cierre mensual y paso del cierre diario
(asientos del último día contable). Sin base de datos: se simulan el repositorio, los
parámetros E0-09, el resolutor de cuentas por producto y el motor de asientos.
"""

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.api.errors import problema
from app.core.database.db import cooperativa
from app.main import app
from app.modules.auth import agencias
from app.modules.contabilidad import (
    cierre_diario,
    cierre_mensual,
    cuentas_producto,
    seguro_depositos,
)
from app.modules.contabilidad import cierre_mensual_repository as repo_mes
from app.modules.contabilidad import repository as repo_contable
from app.modules.contabilidad import seguro_depositos_repository as repo
from app.modules.contabilidad.asientos import ErrorContable
from app.modules.parametros import general
from tests.sesion import simular_sesion, usuario_con_roles

_URL = "/api/v1/contabilidad/periodos/2026/6/seguro-depositos"
_MES = cierre_mensual.Mes(2026, 6)
_CORTE = date(2026, 6, 30)
_DIA = cierre_diario.Dia(630, _CORTE)
_AHORA = datetime(2026, 7, 1, 8, 0)
_NO_CUBIERTO, _CONTRA = 1123, 311


def _codigo(error: pytest.ExceptionInfo) -> str:
    assert isinstance(error.value, HTTPException)
    return cast(dict[str, str], error.value.detail)["code"]


def _bloqueos(error: pytest.ExceptionInfo) -> list[str]:
    assert isinstance(error.value, HTTPException)
    return cast(dict[str, Any], error.value.detail)["bloqueos"]


def _cuenta(id_cuenta: int, cliente: int, sub: int, saldo: str) -> dict[str, Any]:
    return {
        "id_cuenta": id_cuenta,
        "id_cliente": cliente,
        "id_subproducto": sub,
        "saldo": Decimal(saldo),
    }


@pytest.fixture
def conn():
    conexion = MagicMock()
    conexion.begin.return_value.__enter__.return_value = None
    conexion.begin.return_value.__exit__.return_value = False
    return conexion


@pytest.fixture
def datos(monkeypatch):
    """Junio de 2026 con tres clientes; cada prueba cambia lo que necesita.

    El cliente 1 tiene 12 000 en ahorro (subproducto 37) y 8 000 a plazo (38): 5 000 sobre
    la cobertura. El 2 queda justo en la cobertura y el 3 muy por debajo.
    """
    estado: dict = {
        "periodo": {"estado": "ABIERTO", "fecha_cierre": None},
        "corte": _CORTE,
        "parametros": {
            seguro_depositos.PRIMA_FIJA: Decimal("0.6"),
            seguro_depositos.PRIMA_VARIABLE: Decimal("0.3"),
            seguro_depositos.COBERTURA: Decimal(15000),
        },
        "cuentas": [
            _cuenta(10, 1, 37, "12000.00"),
            _cuenta(11, 1, 38, "8000.00"),
            _cuenta(20, 2, 37, "15000.00"),
            _cuenta(30, 3, 38, "1000.50"),
        ],
        "parejas": {37: (_NO_CUBIERTO, _CONTRA), 38: (_NO_CUBIERTO, _CONTRA)},
        "anteriores": {_NO_CUBIERTO: Decimal("3000.00")},
        "asientos": {},
        "movimientos": [],
        "plantillas": {
            seguro_depositos.PLANTILLA_PRIMA,
            seguro_depositos.PLANTILLA_ALTA,
            seguro_depositos.PLANTILLA_BAJA,
        },
        "fechas_parametro": [],
        "consultas_corte": [],
    }

    def valor(conn, clave, fecha, agencia=None):
        estado["fechas_parametro"].append(fecha)
        if clave not in estado["parametros"]:
            raise problema(404, "VALOR_NO_DISPONIBLE", "Sin valor.")
        return estado["parametros"][clave]

    def cuentas(conn, corte):
        estado["consultas_corte"].append(corte)
        return estado["cuentas"]

    def cuenta_contable(conn, sub, rol, fecha):
        if sub not in estado["parejas"]:
            raise problema(422, "ROL_SIN_CUENTA", "Sin cuenta.")
        cuenta, contra = estado["parejas"][sub]
        return cuenta if rol == seguro_depositos.ROL_NO_CUBIERTO else contra

    def plantilla(conn, codigo, fecha):
        return {"Estado": True} if codigo in estado["plantillas"] else None

    monkeypatch.setattr(general, "valor", valor)
    monkeypatch.setattr(repo_mes, "periodo", lambda c, a, m, **k: estado["periodo"])
    monkeypatch.setattr(repo, "ultimo_dia_contable", lambda c, d, h: estado["corte"])
    monkeypatch.setattr(repo, "depositos_por_cuenta", cuentas)
    monkeypatch.setattr(repo, "subproductos_sujetos", lambda c: [37, 38, 39])
    monkeypatch.setattr(cuentas_producto, "cuenta_contable", cuenta_contable)
    monkeypatch.setattr(
        repo, "saldos_no_cubiertos", lambda c, antes: estado["anteriores"]
    )
    monkeypatch.setattr(repo, "asientos_del_mes", lambda c, p, n: estado["asientos"])
    monkeypatch.setattr(
        repo, "movimientos_contribucion", lambda c, h: estado["movimientos"]
    )
    monkeypatch.setattr(repo, "agencia_matriz", lambda c: "001")
    monkeypatch.setattr(repo_contable, "obtener_plantilla", plantilla)
    monkeypatch.setattr(seguro_depositos, "ahora_ecuador", lambda: _AHORA)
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


@pytest.mark.parametrize(
    ("total", "saldos", "esperado"),
    [
        ("5000.00", ["12000", "8000"], ["3000.00", "2000.00"]),
        # 100 / 3: el centavo que sobra va a la cuenta de mayor saldo
        ("100.00", ["10", "10", "20"], ["25.00", "25.00", "50.00"]),
        # Empate de saldos: el centavo va a la primera cuenta
        ("0.10", ["1", "1", "1"], ["0.04", "0.03", "0.03"]),
        ("0.00", ["5", "5"], ["0.00", "0.00"]),
    ],
)
def test_repartir_conserva_el_total(total, saldos, esperado):
    partes = seguro_depositos.repartir(Decimal(total), [Decimal(s) for s in saldos])

    assert partes == [Decimal(e) for e in esperado]
    assert sum(partes) == Decimal(total)


def test_claves_de_evento_del_mes():
    assert seguro_depositos.clave_prima(_MES) == "CON_PRIMA_SEGURO_DEPOSITOS:2026-06"
    assert (
        seguro_depositos.clave_no_cubiertos(_MES, 1123, 311)
        == "CON_DEPOSITOS_NO_CUBIERTOS:2026-06:1123-311"
    )
    assert seguro_depositos.clave_no_cubiertos(_MES, 1123, 311).startswith(
        seguro_depositos.prefijo_no_cubiertos(_MES)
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
    (grupo,) = r["no_cubiertos_por_cuenta"]
    assert grupo["id_cuenta_no_cubierto"] == _NO_CUBIERTO
    assert grupo["id_cuenta_contra"] == _CONTRA
    assert grupo["ajuste"] == Decimal("2000.00")
    assert grupo["asiento"] is None
    assert r["asiento_prima"] is None
    # Saldos y parámetros a la fecha de corte (el último día contable)
    assert datos["consultas_corte"] == [_CORTE]
    assert set(datos["fechas_parametro"]) == {_CORTE}


def test_no_cubiertos_por_cuenta_cuando_los_subproductos_difieren(conn, datos):
    # El depósito a plazo (38) tiene su propia pareja de cuentas
    datos["parejas"][38] = (1124, 312)

    r = seguro_depositos.calcular(conn, _MES)

    grupos = {g["id_cuenta_no_cubierto"]: g for g in r["no_cubiertos_por_cuenta"]}
    # Los 5 000 del cliente 1 se reparten como sus saldos: 12 000 y 8 000
    assert grupos[1123]["total"] == Decimal("3000.00")
    assert grupos[1123]["ajuste"] == Decimal("0.00")
    assert grupos[1124]["total"] == Decimal("2000.00")
    assert grupos[1124]["id_cuenta_contra"] == 312
    assert grupos[1124]["ajuste"] == Decimal("2000.00")
    assert r["ajuste_no_cubierto"] == Decimal("2000.00")


def test_cuenta_con_saldo_anterior_y_sin_depositos_baja_a_cero(conn, datos):
    datos["parejas"][39] = (1125, 313)
    datos["anteriores"][1125] = Decimal("500.00")

    r = seguro_depositos.calcular(conn, _MES)

    grupos = {g["id_cuenta_no_cubierto"]: g for g in r["no_cubiertos_por_cuenta"]}
    assert grupos[1125]["total"] == 0
    assert grupos[1125]["id_cuenta_contra"] == 313
    assert grupos[1125]["ajuste"] == Decimal("-500.00")


def test_cuenta_con_saldo_y_sin_contrapartida_da_409(conn, datos):
    datos["anteriores"][9999] = Decimal("500.00")

    with pytest.raises(HTTPException) as error:
        seguro_depositos.calcular(conn, _MES)

    assert _codigo(error) == "NO_CUBIERTOS_SIN_CUENTA"
    assert _bloqueos(error) == ["cuenta 9999"]


def test_subproducto_con_depositos_sin_cuentas_da_409(conn, datos):
    del datos["parejas"][38]

    with pytest.raises(HTTPException) as error:
        seguro_depositos.calcular(conn, _MES)

    assert error.value.status_code == 409
    assert _codigo(error) == "NO_CUBIERTOS_SIN_CUENTA"
    assert _bloqueos(error) == ["subproducto 38"]


def test_ajuste_negativo_cuando_bajan_los_no_cubiertos(conn, datos):
    datos["anteriores"] = {_NO_CUBIERTO: Decimal("8000.00")}

    r = seguro_depositos.calcular(conn, _MES)

    assert r["ajuste_no_cubierto"] == Decimal("-3000.00")


def test_mes_sin_depositos(conn, datos):
    datos["cuentas"] = []
    datos["anteriores"] = {}

    r = seguro_depositos.calcular(conn, _MES)

    assert r["base"] == 0
    assert r["prima_total"] == 0
    assert r["clientes"] == 0
    assert r["clientes_no_cubiertos"] == 0
    assert r["ajuste_no_cubierto"] == 0
    assert r["no_cubiertos_por_cuenta"] == []


def test_muestra_los_asientos_ya_registrados(conn, datos):
    prima = {"clave": "CON_PRIMA_SEGURO_DEPOSITOS:2026-06", "id_asiento": 77}
    ajuste = {"clave": "CON_DEPOSITOS_NO_CUBIERTOS:2026-06:1123-311", "id_asiento": 78}
    datos["asientos"] = {prima["clave"]: prima, ajuste["clave"]: ajuste}

    r = seguro_depositos.calcular(conn, _MES)

    assert r["asiento_prima"] == prima
    assert r["no_cubiertos_por_cuenta"][0]["asiento"] == ajuste


def test_parametros_sin_valor_dan_409_con_las_claves(conn, datos):
    del datos["parametros"][seguro_depositos.PRIMA_VARIABLE]
    del datos["parametros"][seguro_depositos.COBERTURA]

    with pytest.raises(HTTPException) as error:
        seguro_depositos.calcular(conn, _MES)

    assert error.value.status_code == 409
    assert _codigo(error) == "PARAMETRO_SIN_VALOR"
    assert _bloqueos(error) == [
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
    assert _bloqueos(error) == list(seguro_depositos.PARAMETROS)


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
    assert cuerpo["noCubiertosPorCuenta"] == [
        {
            "idCuentaNoCubierto": _NO_CUBIERTO,
            "idCuentaContra": _CONTRA,
            "total": 5000.0,
            "saldoAnterior": 3000.0,
            "ajuste": 2000.0,
            "asiento": None,
        }
    ]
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


def _mov(fecha: date, tipo: str, monto: str) -> dict[str, Any]:
    return {"fecha": fecha, "tipo": tipo, "monto": Decimal(monto)}


_PRIMA_NOV = _mov(date(2026, 11, 30), "CREDITO", "100.00")
_PAGO_NOV = _mov(date(2026, 12, 10), "DEBITO", "100.00")
_PRIMA_DIC = _mov(date(2026, 12, 31), "CREDITO", "110.00")
_DICIEMBRE = cierre_mensual.Mes(2026, 12)


def test_diciembre_pasa_si_noviembre_se_pago(conn, datos):
    """25059015 queda en 110 (solo la prima de diciembre, que se paga en enero)."""
    datos["movimientos"] = [_PRIMA_NOV, _PAGO_NOV, _PRIMA_DIC]

    r = seguro_depositos.PASO.verificar(conn, _DICIEMBRE)

    assert r.estado == "OK"


def test_diciembre_bloquea_si_noviembre_no_se_pago(conn, datos):
    """25059015 queda en 210: los 100 de noviembre siguen pendientes."""
    datos["movimientos"] = [_PRIMA_NOV, _PRIMA_DIC]

    r = seguro_depositos.PASO.verificar(conn, _DICIEMBRE)

    assert r.estado == "FALLIDO"
    assert r.cantidad == 1
    assert "100.00" in r.detalle


@pytest.mark.parametrize(
    ("movimientos", "esperado"),
    [
        ([_PRIMA_NOV, _PAGO_NOV, _PRIMA_DIC], "0.00"),
        ([_PRIMA_NOV, _PRIMA_DIC], "100.00"),
        # Pago parcial de noviembre
        (
            [_PRIMA_NOV, _mov(date(2026, 12, 10), "DEBITO", "60.00"), _PRIMA_DIC],
            "40.00",
        ),
        # Noviembre se pagó en noviembre mismo: igual cuenta
        ([_PRIMA_NOV, _mov(date(2026, 11, 30), "DEBITO", "100.00")], "0.00"),
        # Meses anteriores acumulados: octubre pagado, noviembre no
        (
            [
                _mov(date(2026, 10, 31), "CREDITO", "90.00"),
                _mov(date(2026, 11, 10), "DEBITO", "90.00"),
                _PRIMA_NOV,
                _PRIMA_DIC,
            ],
            "100.00",
        ),
    ],
)
def test_pendiente_contribucion(movimientos, esperado):
    pendiente = seguro_depositos.pendiente_contribucion(movimientos, _DICIEMBRE.desde)

    assert pendiente == Decimal(esperado)


def test_la_precondicion_queda_registrada_una_sola_vez():
    codigos = [p.codigo for p in cierre_mensual.PASOS]
    diarios = [p.codigo for p in cierre_diario.PASOS]

    assert codigos.count(seguro_depositos.PASO_CONTRIBUCION) == 1
    assert diarios.count(seguro_depositos.PASO_DIARIO) == 1
    seguro_depositos.registrar()
    assert [p.codigo for p in cierre_mensual.PASOS] == codigos
    assert [p.codigo for p in cierre_diario.PASOS] == diarios


def test_contribucion_pagada_de_mas_no_bloquea(conn, datos):
    datos["movimientos"] = [_PRIMA_NOV, _mov(date(2026, 12, 10), "DEBITO", "150")]

    assert seguro_depositos.PASO.verificar(conn, _DICIEMBRE).estado == "OK"


def test_sin_plantilla_de_la_prima_no_se_puede_verificar(conn, datos):
    datos["movimientos"] = None

    r = seguro_depositos.PASO.verificar(conn, _MES)

    assert r.estado == "NO_DISPONIBLE"


# ---------------------------------------------------------------------------
# Paso del cierre diario: vista previa
# ---------------------------------------------------------------------------


def test_otro_dia_del_mes_no_hace_nada(conn, datos):
    r = seguro_depositos.PASO_DIA.verificar(
        conn, cierre_diario.Dia(629, date(2026, 6, 29))
    )

    assert (r.estado, r.cantidad) == ("OK", 0)
    assert datos["fechas_parametro"] == []  # ni siquiera lee los parámetros


def test_ultimo_dia_sin_parametros_bloquea_el_cierre_del_dia(conn, datos):
    datos["parametros"] = {}

    r = seguro_depositos.PASO_DIA.verificar(conn, _DIA)

    assert r.estado == "FALLIDO"
    assert r.cantidad == 3
    for clave in seguro_depositos.PARAMETROS:
        assert clave in r.detalle


def test_ultimo_dia_sin_cuentas_de_no_cubiertos_bloquea(conn, datos):
    del datos["parejas"][38]

    r = seguro_depositos.PASO_DIA.verificar(conn, _DIA)

    assert r.estado == "FALLIDO"
    assert "subproducto 38" in r.detalle


def test_ultimo_dia_sin_plantilla_bloquea(conn, datos):
    datos["plantillas"].discard(seguro_depositos.PLANTILLA_ALTA)

    r = seguro_depositos.PASO_DIA.verificar(conn, _DIA)

    assert r.estado == "FALLIDO"
    assert seguro_depositos.PLANTILLA_ALTA in r.detalle


def test_ultimo_dia_sin_cambios_no_exige_las_plantillas_de_ajuste(conn, datos):
    datos["anteriores"] = {_NO_CUBIERTO: Decimal("5000.00")}
    datos["plantillas"] = {seguro_depositos.PLANTILLA_PRIMA}

    r = seguro_depositos.PASO_DIA.verificar(conn, _DIA)

    assert (r.estado, r.cantidad) == ("OK", 1)


def test_ultimo_dia_con_todo_muestra_lo_que_registrara(conn, datos):
    r = seguro_depositos.PASO_DIA.verificar(conn, _DIA)

    assert r.estado == "OK"
    assert r.cantidad == 2  # la prima y un ajuste de no cubiertos
    assert "27.00" in r.detalle
    assert "2000.00" in r.detalle


def test_la_vista_previa_no_oculta_errores_inesperados(conn, datos, monkeypatch):
    def falla(conn, corte):
        raise problema(500, "ERROR_INTERNO", "Falla.")

    monkeypatch.setattr(repo, "depositos_por_cuenta", falla)

    with pytest.raises(HTTPException):
        seguro_depositos.PASO_DIA.verificar(conn, _DIA)


# ---------------------------------------------------------------------------
# Paso del cierre diario: asientos
# ---------------------------------------------------------------------------


@pytest.fixture
def motor(monkeypatch):
    """generar_asiento falso: guarda las operaciones y devuelve ids correlativos."""
    estado: dict = {"operaciones": [], "error": None}

    def generar(conn, operacion):
        if estado["error"] is not None:
            raise estado["error"]
        estado["operaciones"].append(operacion)
        return 500 + len(estado["operaciones"])

    monkeypatch.setattr(seguro_depositos, "generar_asiento", generar)
    return estado


def _contexto():
    return cierre_diario.ContextoCierre(usuario_con_roles("CONTADOR"), 42, "10.0.0.1")


def _eventos(conn) -> list[dict[str, Any]]:
    return [
        args[1]
        for args, _ in conn.execute.call_args_list
        if "INSERT Auditoria.EventoPendiente" in str(args[0])
    ]


def test_registra_la_prima_y_el_ajuste_con_la_fecha_del_dia(conn, datos, motor):
    seguro_depositos.PASO_DIA.aplicar(conn, _DIA, _contexto())  # type: ignore[misc]

    prima, ajuste = motor["operaciones"]
    assert prima.codigo_plantilla == seguro_depositos.PLANTILLA_PRIMA
    assert prima.clave_evento == "CON_PRIMA_SEGURO_DEPOSITOS:2026-06"
    assert prima.id_fecha_contable == _DIA.id_fecha_contable
    assert prima.id_agencia == "001"
    assert prima.id_usuario == 42
    assert prima.fecha_hora == _AHORA
    assert prima.importes == {
        "PRIMA_FIJA": Decimal("18.00"),
        "PRIMA_VARIABLE": Decimal("9.00"),
    }
    assert ajuste.codigo_plantilla == seguro_depositos.PLANTILLA_ALTA
    assert ajuste.clave_evento == "CON_DEPOSITOS_NO_CUBIERTOS:2026-06:1123-311"
    assert ajuste.id_fecha_contable == _DIA.id_fecha_contable
    assert ajuste.importes == {"DIFERENCIA": Decimal("2000.00")}
    assert ajuste.cuentas_por_rol == {
        ("PRODUCTO", "DEPOSITO_NO_CUBIERTO"): _NO_CUBIERTO,
        ("PRODUCTO", "CONTRA_DEPOSITO_NO_CUBIERTO"): _CONTRA,
    }
    # El evento queda en la bandeja, dentro de la transacción del cierre
    (evento,) = _eventos(conn)
    assert evento["codigo"] == seguro_depositos.EVENTO_PRIMA
    assert '"idObjetivo":"501,502"' in evento["contenido"].replace(" ", "")


def test_baja_de_no_cubiertos_usa_la_plantilla_de_baja(conn, datos, motor):
    datos["anteriores"] = {_NO_CUBIERTO: Decimal("8000.00")}

    seguro_depositos.PASO_DIA.aplicar(conn, _DIA, _contexto())  # type: ignore[misc]

    _, ajuste = motor["operaciones"]
    assert ajuste.codigo_plantilla == seguro_depositos.PLANTILLA_BAJA
    assert ajuste.importes == {"DIFERENCIA": Decimal("3000.00")}


def test_un_asiento_por_pareja_de_cuentas(conn, datos, motor):
    datos["parejas"][38] = (1124, 312)
    datos["anteriores"] = {}

    seguro_depositos.PASO_DIA.aplicar(conn, _DIA, _contexto())  # type: ignore[misc]

    ajustes = {
        op.clave_evento: op.importes["DIFERENCIA"] for op in motor["operaciones"][1:]
    }
    assert ajustes == {
        "CON_DEPOSITOS_NO_CUBIERTOS:2026-06:1123-311": Decimal("3000.00"),
        "CON_DEPOSITOS_NO_CUBIERTOS:2026-06:1124-312": Decimal("2000.00"),
    }


def test_sin_ajuste_solo_registra_la_prima(conn, datos, motor):
    datos["anteriores"] = {_NO_CUBIERTO: Decimal("5000.00")}

    seguro_depositos.PASO_DIA.aplicar(conn, _DIA, _contexto())  # type: ignore[misc]

    (prima,) = motor["operaciones"]
    assert prima.codigo_plantilla == seguro_depositos.PLANTILLA_PRIMA


def test_sin_depositos_ni_ajustes_no_registra_nada(conn, datos, motor):
    datos["cuentas"] = []
    datos["anteriores"] = {}

    seguro_depositos.PASO_DIA.aplicar(conn, _DIA, _contexto())  # type: ignore[misc]

    assert motor["operaciones"] == []
    assert _eventos(conn) == []


def test_otro_dia_no_registra_nada(conn, datos, motor):
    dia = cierre_diario.Dia(629, date(2026, 6, 29))

    seguro_depositos.PASO_DIA.aplicar(conn, dia, _contexto())  # type: ignore[misc]

    assert motor["operaciones"] == []


def test_sin_agencia_matriz_no_se_registra(conn, datos, motor, monkeypatch):
    monkeypatch.setattr(repo, "agencia_matriz", lambda c: None)

    with pytest.raises(HTTPException) as error:
        seguro_depositos.PASO_DIA.aplicar(conn, _DIA, _contexto())  # type: ignore[misc]

    assert _codigo(error) == "AGENCIA_MATRIZ_REQUERIDA"
    assert motor["operaciones"] == []


def test_el_rechazo_del_motor_detiene_el_cierre(conn, datos, motor):
    motor["error"] = ErrorContable("La cuenta debe ser un auxiliar activo.")

    with pytest.raises(HTTPException) as error:
        seguro_depositos.PASO_DIA.aplicar(conn, _DIA, _contexto())  # type: ignore[misc]

    assert error.value.status_code == 409
    assert _codigo(error) == "SEGURO_DEPOSITOS_RECHAZADO"
    assert _eventos(conn) == []
