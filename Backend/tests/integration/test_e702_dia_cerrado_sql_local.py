"""E7-02: la apertura de caja y el cierre del día no se cruzan (base desechable)."""

import os
from collections.abc import Iterator
from contextlib import closing
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.modules.contabilidad.cierre_diario_repository import bloquear_dia
from tests.integration.test_e112_sql_local import conectar

pytestmark = pytest.mark.skipif(
    os.getenv("E702_SQL_LOCAL") != "1", reason="Laboratorio SQL Server local"
)
CERRAR = text(
    "INSERT Contabilidad.CierreDiario (IdFechaContable, Estado) VALUES (:id, 'CERRADO')"
)


@pytest.fixture
def motor() -> Iterator[Engine]:
    base = "E702_Test_" + uuid4().hex
    with closing(conectar("master")) as master:
        master.execute(f"CREATE DATABASE [{base}]")
        try:
            with closing(conectar(base)) as db:
                db.execute("CREATE SCHEMA Contabilidad")
                db.execute(
                    "CREATE TABLE Contabilidad.CierreDiario"
                    " (IdFechaContable int PRIMARY KEY, Estado varchar(12) NOT NULL)"
                )

            def abrir():
                conexion = conectar(base)
                conexion.autocommit = False
                return conexion

            yield create_engine("mssql+pyodbc://", creator=abrir, poolclass=NullPool)
        finally:
            master.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{base}]")


def test_el_cierre_espera_a_la_apertura(motor: Engine) -> None:
    with motor.connect() as apertura, motor.connect() as cierre:
        assert bloquear_dia(apertura, 1) is None
        cierre.execute(text("SET LOCK_TIMEOUT 500"))
        with pytest.raises(DBAPIError, match="1222"):
            cierre.execute(CERRAR, {"id": 1})
        cierre.rollback()
        apertura.commit()
        cierre.execute(CERRAR, {"id": 1})
        cierre.commit()
        assert bloquear_dia(apertura, 1) == "CERRADO"
        apertura.rollback()
