"""Pruebas unitarias de los reportes CAJ-01 y TRX-01 (E8-04)."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core.database.db import cooperativa
from app.main import app
from app.modules.caja import service as caja_service
from app.modules.reportes import caja as reporte_caja
from app.modules.reportes import repository as repo
from tests.sesion import USUARIO, simular_sesion

_FILAS_DEF: list[dict[str, Any]] = [
    {
        "Codigo": "CAJ-01",
        "Nombre": "Parte diario de caja",
        "Modulo": "caja",
        "Roles": "SUPERVISOR,CONTADOR,AUDITOR,ADMIN",
        "RangoMaximoDias": 1,
        "FilasMaximas": 50000,
        "Formatos": "CSV,PDF",
        "Estado": "A",
    },
    {
        "Codigo": "TRX-01",
        "Nombre": "Listado de transacciones",
        "Modulo": "transacciones",
        "Roles": "SUPERVISOR,AUDITOR,CONTADOR,ADMIN",
        "RangoMaximoDias": 31,
        "FilasMaximas": 50000,
        "Formatos": "CSV,PDF",
        "Estado": "A",
    },
]

_PARAMETROS_DEF: dict[str, dict[str, Any]] = {
    "REP_FILAS_MAX_CSV": {
        "IdParametro": 1,
        "Clave": "REP_FILAS_MAX_CSV",
        "Modulo": "Reportes",
        "TipoDato": "Entero",
        "Estado": "A",
        "ValorMinimo": Decimal(1),
        "ValorMaximo": None,
        "ValoresPermitidos": None,
    },
    "REP_FILAS_MAX_PDF": {
        "IdParametro": 2,
        "Clave": "REP_FILAS_MAX_PDF",
        "Modulo": "Reportes",
        "TipoDato": "Entero",
        "Estado": "A",
        "ValorMinimo": Decimal(1),
        "ValorMaximo": None,
        "ValoresPermitidos": None,
    },
}


class _FakeRow(dict):
    """Fila que soporta acceso por clave y por atributo."""

    def __getattr__(self, nombre: str) -> Any:
        try:
            return self[nombre]
        except KeyError as exc:
            raise AttributeError(nombre) from exc


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = [_FakeRow(r) for r in rows]

    def __iter__(self):
        return iter(self._rows)

    def mappings(self) -> "_FakeResult":
        return self

    def all(self) -> list[_FakeRow]:
        return list(self._rows)

    def first(self) -> _FakeRow | None:
        return self._rows[0] if self._rows else None

    def one_or_none(self) -> _FakeRow | None:
        if len(self._rows) > 1:
            raise AssertionError("Se esperaba una sola fila o ninguna.")
        return self._rows[0] if self._rows else None


def _ejecutar_parametros(
    sql: str, params: dict[str, Any] | None, valores_param: dict[int, str]
) -> _FakeResult | None:
    if "FROM Parametros.Parametro " in sql:
        clave = (params or {}).get("clave")
        defn = _PARAMETROS_DEF.get(str(clave))
        return _FakeResult([defn] if defn is not None else [])
    if "FROM Parametros.ParametroValor" in sql:
        id_param = int((params or {}).get("id", 0))
        valor = valores_param.get(id_param)
        return _FakeResult([{"Valor": valor}] if valor is not None else [])
    return None


class _FakeCoopConn:
    def __init__(self, valores_param: dict[int, str] | None = None) -> None:
        self._valores = {
            1: "50000",
            2: "2000",
            **(valores_param or {}),
        }

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        if "FROM Reportes.Definicion" in sql and "WHERE Codigo = :codigo" in sql:
            codigo = (params or {}).get("codigo")
            return _FakeResult([f for f in _FILAS_DEF if f["Codigo"] == codigo])
        if "FROM Reportes.Definicion" in sql:
            return _FakeResult(list(_FILAS_DEF))
        res_param = _ejecutar_parametros(sql, params, self._valores)
        if res_param is not None:
            return res_param
        return _FakeResult([])


class _FakeRepConn:
    def __init__(
        self,
        *,
        jornadas: list[dict[str, Any]] | None = None,
        totales_por_jornada: dict[int, dict[str, Any]] | None = None,
        bovedas: list[dict[str, Any]] | None = None,
        transacciones: list[dict[str, Any]] | None = None,
        asientos_tipo: list[dict[str, Any]] | None = None,
    ) -> None:
        self._jornadas = jornadas or []
        self._totales_por_jornada = totales_por_jornada or {}
        self._bovedas = bovedas or []
        self._transacciones = transacciones or []
        self._asientos_tipo = asientos_tipo or []

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        p = params or {}
        if "FROM Caja.JornadasCaja AS j" in sql:
            ag = p.get("agencia")
            filas = [j for j in self._jornadas if ag is None or j["IdAgencia"] == ag]
            return _FakeResult(filas)
        if "FROM Caja.JornadasCaja j" in sql and "WHERE j.IdJornadaCaja = :id" in sql:
            id_j = p.get("id")
            tot = self._totales_por_jornada.get(int(id_j)) if id_j is not None else None
            return _FakeResult([tot] if tot is not None else [])
        if "FROM Boveda.Boveda AS b" in sql:
            ag = p.get("agencia")
            filas = [b for b in self._bovedas if ag is None or b["IdAgencia"] == ag]
            return _FakeResult(filas)
        if "FROM Contabilidad.AsientoContable AS a" in sql:
            return _FakeResult(list(self._asientos_tipo))
        if "FROM Transacciones.Transaccion AS t" in sql:
            ag = p.get("agencia")
            cajero = p.get("cajero")
            canal = p.get("canal")
            tipo = p.get("tipo")
            estado = p.get("estado")
            filas = [
                t
                for t in self._transacciones
                if (ag is None or t["Agencia"] == ag)
                and (cajero is None or t["Cajero"] == cajero)
                and (canal is None or t["Canal"] == canal)
                and (tipo is None or t["TipoTransaccion"] == tipo)
                and (estado is None or t["Estado"] == estado)
            ]
            return _FakeResult(filas)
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
    app.dependency_overrides[cooperativa] = lambda: _FakeCoopConn()
    return TestClient(app)


def test_caj01_jornadas_cuadre_bovedas_y_totales_sin_mezclar_boveda(monkeypatch):
    totales_j2 = {
        "SaldoInicial": Decimal("200.00"),
        "TotalDotaciones": Decimal("50.00"),
        "TotalDepositos": Decimal("300.00"),
        "TotalRetiros": Decimal("100.00"),
        "TotalPagos": Decimal("40.00"),
        "TotalDevolucionesBoveda": Decimal("20.00"),
    }
    rep_conn = _FakeRepConn(
        jornadas=[
            {
                "IdJornadaCaja": 1,
                "IdAgencia": "001",
                "IdUsuario": 11,
                "IdCajaFisica": 1,
                "CodigoCaja": "CAJ-001",
                "Estado": "CERRADA",
                "DineroInicial": Decimal("100.00"),
                "IdCuadreCaja": 10,
                "SaldoInicial": Decimal("100.00"),
                "TotalDotaciones": Decimal("0.00"),
                "TotalDepositos": Decimal("500.00"),
                "TotalRetiros": Decimal("150.00"),
                "TotalPagos": Decimal("50.00"),
                "TotalDevolucionesBoveda": Decimal("500.00"),
                "SaldoFinalFisico": Decimal("0.00"),
                "DiferenciaDinero": Decimal("0.00"),
                "EstadoCuadre": "CUADRADO",
                "IdAutorizadoPor": 20,
            },
            {
                "IdJornadaCaja": 2,
                "IdAgencia": "001",
                "IdUsuario": 12,
                "IdCajaFisica": 2,
                "CodigoCaja": "CAJ-002",
                "Estado": "ABIERTA",
                "DineroInicial": Decimal("200.00"),
                "IdCuadreCaja": None,
            },
        ],
        totales_por_jornada={2: totales_j2},
        bovedas=[
            {
                "IdBoveda": 1,
                "IdAgencia": "001",
                "CodigoBoveda": "BOV-001",
                "Estado": "A",
                "SaldoInicio": Decimal("5000.00"),
                "SaldoFin": Decimal("5450.00"),
            }
        ],
    )
    client = _configurar_entorno(monkeypatch, rep_conn)
    try:
        simular_sesion(
            app,
            replace(
                USUARIO,
                roles=("SUPERVISOR",),
                permisos=(),
                id_agencia="001",
                id_agencias=("001",),
            ),
        )
        r = client.post(
            "/api/v1/reportes/CAJ-01/vista",
            json={"filtros": {"fecha": "2026-12-03"}, "page": 1, "pageSize": 25},
        )
        assert r.status_code == 200
        cuerpo = r.json()
        items = cuerpo["items"]
        assert len(items) == 3

        j1, j2, bov = items
        assert j1["tipo"] == "Jornada"
        assert j1["autorizadoPor"] == 20
        assert Decimal(str(j1["teorico"])) == Decimal("0.00")

        assert j2["tipo"] == "Jornada"
        assert Decimal(str(j2["teorico"])) == caja_service.saldo_esperado(totales_j2)
        assert Decimal(str(j2["teorico"])) == Decimal("470.00")
        assert j2["contado"] is None

        assert bov["tipo"] == "Bóveda"
        assert Decimal(str(bov["bovedaInicio"])) == Decimal("5000.00")
        assert Decimal(str(bov["bovedaFin"])) == Decimal("5450.00")
        assert bov["apertura"] is None
        assert bov["teorico"] is None

        totales = cuerpo["totales"]
        sesiones = [i for i in items if i["tipo"] == "Jornada"]
        for clave in (
            "apertura",
            "dotaciones",
            "depositos",
            "retiros",
            "pagos",
            "devoluciones",
            "teorico",
            "contado",
            "diferencia",
        ):
            esperado = sum(
                (Decimal(str(s[clave])) for s in sesiones if s[clave] is not None),
                Decimal("0.00"),
            )
            assert Decimal(str(totales[clave])) == esperado
    finally:
        app.dependency_overrides.clear()


def test_caj01_supervisor_otra_agencia_devuelve_403(monkeypatch):
    client = _configurar_entorno(monkeypatch, _FakeRepConn())
    try:
        simular_sesion(
            app,
            replace(
                USUARIO,
                roles=("SUPERVISOR",),
                permisos=(),
                id_agencia="001",
                id_agencias=("001",),
            ),
        )
        r = client.post(
            "/api/v1/reportes/CAJ-01/vista",
            json={
                "filtros": {"fecha": "2026-12-03", "agencia": "002"},
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r.status_code == 403
        assert r.json()["code"] == "SIN_ACCESO_AGENCIA"
    finally:
        app.dependency_overrides.clear()


def test_trx01_rechazos_reversos_enmascarado_y_conciliacion_contable(monkeypatch):
    rep_conn = _FakeRepConn(
        transacciones=[
            {
                "IdOrden": 1,
                "FechaContable": date(2026, 12, 3),
                "FechaHoraSistema": datetime(2026, 12, 3, 9, 15, 0),
                "Agencia": "001",
                "Canal": "VENT",
                "Cajero": 11,
                "TipoTransaccion": "Deposito",
                "TipoOperacion": "Normal",
                "Estado": "Completada",
                "NumeroComprobante": "COMP-001",
                "NumeroCuenta": "1001000001",
                "CodigoRespuesta": "00",
                "Monto": Decimal("300.00"),
            },
            {
                "IdOrden": 2,
                "FechaContable": date(2026, 12, 3),
                "FechaHoraSistema": datetime(2026, 12, 3, 10, 0, 0),
                "Agencia": "001",
                "Canal": "VENT",
                "Cajero": 11,
                "TipoTransaccion": "Retiro",
                "TipoOperacion": "Reverso",
                "Estado": "Reversada",
                "NumeroComprobante": "REV-002",
                "NumeroCuenta": "1001000002",
                "CodigoRespuesta": "00",
                "Monto": Decimal("120.00"),
            },
            {
                "IdOrden": -5,
                "FechaContable": date(2026, 12, 3),
                "FechaHoraSistema": datetime(2026, 12, 3, 11, 5, 0),
                "Agencia": "001",
                "Canal": "VENT",
                "Cajero": 12,
                "TipoTransaccion": "Deposito",
                "TipoOperacion": "Normal",
                "Estado": "Rechazada",
                "NumeroComprobante": None,
                "NumeroCuenta": "9999888877",
                "CodigoRespuesta": "51",
                "Monto": Decimal("50.00"),
            },
        ],
        asientos_tipo=[
            {"TipoTransaccion": "Deposito", "TotalContable": Decimal("300.00")},
            {"TipoTransaccion": "Retiro", "TotalContable": Decimal("120.00")},
        ],
    )
    client = _configurar_entorno(monkeypatch, rep_conn)
    try:
        simular_sesion(
            app,
            replace(
                USUARIO,
                roles=("AUDITOR",),
                permisos=(),
                id_agencia="001",
                id_agencias=("001",),
            ),
        )
        r = client.post(
            "/api/v1/reportes/TRX-01/vista",
            json={
                "filtros": {"desde": "2026-12-01", "hasta": "2026-12-03"},
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r.status_code == 200
        cuerpo = r.json()
        items = cuerpo["items"]
        detalles = [i for i in items if i["seccion"] == "Detalle"]
        resumen = [i for i in items if i["seccion"] == "Resumen por tipo"]

        assert len(detalles) == 3
        assert {d["estado"] for d in detalles} == {
            "Completada",
            "Reversada",
            "Rechazada",
        }
        assert detalles[0]["cuenta"] == "******0001"
        assert "tarjeta" not in detalles[0]

        suma_detalle = sum(Decimal(str(d["monto"])) for d in detalles)
        assert Decimal(str(cuerpo["totales"]["monto"])) == suma_detalle
        assert suma_detalle == Decimal("470.00")

        por_tipo = {row["tipo"]: row for row in resumen}
        assert por_tipo["Retiro"]["cantidad"] == 1
        assert por_tipo["Retiro"]["rechazadas"] == 0
        assert Decimal(str(por_tipo["Retiro"]["totalTipo"])) == Decimal("120.00")
        assert Decimal(str(por_tipo["Retiro"]["totalContable"])) == Decimal("120.00")
        assert Decimal(str(por_tipo["Retiro"]["diferenciaContable"])) == Decimal("0.00")
        assert por_tipo["Deposito"]["cantidad"] == 2
        assert por_tipo["Deposito"]["rechazadas"] == 1
        assert Decimal(str(por_tipo["Deposito"]["totalTipo"])) == Decimal("300.00")
        assert Decimal(str(por_tipo["Deposito"]["totalContable"])) == Decimal("300.00")
        assert Decimal(str(por_tipo["Deposito"]["diferenciaContable"])) == Decimal(
            "0.00"
        )
    finally:
        app.dependency_overrides.clear()


def test_trx01_rango_excedido_y_permisos_y_agencia(monkeypatch):
    client = _configurar_entorno(monkeypatch, _FakeRepConn())
    try:
        simular_sesion(
            app,
            replace(USUARIO, roles=("CAJERO",), permisos=(), id_agencia="001"),
        )
        r_rol = client.post(
            "/api/v1/reportes/TRX-01/vista",
            json={
                "filtros": {"desde": "2026-12-01", "hasta": "2026-12-03"},
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r_rol.status_code == 403
        assert r_rol.json()["code"] == "SIN_PERMISO"

        simular_sesion(
            app,
            replace(
                USUARIO,
                roles=("SUPERVISOR",),
                permisos=(),
                id_agencia="001",
                id_agencias=("001",),
            ),
        )
        r_rango = client.post(
            "/api/v1/reportes/TRX-01/vista",
            json={
                "filtros": {"desde": "2026-10-01", "hasta": "2026-12-03"},
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r_rango.status_code == 422
        assert r_rango.json()["code"] == "RANGO_EXCEDIDO"

        r_ag = client.post(
            "/api/v1/reportes/TRX-01/vista",
            json={
                "filtros": {
                    "desde": "2026-12-01",
                    "hasta": "2026-12-03",
                    "agencia": "002",
                },
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r_ag.status_code == 403
        assert r_ag.json()["code"] == "SIN_ACCESO_AGENCIA"
    finally:
        app.dependency_overrides.clear()


def test_caj01_y_trx01_exportacion_csv_y_pdf(monkeypatch):
    rep_conn = _FakeRepConn(
        bovedas=[
            {
                "IdBoveda": 1,
                "IdAgencia": "001",
                "CodigoBoveda": "BOV-001",
                "Estado": "A",
                "SaldoInicio": Decimal("1000.00"),
                "SaldoFin": Decimal("1000.00"),
            }
        ]
    )
    client = _configurar_entorno(monkeypatch, rep_conn)
    try:
        simular_sesion(
            app,
            replace(
                USUARIO,
                roles=("ADMIN",),
                permisos=("org-exportar",),
                id_agencia="001",
            ),
        )
        r_csv = client.post(
            "/api/v1/reportes/CAJ-01/exportacion?formato=CSV",
            json={"filtros": {"fecha": "2026-12-03"}},
        )
        assert r_csv.status_code == 200
        assert r_csv.headers["content-disposition"].startswith(
            'attachment; filename="CAJ-01_'
        )
        assert r_csv.headers["cache-control"] == "no-store"

        r_pdf = client.post(
            "/api/v1/reportes/TRX-01/exportacion?formato=PDF",
            json={"filtros": {"desde": "2026-12-01", "hasta": "2026-12-03"}},
        )
        assert r_pdf.status_code == 200
        assert r_pdf.headers["content-disposition"].startswith(
            'attachment; filename="TRX-01_'
        )
        assert r_pdf.headers["cache-control"] == "no-store"
    finally:
        app.dependency_overrides.clear()


def test_trx01_rechazada_sin_diferencia_y_asiento_en_lineas_contado_una_vez():
    engine = create_engine("sqlite:///:memory:")
    usuario = replace(
        USUARIO,
        roles=("AUDITOR",),
        permisos=(),
        id_agencia="001",
        id_agencias=("001",),
    )
    with engine.connect() as conn:
        for esquema in ("Contabilidad", "Transacciones", "Cuentas", "Canal"):
            conn.execute(text(f"ATTACH DATABASE ':memory:' AS {esquema}"))

        conn.execute(
            text(
                "CREATE TABLE Contabilidad.FechaContable (IdFechaContable INTEGER PRIMARY KEY, Fecha TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE Contabilidad.AsientoContable ("
                "IdAsientoContable INTEGER PRIMARY KEY, IdFechaContable INTEGER, "
                "IdTransaccion INTEGER, TotalDebito NUMERIC, Estado TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE Contabilidad.MovimientosContables ("
                "IdMovimientoContable INTEGER PRIMARY KEY, IdAsientoContable INTEGER, "
                "IdTransaccion INTEGER)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE Transacciones.Transaccion ("
                "IdTransaccion INTEGER PRIMARY KEY, IdFechaContable INTEGER, "
                "FechaHoraSistema TEXT, IdAgencia TEXT, IdCuenta INTEGER, IdCanal INTEGER, "
                "CreadoPor INTEGER, TipoTransaccion TEXT, TipoOperacion TEXT, Estado TEXT, "
                "NumeroComprobante TEXT, CodigoRespuesta TEXT, Monto NUMERIC)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE Transacciones.RechazoVentanillaSinCuenta ("
                "IdRechazo INTEGER PRIMARY KEY, FechaHora TEXT, IdAgencia TEXT, "
                "IdCajero INTEGER, TipoTransaccion TEXT, CuentaSolicitada TEXT, "
                "CodigoRespuesta TEXT, Monto NUMERIC)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE Cuentas.Cuenta (IdCuenta INTEGER PRIMARY KEY, IdAgencia TEXT, NumeroCuenta TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE Canal.Canal (IdCanal INTEGER PRIMARY KEY, CodigoCanal TEXT)"
            )
        )

        conn.execute(
            text(
                "INSERT INTO Contabilidad.FechaContable (IdFechaContable, Fecha) VALUES (1, '2026-12-03')"
            )
        )
        conn.execute(
            text("INSERT INTO Canal.Canal (IdCanal, CodigoCanal) VALUES (1, 'VENT')")
        )
        conn.execute(
            text(
                "INSERT INTO Cuentas.Cuenta (IdCuenta, IdAgencia, NumeroCuenta) VALUES (1, '001', '1001000001')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO Transacciones.Transaccion VALUES "
                "(1, 1, '2026-12-03 09:00:00', '001', 1, 1, 11, 'Deposito', 'Normal', 'Completada', 'COMP-001', '00', 150.00), "
                "(2, 1, '2026-12-03 09:30:00', '001', 1, 1, 11, 'Deposito', 'Normal', 'Rechazada', NULL, '51', 50.00)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO Contabilidad.AsientoContable VALUES (10, 1, NULL, 150.00, 'CONTABILIZADO')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO Contabilidad.MovimientosContables VALUES (1, 10, 1), (2, 10, 1)"
            )
        )

        filas = reporte_caja.fuente_listado_transacciones(
            conn,
            {"desde": date(2026, 12, 3), "hasta": date(2026, 12, 3)},
            usuario,
        )

    resumen = [f for f in filas if f["seccion"] == "Resumen por tipo"]
    assert len(resumen) == 1
    dep = resumen[0]
    assert dep["tipo"] == "Deposito"
    assert dep["cantidad"] == 2
    assert dep["rechazadas"] == 1
    assert dep["totalTipo"] == Decimal("150.00")
    assert dep["totalContable"] == Decimal("150.00")
    assert dep["diferenciaContable"] == Decimal("0.00")
