"""Pruebas unitarias de los reportes contables CON-01 y CON-02 (E8-05)."""

from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.main import app
from app.modules.reportes import contables, service
from app.modules.reportes import repository as repo
from tests.sesion import USUARIO, simular_sesion

_FILAS_DEF: list[dict[str, Any]] = [
    {
        "Codigo": "CON-01",
        "Nombre": "Balance de comprobación",
        "Modulo": "contabilidad",
        "Roles": "CONTADOR,AUDITOR,ADMIN,SUPERVISOR",
        "RangoMaximoDias": 366,
        "FilasMaximas": 50000,
        "Formatos": "CSV,PDF",
        "Estado": "A",
    },
    {
        "Codigo": "CON-02",
        "Nombre": "Conciliación de efectivo y asientos",
        "Modulo": "contabilidad",
        "Roles": "CONTADOR,AUDITOR,ADMIN,SUPERVISOR",
        "RangoMaximoDias": 366,
        "FilasMaximas": 50000,
        "Formatos": "CSV,PDF",
        "Estado": "A",
    },
]


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)

    def mappings(self) -> "_FakeResult":
        return self

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _FakeCoopConn:
    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        if "FROM Reportes.Definicion" in sql and "WHERE Codigo = :codigo" in sql:
            codigo = (params or {}).get("codigo")
            return _FakeResult([f for f in _FILAS_DEF if f["Codigo"] == codigo])
        if "FROM Reportes.Definicion" in sql:
            return _FakeResult(list(_FILAS_DEF))
        return _FakeResult([])


class _FakeRepConn:
    def __init__(
        self,
        *,
        balance_rows: list[dict[str, Any]] | None = None,
        dia_abierto: bool = False,
        mayor_efectivo: list[dict[str, Any]] | None = None,
        bovedas: list[dict[str, Any]] | None = None,
        ventanillas: list[dict[str, Any]] | None = None,
        cajeros: list[dict[str, Any]] | None = None,
        trx_sin_asiento: list[dict[str, Any]] | None = None,
        asientos_sin_trx: list[dict[str, Any]] | None = None,
    ) -> None:
        self._balance_rows = balance_rows or []
        self._dia_abierto = dia_abierto
        self._mayor_efectivo = mayor_efectivo or []
        self._bovedas = bovedas or []
        self._ventanillas = ventanillas or []
        self._cajeros = cajeros or []
        self._trx_sin_asiento = trx_sin_asiento or []
        self._asientos_sin_trx = asientos_sin_trx or []

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        if "WITH ancestros AS" in sql:
            return _FakeResult(self._balance_rows)
        if "FROM Contabilidad.CierreDiario" in sql:
            return _FakeResult([{"abierto": 1}] if self._dia_abierto else [])
        if "a.NumeroAsiento" in sql:
            return _FakeResult(self._asientos_sin_trx)
        if "FROM Contabilidad.MovimientosContables AS m" in sql:
            return _FakeResult(self._mayor_efectivo)
        if "FROM Boveda.Boveda AS b" in sql:
            return _FakeResult(self._bovedas)
        if "FROM Caja.JornadasCaja AS j" in sql:
            return _FakeResult(self._ventanillas)
        if "FROM ATM.ATM AS a" in sql:
            return _FakeResult(self._cajeros)
        if "vw_TransaccionesSinAsiento" in sql:
            return _FakeResult(self._trx_sin_asiento)
        if "FROM Contabilidad.AsientoContable AS a" in sql:
            return _FakeResult(self._asientos_sin_trx)
        return _FakeResult([])

    def rollback(self) -> None:
        pass


def _configurar_entorno(
    monkeypatch: pytest.MonkeyPatch, rep_conn: _FakeRepConn
) -> TestClient:
    @contextmanager
    def fake_conexion(_base: str):
        yield rep_conn

    monkeypatch.setattr(repo, "conexion_reportes", fake_conexion)
    monkeypatch.setattr(repo, "registrar_ejecucion", lambda **_kw: None)
    monkeypatch.setattr(service, "es_matriz_activa", lambda _ag: True)
    monkeypatch.setattr(contables, "agencia_consulta_asientos", lambda _u, ag: ag)
    app.dependency_overrides[cooperativa] = lambda: _FakeCoopConn()
    return TestClient(app)


