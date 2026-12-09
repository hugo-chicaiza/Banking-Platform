"""CAT-08 · /catalogos/canales con SIS sin modo, contra SQL Server (base desechable)."""

import os
from collections.abc import Iterator
from contextlib import closing
from uuid import uuid4

import pyodbc
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine
from sqlalchemy.pool import NullPool

from app.core.database.db import cooperativa
from app.main import app
from tests.integration.test_e112_sql_local import conectar
from tests.sesion import simular_sesion

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CATALOGOS_SQL_LOCAL") != "1", reason="Laboratorio SQL Server local"
)
# Canal.Canal como en CooperativaDB, con la restricción que admite el modo NULL.
TABLA = """
CREATE TABLE Canal.Canal (
    IdCanal int IDENTITY PRIMARY KEY,
    CodigoCanal varchar(10) NOT NULL UNIQUE,
    NombreCanal varchar(50) NOT NULL,
    Descripcion varchar(200) NOT NULL,
    RequiereTarjeta bit NOT NULL,
    RequierePin bit NOT NULL,
    RequiereTerminal bit NOT NULL,
    ModoDigitalPresencial varchar(12) NULL CONSTRAINT CK_Canal_ModoDigitalPresencial
        CHECK (ModoDigitalPresencial IS NULL
               OR ModoDigitalPresencial IN ('Digital', 'Presencial', 'Ambos')),
    RequiereJornadaCaja bit NOT NULL,
    Estado char(1) NOT NULL,
    FechaCreacion datetime2 NOT NULL DEFAULT SYSDATETIME()
)"""
CANALES = """
INSERT Canal.Canal (CodigoCanal, NombreCanal, Descripcion, RequiereTarjeta, RequierePin,
    RequiereTerminal, ModoDigitalPresencial, RequiereJornadaCaja, Estado) VALUES
    ('VENT', 'Ventanilla', 'Ventanilla', 0, 0, 0, 'Presencial', 1, 'A'),
    ('ATM', 'Cajero automático', 'Cajeros', 1, 1, 1, 'Presencial', 0, 'A'),
    ('APP', 'Banca móvil', 'Aplicación', 0, 0, 0, 'Digital', 0, 'A'),
    ('OLD', 'Canal retirado', 'Inactivo', 0, 0, 0, 'Ambos', 0, 'I')"""
# Las mismas columnas que inserta 202612011400_e7401_operaciones_canal: sin modo.
SIS = """
INSERT Canal.Canal (CodigoCanal, NombreCanal, Descripcion, RequiereTarjeta, RequierePin,
    RequiereTerminal, RequiereJornadaCaja, Estado)
VALUES ('SIS', 'Procesos internos', 'Operaciones internas del sistema', 0, 0, 0, 0, 'A')"""


@pytest.fixture
def cliente() -> Iterator[TestClient]:
    base = "E7Canales_Test_" + uuid4().hex
    with closing(conectar("master")) as master:
        master.execute(f"CREATE DATABASE [{base}]")
        try:
            with closing(conectar(base)) as db:
                db.execute("CREATE SCHEMA Canal")
                for sentencia in (TABLA, CANALES, SIS):
                    db.execute(sentencia)
            motor = create_engine(
                "mssql+pyodbc://", creator=lambda: conectar(base), poolclass=NullPool
            )

            def conexion() -> Iterator[Connection]:
                with motor.connect() as conn:
                    yield conn

            app.dependency_overrides[cooperativa] = conexion
            simular_sesion(app)
            yield TestClient(app)
        finally:
            app.dependency_overrides.clear()
            master.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{base}]")


def test_sis_sin_modo_aparece_en_el_catalogo(cliente: TestClient) -> None:
    r = cliente.get("/api/v1/catalogos/canales")
    assert r.status_code == 200
    assert [(c["codigoCanal"], c["modo"]) for c in r.json()] == [
        ("APP", "Digital"),
        ("ATM", "Presencial"),
        ("SIS", None),
        ("VENT", "Presencial"),
    ]


def test_la_base_sigue_rechazando_un_modo_desconocido(cliente: TestClient) -> None:
    conn = app.dependency_overrides[cooperativa]()
    db = next(conn).connection.dbapi_connection
    with pytest.raises(pyodbc.IntegrityError, match="CK_Canal_ModoDigitalPresencial"):
        db.cursor().execute(
            "INSERT Canal.Canal (CodigoCanal, NombreCanal, Descripcion, RequiereTarjeta,"
            " RequierePin, RequiereTerminal, ModoDigitalPresencial, RequiereJornadaCaja,"
            " Estado) VALUES ('X', 'X', 'X', 0, 0, 0, 'Otro', 0, 'A')"
        )
