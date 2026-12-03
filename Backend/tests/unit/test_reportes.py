"""Pruebas unitarias del motor de reportes (E8-03)."""

import json
import re
import zlib
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.pdf import Institucion
from app.main import app
from app.modules.reportes import definicion, service
from app.modules.reportes import repository as repo
from app.modules.reportes.definicion import Columna, Definicion, Filtro
from tests.sesion import USUARIO, simular_sesion

_FILA_TEST: dict[str, Any] = {
    "Codigo": "TEST",
    "Nombre": "Reporte de Prueba",
    "Modulo": "Clientes",
    "Roles": "CONTADOR,AUDITOR",
    "RangoMaximoDias": 30,
    "FilasMaximas": 100,
    "Formatos": "CSV,PDF",
    "Estado": "A",
}

_FILAS_BASE: list[dict[str, Any]] = [
    {
        "Id": 1,
        "Fecha": date(2026, 11, 1),
        "Agencia": "001",
        "Documento": "1712345678",
        "Tarjeta": "4532123456789012",
        "Nombre": "=SUMA(A1:A2)",
        "Monto": Decimal("100.50"),
    },
    {
        "Id": 2,
        "Fecha": date(2026, 11, 2),
        "Agencia": "001",
        "Documento": "0998765432",
        "Tarjeta": "5412345678901234",
        "Nombre": "+cmd",
        "Monto": Decimal("250.25"),
    },
    {
        "Id": 3,
        "Fecha": date(2026, 11, 3),
        "Agencia": "001",
        "Documento": "1102233445",
        "Tarjeta": "4111111111111111",
        "Nombre": "-1+1",
        "Monto": Decimal("49.25"),
    },
    {
        "Id": 4,
        "Fecha": date(2026, 11, 4),
        "Agencia": "001",
        "Documento": "0102030405",
        "Tarjeta": "4000001234569999",
        "Nombre": "@correo",
        "Monto": Decimal("100.00"),
    },
]


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> "_FakeResult":
        return self

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def one(self) -> dict[str, Any]:
        return self._rows[0]


class _FakeCoopConn:
    def __init__(self, filas_def: list[dict[str, Any]] | None = None) -> None:
        self._filas_def = [_FILA_TEST] if filas_def is None else filas_def

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        if "FROM Reportes.Definicion" in sql and "WHERE Codigo = :codigo" in sql:
            codigo = (params or {}).get("codigo")
            return _FakeResult([f for f in self._filas_def if f["Codigo"] == codigo])
        if "FROM Reportes.Definicion" in sql:
            return _FakeResult([f for f in self._filas_def if f["Estado"] == "A"])
        return _FakeResult([])


class _FakeRepConn:
    def __init__(self, datos: list[dict[str, Any]]) -> None:
        self._datos = datos
        self.rolled_back = False

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        p = params or {}
        agencias = p.get("_agencias_permitidas")
        filtrados = [
            f for f in self._datos if agencias is None or f["Agencia"] in agencias
        ]
        if "COUNT(*) AS total_filas" in sql:
            total_monto = sum((f["Monto"] for f in filtrados), Decimal(0))
            return _FakeResult(
                [{"total_filas": len(filtrados), "_tot_Monto": total_monto}]
            )
        if "OFFSET :_offset ROWS FETCH NEXT :_limit ROWS ONLY" in sql:
            offset = int(p.get("_offset", 0))
            limit = int(p.get("_limit", 25))
            return _FakeResult(filtrados[offset : offset + limit])
        if "SELECT TOP (:_top_limite)" in sql:
            top = int(p.get("_top_limite", len(filtrados)))
            return _FakeResult(filtrados[:top])
        return _FakeResult(filtrados)

    def rollback(self) -> None:
        self.rolled_back = True


@pytest.fixture(autouse=True)
def _registro_limpio():
    previo = dict(definicion._REGISTRO)
    definicion._REGISTRO.clear()
    yield
    definicion._REGISTRO.clear()
    definicion._REGISTRO.update(previo)


@pytest.fixture
def reporte_test() -> Definicion:
    return definicion.registrar(
        Definicion(
            codigo="TEST",
            base="cooperativa",
            sql=(
                "SELECT Id, Fecha, Agencia, Documento, Tarjeta, Nombre, Monto "
                "FROM Clientes.Tabla WHERE (:desde IS NULL OR Fecha >= :desde) "
                "AND (:hasta IS NULL OR Fecha <= :hasta)"
            ),
            columnas=(
                Columna("Id", "ID", "numero"),
                Columna("Fecha", "Fecha", "fecha"),
                Columna("Agencia", "Agencia", "texto"),
                Columna(
                    "Documento",
                    "Documento",
                    "texto",
                    sensible="documento",
                    permiso_completo="rep-doc-completo",
                ),
                Columna("Tarjeta", "Tarjeta", "texto", sensible="tarjeta"),
                Columna("Nombre", "Nombre", "texto"),
                Columna("Monto", "Monto", "numero", total=True),
            ),
            filtros=(
                Filtro("desde", "Desde", "fecha", obligatorio=False),
                Filtro("hasta", "Hasta", "fecha", obligatorio=False),
                Filtro(
                    "documento",
                    "Documento",
                    "texto",
                    obligatorio=False,
                    identificador=True,
                ),
            ),
            orden=("Fecha", "Id"),
            filtro_desde="desde",
            filtro_hasta="hasta",
            columna_agencia="Agencia",
        )
    )


