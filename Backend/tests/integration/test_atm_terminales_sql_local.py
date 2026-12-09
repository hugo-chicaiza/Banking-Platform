"""E10-02 · GET /atm/terminales contra SQL Server (base desechable): orden y paginación."""

import os
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine
from sqlalchemy.pool import NullPool

from app.core.database.db import cooperativa
from app.main import app
from tests.integration.test_e112_sql_local import conectar
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("ATM_TERMINALES_SQL_LOCAL") != "1", reason="Laboratorio SQL Server local"
)
RUTA = "/api/v1/atm/terminales"
# ATM.ATM como en CooperativaDB (sin las claves foráneas, que esta consulta no usa).
TABLA = """
CREATE TABLE ATM.ATM (
    IdATM int IDENTITY PRIMARY KEY,
    CodigoATM char(8) NOT NULL UNIQUE,
    CodigoAdquirente varchar(11) NOT NULL,
    TipoTerminal varchar(10) NOT NULL CHECK (TipoTerminal IN ('ATM', 'POS', 'Kiosco')),
    IdCanal int NOT NULL,
    IdAgencia char(3) NULL,
    Ubicacion varchar(200) NULL,
    NumeroSerieATM varchar(50) NULL,
    Estado char(1) NOT NULL DEFAULT 'A' CHECK (Estado IN ('A', 'I', 'M')),
    FechaInstalacion date NOT NULL,
    FechaRegistro datetime2 NOT NULL DEFAULT SYSDATETIME(),
    FechaUltimoMantenimiento datetime2 NULL,
    FechaActual date NULL
)"""
# 23 terminales: el código no sigue al IdATM y hay empates de estado y de fecha.
TERMINALES = [
    (
        f"T{(i * 7) % 23:07d}",
        ("001", "002", None)[i % 3],
        "AIM"[i % 3 if i % 4 else 0],
        date(2026, 1, 1) + timedelta(days=(i % 5) * 10),
    )
    for i in range(23)
]
CAMPOS = {
    "idATM": "idATM",
    "codigoATM": "codigoATM",
    "estado": "estado",
    "fechaInstalacion": "fechaInstalacion",
}


@pytest.fixture(scope="module")
def motor() -> Iterator[Any]:
    base = "E10Terminales_Test_" + uuid4().hex
    with closing(conectar("master")) as master:
        master.execute(f"CREATE DATABASE [{base}]")
        try:
            with closing(conectar(base)) as db:
                db.execute("CREATE SCHEMA ATM")
                db.execute(TABLA)
                db.cursor().executemany(
                    "INSERT ATM.ATM (CodigoATM, CodigoAdquirente, TipoTerminal, IdCanal,"
                    " IdAgencia, Estado, FechaInstalacion)"
                    " VALUES (?, '17900000001', 'ATM', 2, ?, ?, ?)",
                    TERMINALES,
                )
            yield create_engine(
                "mssql+pyodbc://", creator=lambda: conectar(base), poolclass=NullPool
            )
        finally:
            master.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{base}]")


@pytest.fixture
def cliente(motor: Any) -> Iterator[TestClient]:
    def conexion() -> Iterator[Connection]:
        with motor.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    simular_sesion(app, usuario_con_roles("ADMIN"))
    yield TestClient(app)
    app.dependency_overrides.clear()


def _todas(cliente: TestClient, sort: str | None, page_size: int = 100) -> list[dict]:
    filas: list[dict] = []
    page = 1
    while True:
        params: dict[str, Any] = {"page": page, "pageSize": page_size}
        if sort:
            params["sort"] = sort
        r = cliente.get(RUTA, params=params)
        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert cuerpo["total"] == len(TERMINALES)
        filas += cuerpo["items"]
        if page * page_size >= cuerpo["total"]:
            return filas
        page += 1


def _esperado(filas: list[dict], campo: str, desc: bool) -> list[int]:
    # El criterio pedido y, en los empates, IdATM ascendente.
    por_id = sorted(filas, key=lambda f: f["idATM"])
    return [f["idATM"] for f in sorted(por_id, key=lambda f: f[campo], reverse=desc)]


@pytest.mark.parametrize("sentido", ["", ",asc", ",desc"])
@pytest.mark.parametrize("campo", list(CAMPOS))
def test_cada_orden_admitido(cliente: TestClient, campo: str, sentido: str) -> None:
    filas = _todas(cliente, campo + sentido)
    assert [f["idATM"] for f in filas] == _esperado(
        filas, CAMPOS[campo], sentido == ",desc"
    )


def test_orden_por_defecto(cliente: TestClient) -> None:
    filas = _todas(cliente, None)
    assert [f["idATM"] for f in filas] == list(range(1, len(TERMINALES) + 1))


@pytest.mark.parametrize("sort", ["idATM,desc", "estado,asc", "fechaInstalacion,desc"])
def test_las_paginas_no_repiten_ni_omiten(cliente: TestClient, sort: str) -> None:
    completa = [f["idATM"] for f in _todas(cliente, sort)]
    paginada = [f["idATM"] for f in _todas(cliente, sort, page_size=4)]
    assert paginada == completa
    assert sorted(paginada) == list(range(1, len(TERMINALES) + 1))


def test_filtros_y_alcance_de_agencia(cliente: TestClient) -> None:
    r = cliente.get(RUTA, params={"idAgencia": "002", "estado": "A", "sort": "idATM"})
    assert r.status_code == 200
    esperados = [
        i + 1 for i, t in enumerate(TERMINALES) if t[1] == "002" and t[2] == "A"
    ]
    assert [f["idATM"] for f in r.json()["items"]] == esperados

    supervisor = replace(usuario_con_roles("SUPERVISOR"), id_agencias=("001",))
    simular_sesion(app, supervisor)
    r = cliente.get(RUTA, params={"sort": "codigoATM,desc"})
    assert r.status_code == 200
    assert {f["idAgencia"] for f in r.json()["items"]} == {"001"}
    assert r.json()["total"] == sum(t[1] == "001" for t in TERMINALES)


@pytest.mark.parametrize(
    ("guardado", "esperado"),
    [
        ("2026-12-01T00:00:00", "2026-12-01"),
        ("2026-12-01T10:30:00", "2026-12-01"),
        ("2026-12-01T23:59:59.9999999", "2026-12-01"),
        (None, None),
    ],
)
def test_ultimo_mantenimiento_se_lee_como_fecha(
    cliente: TestClient, motor: Any, guardado: str | None, esperado: str | None
) -> None:
    """La columna es datetime2: la hora no rompe el listado ni el detalle ni se guarda."""
    sql = "UPDATE ATM.ATM SET FechaUltimoMantenimiento = ? WHERE IdATM = 1"
    leer = "SELECT CONVERT(varchar(27), FechaUltimoMantenimiento, 126) FROM ATM.ATM"
    with closing(motor.raw_connection()) as db:
        db.cursor().execute(sql, guardado)
        db.commit()
        try:
            r = cliente.get(RUTA, params={"sort": "idATM", "pageSize": 1})
            assert r.status_code == 200, r.text
            assert r.json()["items"][0]["fechaUltimoMantenimiento"] == esperado
            r = cliente.get(f"{RUTA}/1")
            assert r.status_code == 200, r.text
            assert r.json()["fechaUltimoMantenimiento"] == esperado
            # Solo cambia lo que se lee: el valor guardado conserva su hora.
            guardado_ahora = db.cursor().execute(leer + " WHERE IdATM = 1").fetchval()
            assert guardado_ahora == guardado
        finally:
            db.cursor().execute(sql, None)
            db.commit()
