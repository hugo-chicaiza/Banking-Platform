"""Vigencias de motivos de estado con HTTP y SQL Server local desechable."""

import os
from collections.abc import Iterator
from contextlib import closing
from datetime import date
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine
from sqlalchemy.pool import NullPool

from app.core.database.db import cooperativa
from app.modules.catalogos import router as catalogos
from app.modules.tarjetas.repository import motivo_estado
from tests.sesion import simular_sesion

pytestmark = pytest.mark.skipif(
    os.environ.get("PAR_I02_SQL_LOCAL") != "1",
    reason="Requiere SQL Server aislado en 127.0.0.1:11435.",
)
MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612311030_par_i02_vigencia_motivos_estado.up.sql"
)


def test_consulta_excluye_motivos_no_vigentes_y_conserva_el_historico(monkeypatch):
    clave = os.environ["PAR_I02_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;DATABASE="
    )
    nombre = f"BankingPARMotivos_{uuid4().hex}"

    def conectar(base: str):
        return pyodbc.connect(cadena + base, autocommit=True, timeout=8)

    with closing(conectar("master")) as master:
        master.execute(f"CREATE DATABASE [{nombre}]")
        motor = create_engine(
            "mssql+pyodbc://", creator=lambda: conectar(nombre), poolclass=NullPool
        )
        try:
            with closing(conectar(nombre)) as db:
                _preparar(db, nombre)

            def conexion() -> Iterator[Connection]:
                with motor.connect() as conn:
                    yield conn

            app = FastAPI()
            app.include_router(catalogos.router)
            app.dependency_overrides[cooperativa] = conexion
            monkeypatch.setattr(catalogos, "hoy", lambda: date(2026, 12, 31))
            with TestClient(app) as cliente:
                ruta = "/catalogos/motivos-estado-tarjeta/vigentes"
                assert cliente.get(ruta).status_code == 401
                simular_sesion(app)
                vigente = cliente.get(ruta)
                assert vigente.status_code == 200, vigente.text
                assert vigente.json() == ["ROBO", "SOSPECHA_FRAUDE"]
                assert vigente.headers["cache-control"] == "no-store"

            with motor.connect() as conn:
                assert motivo_estado(conn, "PEDIDO_CLIENTE") == {
                    "permite_desbloqueo": True
                }
        finally:
            motor.dispose()
            master.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{nombre}]")


def _preparar(db: pyodbc.Connection, nombre: str) -> None:
    db.execute("EXEC sys.sp_set_session_context N'migration_database',?", nombre)
    db.execute("CREATE SCHEMA Catalogo")
    db.execute("""
        CREATE TABLE Catalogo.MotivoEstadoCuenta (
            Codigo varchar(30) PRIMARY KEY, Nombre nvarchar(80) NOT NULL, Estado char(1) NOT NULL
        );
        CREATE TABLE Catalogo.MotivoEstadoTarjeta (
            Codigo varchar(30) PRIMARY KEY, Nombre nvarchar(80) NOT NULL,
            Estado char(1) NOT NULL, PermiteDesbloqueo bit NOT NULL
        );
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
           @level0type=N'SCHEMA', @level0name=N'Catalogo',
           @level1type=N'TABLE', @level1name=N'MotivoEstadoCuenta';
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
           @level0type=N'SCHEMA', @level0name=N'Catalogo',
           @level1type=N'TABLE', @level1name=N'MotivoEstadoTarjeta';
        INSERT Catalogo.MotivoEstadoCuenta VALUES ('REACTIVADA', N'Reactivada', 'A');
        INSERT Catalogo.MotivoEstadoTarjeta VALUES
            ('ROBO', N'Robo', 'A', 0), ('PERDIDA', N'Pérdida', 'A', 0),
            ('SOSPECHA_FRAUDE', N'Sospecha de fraude', 'A', 1),
            ('PEDIDO_CLIENTE', N'Pedido del cliente', 'A', 1), ('OTRA', N'Otra', 'I', 1);
    """)
    up = MIGRACION.read_text(encoding="utf-8")
    db.execute(up)
    db.execute(up)
    db.execute("""
        UPDATE Catalogo.MotivoEstadoTarjeta SET VigenciaDesde='20270101' WHERE Codigo='PERDIDA';
        UPDATE Catalogo.MotivoEstadoTarjeta SET VigenciaHasta='20261230' WHERE Codigo='PEDIDO_CLIENTE';
        UPDATE Catalogo.MotivoEstadoTarjeta
            SET VigenciaDesde='20261231', VigenciaHasta='20261231' WHERE Codigo='SOSPECHA_FRAUDE';
    """)
    assert (
        db.execute(
            "SELECT Nombre FROM Catalogo.MotivoEstadoCuenta WHERE Codigo='REACTIVADA'"
        ).fetchval()
        == "Reactivada"
    )
    with pytest.raises(pyodbc.IntegrityError, match="CK_MotivoEstadoCuenta_Vigencia"):
        db.execute(
            "UPDATE Catalogo.MotivoEstadoCuenta SET VigenciaDesde='20261231', VigenciaHasta='20261230'"
        )