def test_con01_periodo_cerrado_cuadra_y_respeta_naturaleza(monkeypatch):
    rep_conn = _FakeRepConn(
        balance_rows=[
            {
                "id_cuenta_contable": 1,
                "codigo_cuenta": "110105",
                "nombre_cuenta": "Caja",
                "naturaleza": "DEUDORA",
                "nivel": 6,
                "debitos_antes": Decimal("100.00"),
                "creditos_antes": Decimal("0.00"),
                "debitos": Decimal("50.00"),
                "creditos": Decimal("20.00"),
            },
            {
                "id_cuenta_contable": 2,
                "codigo_cuenta": "210105",
                "nombre_cuenta": "Depósitos a la vista",
                "naturaleza": "ACREEDORA",
                "nivel": 6,
                "debitos_antes": Decimal("0.00"),
                "creditos_antes": Decimal("100.00"),
                "debitos": Decimal("20.00"),
                "creditos": Decimal("50.00"),
            },
        ],
        dia_abierto=False,
    )
    client = _configurar_entorno(monkeypatch, rep_conn)
    try:
        simular_sesion(app, replace(USUARIO, roles=("CONTADOR",), permisos=()))
        r = client.post(
            "/api/v1/reportes/CON-01/vista",
            json={
                "filtros": {"desde": "2026-11-01", "hasta": "2026-11-30"},
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r.status_code == 200
        cuerpo = r.json()
        assert Decimal(str(cuerpo["totales"]["debitos"])) == Decimal(
            str(cuerpo["totales"]["creditos"])
        )
        assert Decimal(str(cuerpo["totales"]["debitos"])) == Decimal("70.00")

        deudora, acreedora = cuerpo["items"]
        assert deudora["codigo"] == "110105"
        assert Decimal(str(deudora["saldoInicial"])) == Decimal("100.00")
        assert Decimal(str(deudora["saldoFinal"])) == Decimal("130.00")
        assert deudora["estado"] == "Definitivo"

        assert acreedora["codigo"] == "210105"
        assert Decimal(str(acreedora["saldoInicial"])) == Decimal("100.00")
        assert Decimal(str(acreedora["saldoFinal"])) == Decimal("130.00")
        assert acreedora["estado"] == "Definitivo"
    finally:
        app.dependency_overrides.clear()


def test_con01_dia_abierto_marca_provisional(monkeypatch):
    rep_conn = _FakeRepConn(
        balance_rows=[
            {
                "id_cuenta_contable": 1,
                "codigo_cuenta": "110105",
                "nombre_cuenta": "Caja",
                "naturaleza": "DEUDORA",
                "nivel": 6,
                "debitos_antes": Decimal("0.00"),
                "creditos_antes": Decimal("0.00"),
                "debitos": Decimal("25.00"),
                "creditos": Decimal("25.00"),
            }
        ],
        dia_abierto=True,
    )
    client = _configurar_entorno(monkeypatch, rep_conn)
    try:
        simular_sesion(app, replace(USUARIO, roles=("AUDITOR",), permisos=()))
        r = client.post(
            "/api/v1/reportes/CON-01/vista",
            json={
                "filtros": {"desde": "2026-12-01", "hasta": "2026-12-03"},
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r.status_code == 200
        items = r.json()["items"]
        assert len(items) == 1
        assert items[0]["estado"] == "Provisional"
    finally:
        app.dependency_overrides.clear()


def test_con02_diferencia_ventanilla_lista_custodio(monkeypatch):
    rep_conn = _FakeRepConn(
        mayor_efectivo=[
            {
                "IdAgencia": "001",
                "CodigoCuenta": "11010510",
                "Contable": Decimal("500.00"),
            }
        ],
        ventanillas=[
            {
                "IdAgencia": "001",
                "IdJornadaCaja": 7,
                "IdUsuario": 42,
                "IdCajaFisica": 3,
                "Fisico": Decimal("350.00"),
            }
        ],
    )
    client = _configurar_entorno(monkeypatch, rep_conn)
    try:
        simular_sesion(app, replace(USUARIO, roles=("CONTADOR",), permisos=()))
        r = client.post(
            "/api/v1/reportes/CON-02/vista",
            json={"filtros": {}, "page": 1, "pageSize": 25},
        )
        assert r.status_code == 200
        cuerpo = r.json()
        assert cuerpo["totales"] == {}
        items = cuerpo["items"]
        assert len(items) == 2

        resumen, detalle = items
        assert resumen["seccion"] == "Efectivo"
        assert resumen["agencia"] == "001"
        assert resumen["custodio"] == "Ventanilla"
        assert resumen["referencia"] == "11010510"
        assert Decimal(str(resumen["contable"])) == Decimal("500.00")
        assert Decimal(str(resumen["fisico"])) == Decimal("350.00")
        assert Decimal(str(resumen["diferencia"])) == Decimal("150.00")

        assert detalle["seccion"] == "Efectivo"
        assert detalle["agencia"] == "001"
        assert detalle["custodio"] == "Usuario 42 / Caja 3"
        assert detalle["referencia"] == "JOR-7"
        assert detalle["contable"] is None
        assert Decimal(str(detalle["fisico"])) == Decimal("350.00")
        assert detalle["diferencia"] is None
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    ("codigo", "filtros"),
    [
        ("CON-01", {"desde": "2026-11-01", "hasta": "2026-11-30"}),
        ("CON-02", {}),
    ],
)
def test_cajero_recibe_403_en_reportes_contables(
    monkeypatch: pytest.MonkeyPatch, codigo: str, filtros: dict[str, Any]
):
    client = _configurar_entorno(monkeypatch, _FakeRepConn())
    try:
        simular_sesion(app, replace(USUARIO, roles=("CAJERO",), permisos=()))
        r = client.post(
            f"/api/v1/reportes/{codigo}/vista",
            json={"filtros": filtros, "page": 1, "pageSize": 10},
        )
        assert r.status_code == 403
        assert r.json()["code"] == "SIN_PERMISO"
    finally:
        app.dependency_overrides.clear()
