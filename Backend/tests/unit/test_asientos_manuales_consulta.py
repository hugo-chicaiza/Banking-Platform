"""E4-04 (#383): CON-04 y CON-05 con los asientos manuales sin contabilizar.

La cabecera del borrador queda en 0/0 y sus líneas en AsientoManualLinea hasta que se
aprueba: CON-05 las devuelve en el detalle y CON-04 muestra sus totales. Sin BD: se
monkeypatchea el repositorio o se revisa el SQL armado.
"""

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.main import app
from app.modules.auth import agencias
from app.modules.contabilidad import repository, service, trazabilidad
from tests.sesion import simular_sesion, usuario_con_roles

_ASIENTOS = "/api/v1/contabilidad/asientos"
# #456: se prueba en test_trazabilidad_asiento.py
_TRAZABILIDAD = {
    "id_usuario_registro": 12,
    "nombre_usuario_registro": "Ana Mora",
    "fecha_hora_registro": datetime(2026, 11, 30, 9, 30),
    "id_usuario_aprobacion": None,
    "nombre_usuario_aprobacion": None,
    "fecha_hora_aprobacion": None,
    "documento_soporte": None,
}


def _asiento(**cambios):
    fila = {
        "id_asiento_contable": 7,
        "numero_asiento": "B12",
        "fecha_asiento": date(2026, 11, 30),
        "id_tipo_asiento": 41,
        "origen": "MANUAL",
        "concepto": "Provisión de vacaciones",
        "total_debito": Decimal("150.25"),
        "total_credito": Decimal("100.00"),
        "estado": "BORRADOR",
        "id_asiento_reversion": None,
        "id_agencia": "001",
    }
    return {**fila, **cambios}


def _linea(**cambios):
    fila = {
        "id_movimiento_contable": 501,
        "id_cuenta_contable": 931,
        "codigo_cuenta": "45010505",
        "tipo_movimiento": "DEBITO",
        "monto": Decimal("150.25"),
        "id_transaccion": None,
        "id_agencia": "001",
    }
    return {**fila, **cambios}


