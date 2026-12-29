"""Pruebas unitarias de los reportes de cuentas CTA-01 y CTA-02 (E8-06)."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.main import app
from app.modules.reportes import cuentas, service
from app.modules.reportes import repository as repo
from tests.reportes_fakes import (
    PARAMETROS_DEF_REPORTES,
    FakeCoopConn,
)
from tests.reportes_fakes import (
    FakeResult as _FakeResult,
)
from tests.reportes_fakes import (
    ejecutar_parametros as _ejecutar_parametros,
)
from tests.sesion import USUARIO, simular_sesion

_FILAS_DEF: list[dict[str, Any]] = [
    {
        "Codigo": "CTA-01",
        "Nombre": "Estado de cuenta",
        "Modulo": "cuentas",
        "Roles": "ASESOR,CAJERO,SUPERVISOR,ADMIN,CUMPLIMIENTO",
        "RangoMaximoDias": 366,
        "FilasMaximas": 50000,
        "Formatos": "CSV,PDF",
        "Estado": "A",
    },
    {
        "Codigo": "CTA-02",
        "Nombre": "Saldos inmovilizados",
        "Modulo": "cuentas",
        "Roles": "CONTADOR,AUDITOR,ADMIN,SUPERVISOR",
        "RangoMaximoDias": 366,
        "FilasMaximas": 50000,
        "Formatos": "CSV,PDF",
        "Estado": "A",
    },
]

_PARAMETROS_DEF: dict[str, dict[str, Any]] = {
    **PARAMETROS_DEF_REPORTES,
    "CTA_INMOVILIZADA_ANIOS_BAJO": {
        "IdParametro": 10,
        "Clave": "CTA_INMOVILIZADA_ANIOS_BAJO",
        "Modulo": "Cuentas",
        "TipoDato": "Entero",
        "Estado": "A",
        "ValorMinimo": Decimal(1),
        "ValorMaximo": None,
        "ValoresPermitidos": None,
    },
    "CTA_INMOVILIZADA_ANIOS_ALTO": {
        "IdParametro": 11,
        "Clave": "CTA_INMOVILIZADA_ANIOS_ALTO",
        "Modulo": "Cuentas",
        "TipoDato": "Entero",
        "Estado": "A",
        "ValorMinimo": Decimal(1),
        "ValorMaximo": None,
        "ValoresPermitidos": None,
    },
    "CTA_INMOVILIZADA_PORCENTAJE_SBU": {
        "IdParametro": 12,
        "Clave": "CTA_INMOVILIZADA_PORCENTAJE_SBU",
        "Modulo": "Cuentas",
        "TipoDato": "Decimal",
        "Estado": "A",
        "ValorMinimo": Decimal(1),
        "ValorMaximo": None,
        "ValoresPermitidos": None,
    },
    "SBU_VALOR": {
        "IdParametro": 13,
        "Clave": "SBU_VALOR",
        "Modulo": "Cuentas",
        "TipoDato": "Decimal",
        "Estado": "A",
        "ValorMinimo": Decimal(1),
        "ValorMaximo": None,
        "ValoresPermitidos": None,
    },
}


class _FakeCoopConn(FakeCoopConn):
    def __init__(self, valores_param: dict[int, str] | None = None) -> None:
        super().__init__(_FILAS_DEF, valores_param, _PARAMETROS_DEF)


class _FakeRepConn:
    def __init__(
        self,
        *,
        cuentas_bd: list[dict[str, Any]] | None = None,
        movimientos: list[dict[str, Any]] | None = None,
        saldo_anterior: Decimal | None = None,
        retenciones: list[dict[str, Any]] | None = None,
        inmovilizadas: list[dict[str, Any]] | None = None,
        valores_param: dict[int, str] | None = None,
    ) -> None:
        self._cuentas_bd = cuentas_bd or []
        self._movimientos = movimientos or []
        self._saldo_anterior = saldo_anterior
        self._retenciones = retenciones or []
        self._inmovilizadas = inmovilizadas or []
        self._valores_param = {
            10: "5",
            11: "10",
            12: "25",
            **(valores_param if valores_param is not None else {13: "460.00"}),
        }

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        res_param = _ejecutar_parametros(
            sql, params, self._valores_param, _PARAMETROS_DEF
        )
        if res_param is not None:
            return res_param
        if "FROM Cuentas.Cuenta AS c" in sql and "WHERE c.IdCuenta = :id_cuenta" in sql:
            id_cuenta = (params or {}).get("id_cuenta")
            agencia = (params or {}).get("agencia")
            filas = [
                c
                for c in self._cuentas_bd
                if c["id_cuenta"] == id_cuenta
                and (agencia is None or c["id_agencia"] == agencia)
            ]
            return _FakeResult(filas)
        if (
            "FROM Cuentas.MovimientoTransaccion AS m" in sql
            and "f.Fecha >= :desde" in sql
        ):
            return _FakeResult(self._movimientos)
        if (
            "FROM Cuentas.MovimientoTransaccion AS m" in sql
            and "f.Fecha < :desde" in sql
        ):
            if self._saldo_anterior is None:
                return _FakeResult([])
            return _FakeResult([{"Saldo": self._saldo_anterior}])
        if "FROM Cuentas.Retencion AS r" in sql and "r.IdCuenta = :id_cuenta" in sql:
            return _FakeResult(self._retenciones)
        if "FROM Cuentas.Cuenta AS c" in sql and "FechaUltimoMovimientoCliente" in sql:
            return _FakeResult(self._inmovilizadas)
        return _FakeResult([])

    def rollback(self) -> None:
        pass


def _configurar_entorno(
    monkeypatch: pytest.MonkeyPatch,
    rep_conn: _FakeRepConn,
    *,
    matriz: bool = False,
) -> TestClient:
    @contextmanager
    def fake_conexion(_base: str):
        yield rep_conn

    monkeypatch.setattr(repo, "conexion_reportes", fake_conexion)
    monkeypatch.setattr(repo, "registrar_ejecucion", lambda **_kw: None)
    monkeypatch.setattr(service, "es_matriz_activa", lambda _ag: matriz)
    monkeypatch.setattr(cuentas, "hoy", lambda: date(2026, 12, 3))
    app.dependency_overrides[cooperativa] = lambda: _FakeCoopConn()
    return TestClient(app)


def test_cta01_saldo_inicial_movimientos_final_y_retenciones(monkeypatch):
    rep_conn = _FakeRepConn(
        cuentas_bd=[
            {
                "id_cuenta": 10,
                "numero_cuenta": "1001000001",
                "id_cliente": 5,
                "id_producto": 1,
                "id_agencia": "001",
                "tipo_cuenta": "Ahorro",
                "saldo": Decimal("210.00"),
                "saldo_retenido": Decimal("30.00"),
                "estado": "Activa",
            }
        ],
        movimientos=[
            {
                "IdMovimiento": 1,
                "FechaContable": date(2026, 11, 5),
                "NumeroComprobante": "DEP-001",
                "TipoTransaccion": "DEPOSITO",
                "TipoMovimiento": "C",
                "Monto": Decimal("150.00"),
                "SaldoAnterior": Decimal("100.00"),
                "SaldoPosterior": Decimal("250.00"),
            },
            {
                "IdMovimiento": 2,
                "FechaContable": date(2026, 11, 10),
                "NumeroComprobante": "RET-002",
                "TipoTransaccion": "RETIRO",
                "TipoMovimiento": "D",
                "Monto": Decimal("40.00"),
                "SaldoAnterior": Decimal("250.00"),
                "SaldoPosterior": Decimal("210.00"),
            },
        ],
        retenciones=[
            {
                "IdRetencion": 7,
                "TipoRetencion": "OrdenJudicial",
                "Monto": Decimal("30.00"),
                "Motivo": "Oficio 123",
                "DocumentoReferencia": "OF-123",
                "FechaInicio": date(2026, 11, 20),
            }
        ],
    )
    client = _configurar_entorno(monkeypatch, rep_conn)
    try:
        simular_sesion(
            app,
            replace(USUARIO, roles=("ASESOR",), permisos=(), id_agencia="001"),
        )
        r = client.post(
            "/api/v1/reportes/CTA-01/vista",
            json={
                "filtros": {
                    "cuenta": 10,
                    "desde": "2026-11-01",
                    "hasta": "2026-11-30",
                },
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r.status_code == 200
        cuerpo = r.json()
        items = cuerpo["items"]
        assert len(items) == 5

        assert items[0]["descripcion"] == "Saldo inicial · Cuenta ******0001"
        assert Decimal(str(items[0]["saldo"])) == Decimal("100.00")
        assert items[1]["comprobante"] == "DEP-001"
        assert Decimal(str(items[1]["credito"])) == Decimal("150.00")
        assert items[2]["comprobante"] == "RET-002"
        assert Decimal(str(items[2]["debito"])) == Decimal("40.00")
        assert items[3]["descripcion"] == "Saldo final"
        assert Decimal(str(items[3]["saldo"])) == Decimal("210.00")
        assert items[4]["descripcion"].startswith("Retencion vigente")
        assert Decimal(str(items[4]["saldo"])) == Decimal("30.00")

        totales = cuerpo["totales"]
        assert set(totales) == {"debito", "credito"}
        assert Decimal(str(totales["debito"])) == Decimal("40.00")
        assert Decimal(str(totales["credito"])) == Decimal("150.00")
        assert Decimal(str(items[0]["saldo"])) + Decimal(
            str(totales["credito"])
        ) - Decimal(str(totales["debito"])) == Decimal(str(items[3]["saldo"]))
    finally:
        app.dependency_overrides.clear()


def test_cta01_cuenta_inexistente_devuelve_404(monkeypatch):
    client = _configurar_entorno(monkeypatch, _FakeRepConn(cuentas_bd=[]))
    try:
        simular_sesion(
            app,
            replace(USUARIO, roles=("CAJERO",), permisos=(), id_agencia="001"),
        )
        r = client.post(
            "/api/v1/reportes/CTA-01/vista",
            json={
                "filtros": {
                    "cuenta": 999,
                    "desde": "2026-11-01",
                    "hasta": "2026-11-30",
                },
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r.status_code == 404
        assert r.json()["code"] == "CUENTA_NO_ENCONTRADA"
    finally:
        app.dependency_overrides.clear()


def test_cta01_otra_agencia_denegada(monkeypatch):
    rep_conn = _FakeRepConn(
        cuentas_bd=[
            {
                "id_cuenta": 20,
                "numero_cuenta": "1002000001",
                "id_cliente": 8,
                "id_producto": 1,
                "id_agencia": "002",
                "tipo_cuenta": "Ahorro",
                "saldo": Decimal("50.00"),
                "saldo_retenido": Decimal("0.00"),
                "estado": "Activa",
            }
        ]
    )
    client = _configurar_entorno(monkeypatch, rep_conn)
    try:
        simular_sesion(
            app,
            replace(
                USUARIO,
                roles=("ASESOR",),
                permisos=(),
                id_agencia="001",
                id_agencias=("001",),
            ),
        )
        r = client.post(
            "/api/v1/reportes/CTA-01/vista",
            json={
                "filtros": {
                    "cuenta": 20,
                    "desde": "2026-11-01",
                    "hasta": "2026-11-30",
                },
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r.status_code == 404
        assert r.json()["code"] == "CUENTA_NO_ENCONTRADA"

        simular_sesion(
            app,
            replace(
                USUARIO,
                roles=("ASESOR",),
                permisos=(),
                id_agencia="002",
                id_agencias=("001",),
            ),
        )
        r_forb = client.post(
            "/api/v1/reportes/CTA-01/vista",
            json={
                "filtros": {
                    "cuenta": 20,
                    "desde": "2026-11-01",
                    "hasta": "2026-11-30",
                },
                "page": 1,
                "pageSize": 25,
            },
        )
        assert r_forb.status_code == 403
        assert r_forb.json()["code"] == "SIN_ACCESO_AGENCIA"
    finally:
        app.dependency_overrides.clear()


def test_cta02_umbrales_exclusion_judicial_y_total_igual_detalle(monkeypatch):
    rep_conn = _FakeRepConn(
        inmovilizadas=[
            # 1) Saldo <= 115 (25% de 460) con > 5 años -> INCLUIDA
            {
                "IdCuenta": 1,
                "NumeroCuenta": "0012345672",
                "IdAgencia": "001",
                "Saldo": Decimal("100.00"),
                "Identificacion": "1712345678",
                "Cliente": "Ana Perez",
                "FechaBase": date(2020, 12, 1),
                "FechaReactivacion": None,
                "MontoJudicial": Decimal("0.00"),
            },
            # 2) Saldo <= 115 con exactamente 5 años -> EXCLUIDA
            {
                "IdCuenta": 2,
                "NumeroCuenta": "CTA-EXACTA",
                "IdAgencia": "001",
                "Saldo": Decimal("100.00"),
                "Identificacion": "1799999999",
                "Cliente": "Luis Gomez",
                "FechaBase": date(2021, 12, 3),
                "FechaReactivacion": None,
                "MontoJudicial": Decimal("0.00"),
            },
            # 3) Saldo > 115 con 7 años (<= 10) -> EXCLUIDA
            {
                "IdCuenta": 3,
                "NumeroCuenta": "CTA-MEDIA",
                "IdAgencia": "001",
                "Saldo": Decimal("200.00"),
                "Identificacion": "1788888888",
                "Cliente": "Maria Vera",
                "FechaBase": date(2019, 1, 1),
                "FechaReactivacion": None,
                "MontoJudicial": Decimal("0.00"),
            },
            # 4) Saldo > 115 con > 10 años -> INCLUIDA
            {
                "IdCuenta": 4,
                "NumeroCuenta": "0012345670",
                "IdAgencia": "001",
                "Saldo": Decimal("250.00"),
                "Identificacion": "1711112222",
                "Cliente": "Carlos Ruiz",
                "FechaBase": date(2015, 6, 15),
                "FechaReactivacion": None,
                "MontoJudicial": Decimal("0.00"),
            },
            # 5) Saldo 150 - retención judicial 100 = 50 <= 115 con > 5 años -> INCLUIDA con 50.00
            {
                "IdCuenta": 5,
                "NumeroCuenta": "0012345671",
                "IdAgencia": "001",
                "Saldo": Decimal("150.00"),
                "Identificacion": "1733334444",
                "Cliente": "Elena Diaz",
                "FechaBase": date(2020, 5, 1),
                "FechaReactivacion": None,
                "MontoJudicial": Decimal("100.00"),
            },
            # 6) Saldo 100 - retención judicial 100 = 0 -> OMITIDA
            {
                "IdCuenta": 6,
                "NumeroCuenta": "CTA-JUD-TOTAL",
                "IdAgencia": "001",
                "Saldo": Decimal("100.00"),
                "Identificacion": "1755556666",
                "Cliente": "Jorge Mora",
                "FechaBase": date(2014, 1, 1),
                "FechaReactivacion": None,
                "MontoJudicial": Decimal("100.00"),
            },
            # 7) Reactivada hace 2 años -> EXCLUIDA
            {
                "IdCuenta": 7,
                "NumeroCuenta": "CTA-REACTIVADA",
                "IdAgencia": "001",
                "Saldo": Decimal("80.00"),
                "Identificacion": "1777778888",
                "Cliente": "Rosa Paz",
                "FechaBase": date(2018, 1, 1),
                "FechaReactivacion": date(2024, 12, 1),
                "MontoJudicial": Decimal("0.00"),
            },
            # 8) Otra agencia -> filtrada para usuario no matriz
            {
                "IdCuenta": 8,
                "NumeroCuenta": "CTA-OTRA-AG",
                "IdAgencia": "002",
                "Saldo": Decimal("90.00"),
                "Identificacion": "1700001111",
                "Cliente": "Pedro Sol",
                "FechaBase": date(2019, 1, 1),
                "FechaReactivacion": None,
                "MontoJudicial": Decimal("0.00"),
            },
        ]
    )
    client = _configurar_entorno(monkeypatch, rep_conn, matriz=False)
    try:
        simular_sesion(
            app,
            replace(
                USUARIO,
                roles=("CONTADOR",),
                permisos=(),
                id_agencia="001",
                id_agencias=("001",),
            ),
        )
        r = client.post(
            "/api/v1/reportes/CTA-02/vista",
            json={"filtros": {"corte": "2026-12-03"}, "page": 1, "pageSize": 25},
        )
        assert r.status_code == 200
        cuerpo = r.json()
        items = cuerpo["items"]
        assert [i["cuenta"] for i in items] == [
            "******5670",
            "******5671",
            "******5672",
        ]
        assert items[0]["identificacion"] == "******2222"
        assert Decimal(str(items[1]["saldo"])) == Decimal("50.00")

        suma_detalle = sum(Decimal(str(i["saldo"])) for i in items)
        assert Decimal(str(cuerpo["totales"]["saldo"])) == suma_detalle
        assert suma_detalle == Decimal("400.00")
    finally:
        app.dependency_overrides.clear()


def test_cta02_parametro_faltante_devuelve_503(monkeypatch):
    rep_conn = _FakeRepConn(valores_param={10: "5", 11: "10", 12: "25"})
    client = _configurar_entorno(monkeypatch, rep_conn)
    try:
        simular_sesion(
            app,
            replace(USUARIO, roles=("CONTADOR",), permisos=(), id_agencia="001"),
        )
        r = client.post(
            "/api/v1/reportes/CTA-02/vista",
            json={"filtros": {"corte": "2026-12-03"}, "page": 1, "pageSize": 25},
        )
        assert r.status_code == 503
        assert r.json()["code"] == "PARAMETRO_INVALIDO"
    finally:
        app.dependency_overrides.clear()


def test_cta01_y_cta02_exportacion_attachment_no_store(monkeypatch):
    # REQ cruce K-DAT-06
    # REQ asvs 14.2.6
    rep_conn = _FakeRepConn(
        cuentas_bd=[
            {
                "id_cuenta": 10,
                "numero_cuenta": "0012345678",
                "id_cliente": 5,
                "id_producto": 1,
                "id_agencia": "001",
                "tipo_cuenta": "Ahorro",
                "saldo": Decimal("100.00"),
                "saldo_retenido": Decimal("0.00"),
                "estado": "Activa",
            }
        ],
        saldo_anterior=Decimal("100.00"),
    )
    client = _configurar_entorno(monkeypatch, rep_conn, matriz=True)
    try:
        simular_sesion(
            app,
            replace(
                USUARIO,
                roles=("CAJERO",),
                permisos=("org-exportar",),
                id_agencia="001",
            ),
        )
        r_csv = client.post(
            "/api/v1/reportes/CTA-01/exportacion?formato=CSV",
            json={
                "filtros": {
                    "cuenta": 10,
                    "desde": "2026-11-01",
                    "hasta": "2026-11-30",
                }
            },
        )
        assert r_csv.status_code == 200
        assert b"******5678" in r_csv.content and b"0012345678" not in r_csv.content
        from io import BytesIO

        from pypdf import PdfReader

        estado = client.post(
            "/api/v1/reportes/CTA-01/exportacion?formato=PDF",
            json={
                "filtros": {"cuenta": 10, "desde": "2026-11-01", "hasta": "2026-11-30"}
            },
        )
        texto = "".join(
            p.extract_text() for p in PdfReader(BytesIO(estado.content)).pages
        )
        assert "******5678" in texto and "0012345678" not in texto
        assert r_csv.headers["content-disposition"].startswith(
            'attachment; filename="CTA-01_'
        )
        assert r_csv.headers["cache-control"] == "no-store"

        simular_sesion(
            app,
            replace(
                USUARIO,
                roles=("SUPERVISOR",),
                permisos=("org-exportar",),
                id_agencia="001",
            ),
        )
        r_pdf = client.post(
            "/api/v1/reportes/CTA-02/exportacion?formato=PDF",
            json={"filtros": {"corte": "2026-12-03"}},
        )
        assert r_pdf.status_code == 200
        assert r_pdf.headers["content-disposition"].startswith(
            'attachment; filename="CTA-02_'
        )
        assert r_pdf.headers["cache-control"] == "no-store"
    finally:
        app.dependency_overrides.clear()