@pytest.fixture
def entorno(monkeypatch, reporte_test):
    ejecuciones: list[dict[str, Any]] = []
    rep_conn = _FakeRepConn(_FILAS_BASE)
    coop_conn = _FakeCoopConn()

    @contextmanager
    def fake_conexion(_base: str):
        yield rep_conn

    monkeypatch.setattr(repo, "conexion_reportes", fake_conexion)
    monkeypatch.setattr(
        repo, "registrar_ejecucion", lambda **kw: ejecuciones.append(kw)
    )
    monkeypatch.setattr(service, "es_matriz_activa", lambda _ag: True)
    monkeypatch.setattr(
        service.general,
        "valor",
        lambda _c, clave, _f: 50000 if clave == "REP_FILAS_MAX_CSV" else 2000,
    )
    monkeypatch.setattr(
        service.pdf_tool,
        "institucion_actual",
        lambda _c: Institucion(nombre="Cooperativa Enquo", ruc="1790000000001"),
    )
    app.dependency_overrides[cooperativa] = lambda: coop_conn
    yield TestClient(app), ejecuciones, rep_conn
    app.dependency_overrides.clear()


def _texto_pdf(contenido: bytes) -> str:
    partes: list[str] = []
    for bloque in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", contenido, re.DOTALL):
        try:
            descomprimido = zlib.decompress(bloque)
        except zlib.error:
            descomprimido = bloque
        partes.append(descomprimido.decode("latin-1", errors="ignore"))
    return "\n".join(partes)


def test_sin_permiso_no_lista_y_devuelve_403(entorno):
    client, _ejecuciones, _ = entorno
    sin_permiso = replace(USUARIO, roles=("CAJERO",), permisos=())
    simular_sesion(app, sin_permiso)

    r_lista = client.get("/api/v1/reportes")
    assert r_lista.status_code == 200
    assert r_lista.json() == []

    r_vista = client.post(
        "/api/v1/reportes/TEST/vista", json={"filtros": {}, "page": 1, "pageSize": 10}
    )
    assert r_vista.status_code == 403
    assert r_vista.json()["code"] == "SIN_PERMISO"


def test_rango_excedido_rechaza_con_limite(entorno):
    client, ejecuciones, _ = entorno
    simular_sesion(
        app, replace(USUARIO, roles=("CONTADOR",), permisos=("org-exportar",))
    )

    r = client.post(
        "/api/v1/reportes/TEST/vista",
        json={
            "filtros": {"desde": "2026-01-01", "hasta": "2026-03-15"},
            "page": 1,
            "pageSize": 10,
        },
    )
    assert r.status_code == 422
    cuerpo = r.json()
    assert cuerpo["code"] == "RANGO_EXCEDIDO"
    assert "30" in cuerpo["detail"]
    assert ejecuciones[-1]["resultado"] == "Rechazado"


def test_encabezados_exportacion_attachment_no_store_y_nombre_generado(entorno):
    client, _ejecuciones, _ = entorno
    simular_sesion(
        app, replace(USUARIO, roles=("CONTADOR",), permisos=("org-exportar",))
    )

    r = client.post(
        "/api/v1/reportes/TEST/exportacion?formato=CSV",
        json={"filtros": {}},
    )
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"
    disp = r.headers["content-disposition"]
    assert disp.startswith('attachment; filename="TEST_')
    assert disp.endswith('.csv"')


def test_csv_neutraliza_formulas_y_lleva_bom(entorno):
    client, _ejecuciones, _ = entorno
    simular_sesion(
        app, replace(USUARIO, roles=("CONTADOR",), permisos=("org-exportar",))
    )

    r = client.post(
        "/api/v1/reportes/TEST/exportacion?formato=CSV",
        json={"filtros": {}},
    )
    assert r.status_code == 200
    assert r.content.startswith(b"\xef\xbb\xbf")
    texto = r.content.decode("utf-8-sig")
    for peligroso in ("'=SUMA(A1:A2)", "'+cmd", "'-1+1", "'@correo"):
        assert peligroso in texto