def _no_llega(*args, **kwargs):
    raise AssertionError("no debe consultarse")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        agencias,
        "contexto_usuario",
        lambda usuario: SimpleNamespace(
            alcance_global="ADMIN" in usuario.roles, acceso_todas_agencias=False
        ),
    )
    monkeypatch.setattr(trazabilidad, "consultar", lambda conn, asiento: _TRAZABILIDAD)
    app.dependency_overrides[cooperativa] = lambda: MagicMock()
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# CON-05 · detalle
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("estado", ["BORRADOR", "PENDIENTE_APROBACION", "ANULADO"])
@pytest.mark.parametrize("rol", ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"])
def test_con05_manual_sin_contabilizar_trae_las_lineas_del_borrador(
    client, monkeypatch, estado, rol
):
    simular_sesion(app, usuario_con_roles(rol))
    monkeypatch.setattr(
        repository, "obtener_asiento", lambda c, i: _asiento(estado=estado)
    )
    monkeypatch.setattr(
        repository,
        "lineas_borrador_manual",
        lambda c, i: [
            _linea(glosa="Vacaciones de caja"),
            _linea(
                id_movimiento_contable=502,
                id_cuenta_contable=1213,
                codigo_cuenta="25010505",
                tipo_movimiento="CREDITO",
                monto=Decimal("100.00"),
            ),
        ],
    )
    monkeypatch.setattr(repository, "movimientos_asiento", _no_llega)

    r = client.get(f"{_ASIENTOS}/7")

    assert r.status_code == 200
    cuerpo = r.json()
    assert (cuerpo["estado"], cuerpo["numeroAsiento"]) == (estado, "B12")
    # Totales de las líneas del borrador, aunque todavía no cuadren
    assert (cuerpo["totalDebito"], cuerpo["totalCredito"]) == (150.25, 100.0)
    assert cuerpo["detalle"] == [
        {
            "idMovimientoContable": 501,
            "idCuentaContable": 931,
            "codigoCuenta": "45010505",
            "tipoMovimiento": "DEBITO",
            "monto": 150.25,
            "idTransaccion": None,
            "idAgencia": "001",
            "glosa": "Vacaciones de caja",
        },
        {
            "idMovimientoContable": 502,
            "idCuentaContable": 1213,
            "codigoCuenta": "25010505",
            "tipoMovimiento": "CREDITO",
            "monto": 100.0,
            "idTransaccion": None,
            "idAgencia": "001",
            "glosa": None,
        },
    ]


@pytest.mark.parametrize(
    "asiento",
    [
        _asiento(estado="CONTABILIZADO"),
        _asiento(estado="REVERSADO"),
        _asiento(origen="CAJA", estado="BORRADOR"),  # borrador transitorio del motor
        _asiento(origen="CAJA", estado="CONTABILIZADO"),
    ],
    ids=["manual-contabilizado", "manual-reversado", "motor-borrador", "operacion"],
)
def test_con05_lo_demas_trae_los_movimientos_contables(client, monkeypatch, asiento):
    monkeypatch.setattr(repository, "obtener_asiento", lambda c, i: asiento)
    monkeypatch.setattr(repository, "lineas_borrador_manual", _no_llega)
    monkeypatch.setattr(
        repository, "movimientos_asiento", lambda c, i: [_linea(id_transaccion=9)]
    )

    r = client.get(f"{_ASIENTOS}/7")

    assert r.status_code == 200
    assert r.json()["detalle"][0]["idTransaccion"] == 9


def test_con05_contabilizado_trae_la_glosa_de_cada_movimiento(client, monkeypatch):
    monkeypatch.setattr(
        repository, "obtener_asiento", lambda c, i: _asiento(estado="CONTABILIZADO")
    )
    monkeypatch.setattr(
        repository,
        "movimientos_asiento",
        lambda c, i: [_linea(), _linea(id_movimiento_contable=502)],
    )
    monkeypatch.setattr(repository, "glosas_asiento", lambda c, i: {502: "Ajuste"})

    detalle = client.get(f"{_ASIENTOS}/7").json()["detalle"]

    assert [linea["glosa"] for linea in detalle] == [None, "Ajuste"]


def test_con05_borrador_sin_lineas(client, monkeypatch):
    monkeypatch.setattr(
        repository,
        "obtener_asiento",
        lambda c, i: _asiento(total_debito=Decimal(0), total_credito=Decimal(0)),
    )
    monkeypatch.setattr(repository, "lineas_borrador_manual", lambda c, i: [])
    monkeypatch.setattr(repository, "movimientos_asiento", _no_llega)

    r = client.get(f"{_ASIENTOS}/7")

    assert r.status_code == 200
    assert r.json()["detalle"] == []
    assert r.json()["totalDebito"] == 0


def test_con05_borrador_de_otra_agencia_sigue_el_alcance(client, monkeypatch):
    simular_sesion(app, usuario_con_roles("SUPERVISOR"))
    monkeypatch.setattr(
        repository, "obtener_asiento", lambda c, i: _asiento(id_agencia="002")
    )
    monkeypatch.setattr(repository, "lineas_borrador_manual", lambda c, i: [])

    r = client.get(f"{_ASIENTOS}/7")

    assert r.status_code == 403
    assert r.json()["code"] == "AGENCIA_OPERATIVA_REQUERIDA"


@pytest.mark.parametrize(
    ("origen", "estado", "esperado"),
    [
        ("MANUAL", "BORRADOR", True),
        ("MANUAL", "PENDIENTE_APROBACION", True),
        ("MANUAL", "ANULADO", True),
        ("MANUAL", "CONTABILIZADO", False),
        ("MANUAL", "REVERSADO", False),
        ("CAJA", "BORRADOR", False),
        ("BOVEDA", "ANULADO", False),
    ],
)
def test_regla_de_lineas_de_borrador(origen, estado, esperado):
    assert service.lineas_de_borrador({"origen": origen, "estado": estado}) is esperado


def test_edicion_responde_con_las_lineas_del_borrador(monkeypatch):
    # PUT y anulación responden con CON-05: el borrador ya trae sus líneas
    monkeypatch.setattr(repository, "obtener_asiento", lambda c, i: _asiento())
    monkeypatch.setattr(repository, "lineas_borrador_manual", lambda c, i: [_linea()])
    monkeypatch.setattr(repository, "movimientos_asiento", _no_llega)

    respuesta = service.obtener_asiento(MagicMock(), 7)

    assert respuesta["detalle"] == [_linea()]


# ---------------------------------------------------------------------------
# CON-04 · listado con totales del borrador
# ---------------------------------------------------------------------------


def test_con04_publica_los_totales_del_borrador(client, monkeypatch):
    monkeypatch.setattr(
        repository,
        "listar_asientos",
        lambda *a: (
            [_asiento(), _asiento(id_asiento_contable=8, origen="CAJA")],
            {
                "total": 2,
                "cantidad": 2,
                "total_debito_periodo": Decimal("300.25"),
                "total_credito_periodo": Decimal("250.00"),
            },
        ),
    )

    r = client.get(_ASIENTOS, params={"fecha": "2026-11-04"})

    assert r.status_code == 200
    primero = r.json()["items"][0]
    assert (primero["totalDebito"], primero["totalCredito"]) == (150.25, 100.0)
    assert primero["detalle"] == []


def _consulta_del_listado(campo="fechaAsiento", direccion="desc"):
    conn = Mock(spec=Connection)
    conn.execute.return_value.mappings.return_value.one.return_value = {}
    conn.execute.return_value.mappings.return_value.all.return_value = []
    repository.listar_asientos(
        conn,
        {"origen": None, "id_agencia": None, "estado": "BORRADOR"},
        1,
        20,
        campo,
        direccion,
    )
    conteo, consulta = (
        " ".join(str(c.args[0]).split()) for c in conn.execute.call_args_list
    )
    return conteo, consulta


def test_con04_suma_las_lineas_solo_de_manuales_sin_contabilizar():
    _, consulta = _consulta_del_listado()

    assert "OUTER APPLY" in consulta
    assert "FROM Contabilidad.AsientoManualLinea l" in consulta
    assert (
        "AND a.Origen = 'MANUAL' AND a.Estado NOT IN ('CONTABILIZADO', 'REVERSADO')"
        in consulta
    )
    assert "COALESCE(b.BorradorDebito, TotalDebito) AS total_debito" in consulta
    assert "COALESCE(b.BorradorCredito, TotalCredito) AS total_credito" in consulta
    assert "Estado = :estado" in consulta


def test_con04_el_resumen_usa_los_totales_del_borrador():
    # #452: los totales del periodo suman lo que muestra la lista, así que el resumen
    # lleva el mismo OUTER APPLY que la página (antes era un COUNT sobre la cabecera)
    resumen, _ = _consulta_del_listado()

    assert resumen.startswith("SELECT COUNT(*) AS total,")
    assert "FROM Contabilidad.AsientoManualLinea l" in resumen
    assert "a.Estado = :estado" in resumen


def test_con04_ordena_por_el_total_que_se_muestra():
    _, consulta = _consulta_del_listado("totalDebito", "asc")

    assert "ORDER BY total_debito ASC, IdAsientoContable DESC" in consulta


def test_con05_lee_la_cabecera_con_los_totales_del_borrador():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.first.return_value = None

    assert repository.obtener_asiento(conn, 7) is None
    consulta = " ".join(str(conn.execute.call_args.args[0]).split())
    assert "OUTER APPLY" in consulta
    assert consulta.endswith("WHERE IdAsientoContable = :id")


def test_repositorio_lineas_del_borrador_con_la_forma_de_movimientos():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.all.return_value = [_linea()]

    assert repository.lineas_borrador_manual(conn, 7) == [_linea()]
    consulta = " ".join(str(conn.execute.call_args.args[0]).split())
    assert "l.IdAsientoManualLinea AS id_movimiento_contable" in consulta
    assert "CAST(NULL AS bigint) AS id_transaccion" in consulta
    assert "a.IdAgencia AS id_agencia" in consulta
    assert consulta.endswith("ORDER BY l.Orden")
    assert conn.execute.call_args.args[1] == {"id": 7}


# ---------------------------------------------------------------------------
# Contrato: descripciones que cambian
# ---------------------------------------------------------------------------


def test_contrato_describe_el_detalle_y_los_totales_del_borrador():
    openapi = app.openapi()
    con05 = openapi["paths"][f"{_ASIENTOS}/{{idAsiento}}"]["get"]["description"]
    con04 = openapi["paths"][_ASIENTOS]["get"]["description"]
    esquemas = openapi["components"]["schemas"]

    assert "líneas del borrador" in con05
    assert "idTransaccion en null" in con05
    assert "totales de sus líneas de borrador" in con04
    assert "AsientoManualLinea" in esquemas["MovimientoAsiento"]["description"]
    assert "0/0" in esquemas["Asiento"]["description"]
