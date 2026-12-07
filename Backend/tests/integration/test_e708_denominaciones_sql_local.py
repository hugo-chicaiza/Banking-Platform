"""Persistencia física de ventanilla sobre SQL Server local desechable."""

import os
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.modules.caja import inventario
from app.modules.caja.schemas import Desglose
from app.modules.transacciones.repository import insertar_movimiento_caja

pytestmark = pytest.mark.skipif(
    os.getenv("E708_SQL_LOCAL") != "1", reason="Requiere SQL Server local"
)
MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612031630_e708_movimiento_caja_denominacion"
)


def _conectar(base: str):
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        f"DATABASE={base};Trusted_Connection=yes;TrustServerCertificate=yes;"
    )


def test_detalle_fisico_y_rollback() -> None:
    base = f"E708_DENOM_{uuid4().hex}"
    with closing(_conectar("master")) as admin:
        admin.autocommit = True
        admin.execute(f"CREATE DATABASE [{base}]")
        motor = create_engine(
            "mssql+pyodbc://", creator=lambda: _conectar(base), poolclass=NullPool
        )
        up = MIGRACION.with_suffix(".up.sql").read_text(encoding="utf-8")
        down = MIGRACION.with_suffix(".down.sql").read_text(encoding="utf-8")
        try:
            with motor.begin() as conn:
                for esquema in ("Caja", "Catalogo", "Transacciones"):
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql("""
                    CREATE TABLE Catalogo.Denominacion (
                        IdDenominacion int PRIMARY KEY, Valor decimal(18,2) NOT NULL
                    );
                    INSERT Catalogo.Denominacion VALUES (1,5),(2,10);
                    CREATE TABLE Transacciones.Transaccion (
                        IdTransaccion bigint PRIMARY KEY, FechaHoraSistema datetime2
                    );
                    INSERT Transacciones.Transaccion VALUES (1,SYSDATETIME()),(2,SYSDATETIME());
                    CREATE TABLE Caja.MovimientosCaja (
                        IdMovimientoCaja bigint IDENTITY PRIMARY KEY, IdTransaccion bigint,
                        IdJornadaCaja int, IdAgencia char(3), IdTipoMovimiento int,
                        Monto decimal(18,2), FechaHora datetime2, Observacion nvarchar(200),
                        IdAsientoContable int, IdFechaContable int
                    );
                    CREATE TABLE Caja.JornadasCaja (IdJornadaCaja int PRIMARY KEY);
                    INSERT Caja.JornadasCaja VALUES (1),(2);
                    CREATE TABLE Caja.DotacionesCaja (
                        IdDotacionCaja int PRIMARY KEY, IdJornadaCaja int,
                        TipoDotacion varchar(15), Estado varchar(15), Monto decimal(18,2)
                    );
                    CREATE TABLE Caja.DotacionCajaDenominacion (
                        IdDotacionCaja int, IdDenominacion int, Cantidad int
                    );
                    INSERT Caja.DotacionesCaja VALUES (1,1,'INICIAL','REGISTRADA',30);
                    INSERT Caja.DotacionCajaDenominacion VALUES (1,2,3);
                    CREATE TABLE Caja.TipoMovimientoCaja (
                        IdTipoMovimientoCaja int PRIMARY KEY, Naturaleza char(1)
                    );
                    INSERT Caja.TipoMovimientoCaja VALUES (2,'I'),(3,'E');
                    CREATE TABLE Caja.DevolucionesCaja (
                        IdDevolucionCaja int PRIMARY KEY, IdJornadaCaja int,
                        IdCuadreCaja int NULL, Estado varchar(15)
                    );
                    CREATE TABLE Caja.DevolucionCajaDenominacion (
                        IdDevolucionCaja int, IdDenominacion int, Cantidad int
                    );
                """)
                conn.exec_driver_sql(
                    "EXEC sys.sp_set_session_context N'migration_database', ?", (base,)
                )
                conn.exec_driver_sql(up)
                inventario_up = MIGRACION.with_name(
                    "202612031650_e708_inventario_jornada.up.sql"
                ).read_text(encoding="utf-8")
                conn.exec_driver_sql(inventario_up)
                inventario.iniciar(conn, 1, 1)
                assert inventario.existe(conn, 1)
                assert not inventario.existe(conn, 2)
                conn.exec_driver_sql(up)
                conn.exec_driver_sql(down)
                conn.exec_driver_sql(up)
            with motor.begin() as conn:
                conn.exec_driver_sql("SET NOCOUNT OFF")
                insertar_movimiento_caja(
                    conn,
                    1,
                    1,
                    "001",
                    2,
                    20,
                    None,
                    1,
                    1,
                    '[{"IdDenominacion":1,"Cantidad":2},{"IdDenominacion":2,"Cantidad":1}]',
                )
                assert conn.exec_driver_sql("SELECT @@OPTIONS & 512").scalar() == 0
                assert inventario.existencias(conn, 1) == {1: 2, 2: 4}
            with motor.begin() as conn:
                conn.exec_driver_sql("""
                    INSERT Caja.DevolucionesCaja VALUES (1,1,NULL,'REGISTRADA');
                    INSERT Caja.DevolucionCajaDenominacion VALUES (1,2,1);
                """)
                assert inventario.existencias(conn, 1) == {1: 2, 2: 3}
                with pytest.raises(HTTPException, match="PIEZAS_INSUFICIENTES"):
                    inventario.validar_egreso(
                        conn,
                        1,
                        [Desglose.model_validate({"idDenominacion": 1, "cantidad": 8})],
                    )
                contado = [
                    Desglose.model_validate({"idDenominacion": 1, "cantidad": 2}),
                    Desglose.model_validate({"idDenominacion": 2, "cantidad": 3}),
                ]
                inventario.validar_egreso(conn, 1, contado)
                inventario.confirmar_conteo(conn, 1, contado, Decimal(40))
                with pytest.raises(HTTPException, match="INVENTARIO_NO_CONCILIADO"):
                    inventario.validar_cierre(conn, 1)
                inventario.validar_devolucion_final(conn, 1, contado)
                conn.exec_driver_sql("""
                    INSERT Caja.DevolucionesCaja VALUES (2,1,2,'REGISTRADA');
                    INSERT Caja.DevolucionCajaDenominacion VALUES (2,1,2),(2,2,3);
                """)
                inventario.validar_cierre(conn, 1)
            with pytest.raises(DBAPIError, match="57898"), motor.begin() as conn:
                insertar_movimiento_caja(
                    conn,
                    2,
                    1,
                    "001",
                    2,
                    20,
                    None,
                    1,
                    1,
                    '[{"IdDenominacion":1,"Cantidad":1}]',
                )
            with motor.connect() as conn:
                assert conn.exec_driver_sql("""
                    SELECT m.IdTransaccion,p.IdDenominacion,p.Cantidad
                    FROM Caja.MovimientosCaja m
                    JOIN Caja.MovimientoCajaDenominacion p ON m.IdMovimientoCaja=p.IdMovimientoCaja
                    ORDER BY p.IdDenominacion
                """).all() == [(1, 1, 2), (1, 2, 1)]
                assert (
                    conn.exec_driver_sql(
                        "SELECT COUNT(*) FROM Caja.MovimientosCaja"
                    ).scalar()
                    == 1
                )
            with pytest.raises(DBAPIError, match="57898"), motor.begin() as conn:
                conn.exec_driver_sql(
                    "UPDATE Caja.MovimientoCajaDenominacion SET Cantidad=9"
                )
            with pytest.raises(DBAPIError, match="57898"), motor.begin() as conn:
                conn.exec_driver_sql(
                    "EXEC sys.sp_set_session_context N'migration_database', ?", (base,)
                )
                conn.exec_driver_sql(down)
        finally:
            motor.dispose()
            admin.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{base}]")
