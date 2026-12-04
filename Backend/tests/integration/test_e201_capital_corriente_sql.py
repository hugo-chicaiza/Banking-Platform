"""Verifica la corrección E2-01 sobre SQL Server local desechable."""

import os
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("E201_CAPITAL_SQL_LOCAL") != "1", reason="Requiere SQL Server local"
)
MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612031620_e201_capital_corriente_solo_automatica"
)
PROTECCION = MIGRACION.with_name("202612031660_e201_proteger_capital_depositos")


def _conectar(base: str) -> pyodbc.Connection:
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        f"DATABASE={base};Trusted_Connection=yes;TrustServerCertificate=yes;",
        autocommit=True,
    )


def test_solo_automatica_alineada_y_reversible() -> None:
    base = f"E201_CAPITAL_{uuid4().hex}"
    with closing(_conectar("master")) as admin:
        admin.execute(f"CREATE DATABASE [{base}]")
        try:
            with closing(_conectar(base)) as conn:
                conn.execute("CREATE SCHEMA Contabilidad")
                conn.execute("""
                    CREATE TABLE Contabilidad.CuentasContables (
                        IdCuentaContable int PRIMARY KEY,
                        CodigoCuenta varchar(10) UNIQUE NOT NULL,
                        IdCuentaSuperior int NULL,
                        Estado bit NOT NULL, EsImputable bit NOT NULL,
                        SoloAutomatica bit NOT NULL, Saldo decimal(18,2) NOT NULL
                    );
                    INSERT Contabilidad.CuentasContables VALUES
                        (1,'210110',NULL,1,0,1,42.00),
                        (2,'21011005',1,1,1,0,42.00),
                        (3,'2105',NULL,1,1,0,23.00);
                """)
                up = MIGRACION.with_suffix(".up.sql").read_text(encoding="utf-8")
                down = MIGRACION.with_suffix(".down.sql").read_text(encoding="utf-8")

                def estado():
                    return [
                        (codigo, automatico, saldo)
                        for codigo, automatico, saldo in conn.execute("""
                            SELECT CodigoCuenta,SoloAutomatica,Saldo
                            FROM Contabilidad.CuentasContables ORDER BY IdCuentaContable
                        """)
                    ]

                previo = estado()
                with pytest.raises(pyodbc.Error, match="57897"):
                    conn.execute(up)
                conn.execute(
                    "EXEC sys.sp_set_session_context N'migration_database', ?", base
                )
                conn.execute(up)
                conn.execute(up)
                assert estado() == [previo[0], ("21011005", True, 42), previo[2]]
                conn.execute(down)
                conn.execute(down)
                assert estado() == previo

                conn.execute("""
                    UPDATE Contabilidad.CuentasContables SET SoloAutomatica=1
                    WHERE CodigoCuenta='21011005'
                """)
                preexistente = estado()
                conn.execute(up)
                conn.execute(down)
                assert estado() == preexistente

                conn.execute("""
                    INSERT Contabilidad.CuentasContables
                    VALUES (4,'2101100501',2,1,1,0,0);
                """)
                with pytest.raises(pyodbc.Error, match="57897"):
                    conn.execute(up)
                _verificar_altas_y_asignaciones(conn)
        finally:
            admin.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{base}]")


def _verificar_altas_y_asignaciones(conn: pyodbc.Connection) -> None:
    conn.execute("CREATE SCHEMA ProductosFinancieros")
    conn.execute("""
        CREATE TABLE ProductosFinancieros.TipoProducto (IdTipoProducto int PRIMARY KEY, Codigo varchar(30));
        CREATE TABLE Contabilidad.ClaseCuentaProducto (
            IdClase int PRIMARY KEY, IdTipoProducto int, Estado char(1), CodigoRol varchar(30), CuentaBase varchar(30)
        );
        CREATE TABLE Contabilidad.CuentaProducto (
            IdCuentaProducto int PRIMARY KEY, IdClase int, IdCuentaContable int, Estado char(1),
            IdProducto int, IdSubProducto int, VigenciaDesde date, VigenciaHasta date
        );
        ALTER TABLE Contabilidad.CuentasContables ADD DEFAULT(0) FOR SoloAutomatica;
        INSERT ProductosFinancieros.TipoProducto VALUES
            (1,'CUENTA_CORRIENTE'),(2,'CUENTA_AHORRO'),(3,'CERTIFICADO_APORTACION');
        INSERT Contabilidad.ClaseCuentaProducto VALUES
            (1,1,'A','CAPITAL','210110'),(2,2,'A','CAPITAL','210135'),(3,3,'A','CAPITAL','3103');
        INSERT Contabilidad.CuentasContables VALUES (5,'21011015',1,1,1,0,10.25);
        INSERT Contabilidad.CuentaProducto VALUES (1,1,5,'A',10,NULL,'20261201',NULL);
    """)
    conn.execute(PROTECCION.with_suffix(".up.sql").read_text(encoding="utf-8"))
    conn.execute("""
        INSERT Contabilidad.CuentasContables
            (IdCuentaContable,CodigoCuenta,IdCuentaSuperior,Estado,EsImputable,Saldo)
        VALUES (6,'21011020',1,1,1,0),(7,'21013520',NULL,1,1,0),
               (8,'310305',NULL,1,1,0),(9,'21013525',NULL,1,0,0);
    """)
    assert [
        (bool(automatico), saldo)
        for automatico, saldo in conn.execute("""
            SELECT SoloAutomatica,Saldo FROM Contabilidad.CuentasContables
            WHERE IdCuentaContable BETWEEN 5 AND 9 ORDER BY IdCuentaContable
        """)
    ] == [(False, Decimal("10.25")), (True, 0), (True, 0), (False, 0), (False, 0)]
    conn.execute(
        "UPDATE Contabilidad.CuentasContables SET EsImputable=1 WHERE IdCuentaContable=9"
    )
    assert conn.execute("""
        SELECT SoloAutomatica FROM Contabilidad.CuentasContables WHERE IdCuentaContable=9
    """).fetchval()
    with pytest.raises(pyodbc.Error, match="57904"):
        conn.execute("""
            INSERT Contabilidad.CuentaProducto VALUES
                (2,1,6,'A',11,NULL,'20261203',NULL),(3,1,5,'A',12,NULL,'20261203',NULL);
        """)
    assert (
        conn.execute("SELECT COUNT(*) FROM Contabilidad.CuentaProducto").fetchval() == 1
    )
    conn.execute("""
        INSERT Contabilidad.CuentaProducto VALUES
            (2,1,6,'A',11,NULL,'20261203',NULL),(3,2,7,'A',12,NULL,'20261203',NULL),
            (4,3,8,'A',NULL,NULL,'20261203',NULL);
        UPDATE Contabilidad.CuentaProducto SET VigenciaHasta='20261203' WHERE IdCuentaProducto=1;
    """)
    with pytest.raises(pyodbc.Error, match="57904"):
        conn.execute(
            "UPDATE Contabilidad.CuentaProducto SET VigenciaHasta=NULL WHERE IdCuentaProducto=1"
        )
    conn.execute(PROTECCION.with_suffix(".down.sql").read_text(encoding="utf-8"))
    conn.execute("""
        INSERT Contabilidad.CuentasContables VALUES (10,'21011030',1,1,1,0,0);
        INSERT Contabilidad.CuentaProducto VALUES (5,1,10,'A',13,NULL,'20261203',NULL);
    """)
    assert not conn.execute("""
        SELECT SoloAutomatica FROM Contabilidad.CuentasContables WHERE IdCuentaContable=10
    """).fetchval()