def test_enmascarado_identico_en_vista_csv_y_pdf(entorno):
    client, _ejecuciones, _ = entorno
    simular_sesion(
        app, replace(USUARIO, roles=("CONTADOR",), permisos=("org-exportar",))
    )

    r_vista = client.post(
        "/api/v1/reportes/TEST/vista",
        json={"filtros": {}, "page": 1, "pageSize": 10},
    )
    assert r_vista.status_code == 200
    fila = r_vista.json()["items"][0]
    doc_esperado = "******5678"
    tar_esperada = "453212******9012"
    assert fila["Documento"] == doc_esperado
    assert fila["Tarjeta"] == tar_esperada

    r_csv = client.post(
        "/api/v1/reportes/TEST/exportacion?formato=CSV", json={"filtros": {}}
    )
    texto_csv = r_csv.content.decode("utf-8-sig")
    assert doc_esperado in texto_csv
    assert tar_esperada in texto_csv
    assert "1712345678" not in texto_csv
    assert "4532123456789012" not in texto_csv

    r_pdf = client.post(
        "/api/v1/reportes/TEST/exportacion?formato=PDF", json={"filtros": {}}
    )
    texto_pdf = _texto_pdf(r_pdf.content)
    assert doc_esperado in texto_pdf
    # Una celda angosta parte el texto en varias líneas: se unen los fragmentos
    assert tar_esperada in "".join(re.findall(r"\((.*?)\) Tj", texto_pdf))
    assert "1712345678" not in texto_pdf
    assert "4532123456789012" not in texto_pdf


def test_registro_ejecucion_tiene_usuario_reporte_filtros_filas_y_formato(
    entorno, eventos_auditados
):
    client, ejecuciones, _ = entorno
    simular_sesion(
        app, replace(USUARIO, roles=("CONTADOR",), permisos=("org-exportar",))
    )

    r = client.post(
        "/api/v1/reportes/TEST/vista",
        json={"filtros": {"documento": "1712345678"}, "page": 1, "pageSize": 2},
    )
    assert r.status_code == 200
    assert len(ejecuciones) == 1
    reg = ejecuciones[0]
    assert reg["usuario_id"] == USUARIO.id_interno
    assert reg["codigo"] == "TEST"
    assert json.loads(reg["filtros_json"]) == {"documento": "******5678"}
    assert reg["filas"] == 2
    assert reg["formato"] == "Vista"
    assert reg["resultado"] == "Exitoso"
    assert eventos_auditados[-1].accion == "REP_EJECUCION"


def test_pdf_contiene_institucion_nombre_filtros_autor_y_paginas(entorno):
    client, _ejecuciones, _ = entorno
    simular_sesion(
        app, replace(USUARIO, roles=("CONTADOR",), permisos=("org-exportar",))
    )

    r = client.post(
        "/api/v1/reportes/TEST/exportacion?formato=PDF",
        json={"filtros": {"desde": "2026-11-01", "documento": "1712345678"}},
    )
    assert r.status_code == 200
    texto = _texto_pdf(r.content)
    assert "Cooperativa Enquo" in texto
    assert "Reporte de Prueba" in texto
    assert "******5678" in texto
    assert USUARIO.nombre in texto
    assert "Página 1 de" in texto


def test_dos_ejecuciones_identicas_y_totales_igual_suma_detalle(entorno):
    client, _ejecuciones, _ = entorno
    simular_sesion(
        app, replace(USUARIO, roles=("CONTADOR",), permisos=("org-exportar",))
    )

    cuerpo = {"filtros": {"desde": "2026-11-01"}, "page": 1, "pageSize": 10}
    r1 = client.post("/api/v1/reportes/TEST/vista", json=cuerpo)
    r2 = client.post("/api/v1/reportes/TEST/vista", json=cuerpo)
    assert r1.status_code == 200
    assert r2.status_code == 200
    d1, d2 = r1.json(), r2.json()
    assert d1["items"] == d2["items"]
    assert d1["totales"] == d2["totales"]
    suma_detalle = sum(Decimal(str(it["Monto"])) for it in d1["items"])
    assert Decimal(str(d1["totales"]["Monto"])) == suma_detalle


@pytest.mark.parametrize(
    "sql_malo",
    [
        "DELETE FROM Clientes.Cliente",
        "SELECT 1; DROP TABLE Clientes.Cliente",
        "SELECT * INTO Tmp FROM Clientes.Cliente",
        "SELECT 1 WHERE 1=1 EXEC sp_help",
    ],
)
def test_registro_rechaza_sql_no_select(sql_malo: str):
    with pytest.raises(ValueError):
        definicion.registrar(
            Definicion(
                codigo="MALO",
                base="cooperativa",
                sql=sql_malo,
                columnas=(Columna("Id", "ID", "numero"),),
                filtros=(),
                orden=("Id",),
            )
        )


def test_sin_org_exportar_ve_la_vista_pero_no_exporta(entorno):
    client, ejecuciones, _ = entorno
    simular_sesion(app, replace(USUARIO, roles=("CONTADOR",), permisos=()))

    assert (
        client.post("/api/v1/reportes/TEST/vista", json={"filtros": {}}).status_code
        == 200
    )
    r = client.post(
        "/api/v1/reportes/TEST/exportacion?formato=CSV", json={"filtros": {}}
    )
    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"
    assert [e["formato"] for e in ejecuciones] == ["Vista"]
