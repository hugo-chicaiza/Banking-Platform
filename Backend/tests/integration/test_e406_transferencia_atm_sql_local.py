"""Prueba aislada de la vista T-07 sin invocar cierres."""

import os
from pathlib import Path
from uuid import uuid4

import pytest

BASE = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612241200_e406_transferencia_atm"
)
VISTA = """CREATE VIEW Contabilidad.vw_TransaccionesSinAsiento AS
SELECT t.IdTransaccion, t.NumeroComprobante, t.TipoTransaccion, t.Monto, t.IdFechaContable, t.IdAgencia
    FROM Transacciones.Transaccion t
    JOIN Transacciones.TipoTransaccion tt ON tt.CodigoTipo = t.TipoTransaccion
    WHERE t.Estado IN ('Completada','Reversada')
      AND tt.AfectaSaldo = 1
      AND NOT EXISTS (SELECT 1 FROM Contabilidad.MovimientosContables m
                      JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable = m.IdAsientoContable
                      WHERE m.IdTransaccion = t.IdTransaccion AND a.Estado IN ('CONTABILIZADO','REVERSADO'));"""

DATOS = """
CREATE TABLE Canal.Canal(IdCanal int,CodigoCanal varchar(10));
CREATE TABLE Transacciones.TipoTransaccion(CodigoTipo varchar(40),AfectaSaldo bit);
CREATE TABLE Transacciones.Transaccion(IdTransaccion int PRIMARY KEY,IdTransaccionRelacionada int,
 TipoTransaccion varchar(40),TipoOperacion varchar(20),Estado varchar(20),IdCuenta int,IdCuentaDestino int,
 IdFechaContable int,IdAgencia int,Monto money,IdCanal int,IdATM int,IdTarjeta int,CodigoRespuesta char(2),NumeroComprobante int);
CREATE TABLE Cuentas.MovimientoTransaccion(IdTransaccion int,IdCuenta int,IdFechaContable int,
 Monto money,TipoMovimiento char,SaldoAnterior money,SaldoPosterior money);
CREATE TABLE Cuentas.Cuenta(IdCuenta int,IdSubProducto int);
CREATE TABLE ProductosFinancieros.SubProducto(IdSubProducto int,IdProducto int);
CREATE TABLE ProductosFinancieros.Producto(IdProducto int,IdTipoProducto int);
CREATE TABLE Contabilidad.FechaContable(IdFechaContable int,Fecha date);
CREATE TABLE Contabilidad.ClaseCuentaProducto(IdClase int,IdTipoProducto int,CodigoRol varchar(20),
 Estado char,Situacion int,Condicion int,Tramo int);
CREATE TABLE Contabilidad.CuentaProducto(IdClase int,IdCuentaContable int,Estado char,
 VigenciaDesde date,VigenciaHasta date,IdSubProducto int,IdProducto int);
CREATE TABLE Contabilidad.AsientoContable(IdAsientoContable int PRIMARY KEY,IdTransaccion int,
 IdFechaContable int,IdAgencia int,IdAsientoReversion int,TotalDebito money,TotalCredito money,
 Estado varchar(20),IdPlantillaAsiento int);
CREATE TABLE Contabilidad.PlantillaAsiento(IdPlantillaAsiento int,CodigoPlantilla varchar(50));
CREATE TABLE Contabilidad.MovimientosContables(IdAsientoContable int,IdTransaccion int,
 IdAgencia int,TipoMovimiento varchar(10),IdCuentaContable int,Monto money);
INSERT Canal.Canal VALUES(1,'ATM');
INSERT Transacciones.TipoTransaccion VALUES('Transferencia_Enviada',1),('Transferencia_Recibida',1);
INSERT Transacciones.Transaccion VALUES
(29,NULL,'Transferencia_Enviada','Normal','Completada',2,1,16,1,5,1,1,1,'00',1),
(30,29,'Transferencia_Recibida','Normal','Completada',1,NULL,16,1,5,1,1,1,'00',2);
INSERT Cuentas.MovimientoTransaccion VALUES(29,2,16,5,'D',10,5),(30,1,16,5,'C',0,5);
INSERT Cuentas.Cuenta VALUES(1,1),(2,2);
INSERT ProductosFinancieros.SubProducto VALUES(1,1),(2,1);
INSERT ProductosFinancieros.Producto VALUES(1,1);
INSERT Contabilidad.FechaContable VALUES(16,'20261216');
INSERT Contabilidad.ClaseCuentaProducto VALUES(1,1,'CAPITAL','A',NULL,NULL,NULL);
INSERT Contabilidad.CuentaProducto VALUES(1,10,'A','20260101',NULL,NULL,1);
INSERT Contabilidad.PlantillaAsiento VALUES(1,'CUENTAS_TRANSFERENCIA_INTERNA');
INSERT Contabilidad.AsientoContable VALUES(915,29,16,1,NULL,5,5,'CONTABILIZADO',1);
INSERT Contabilidad.MovimientosContables VALUES(915,29,1,'DEBITO',10,5),(915,29,1,'CREDITO',10,5);
"""

REVERSO = """
UPDATE Transacciones.Transaccion SET Estado='Reversada';
UPDATE Contabilidad.AsientoContable SET Estado='REVERSADO';
INSERT Transacciones.Transaccion VALUES
(39,29,'Transferencia_Enviada','Reverso','Completada',2,1,17,1,5,1,1,1,'00',3),
(40,30,'Transferencia_Recibida','Reverso','Completada',1,NULL,17,1,5,1,1,1,'00',4);
INSERT Cuentas.MovimientoTransaccion VALUES(39,2,17,5,'C',5,10),(40,1,17,5,'D',5,0);
INSERT Contabilidad.AsientoContable VALUES(916,39,17,1,915,5,5,'CONTABILIZADO',NULL);
INSERT Contabilidad.MovimientosContables VALUES(916,39,1,'DEBITO',10,5),(916,39,1,'CREDITO',10,5);
"""

DISTINTAS = """
INSERT Contabilidad.CuentaProducto VALUES(1,11,'A','20260101',NULL,1,NULL);
UPDATE Contabilidad.MovimientosContables SET IdCuentaContable=11 WHERE TipoMovimiento='CREDITO';
"""


@pytest.fixture(scope="module")
def laboratorio():
    if os.getenv("E406_ATM_SQL_LOCAL") != "1":
        pytest.skip("Requiere SQL Server local desechable")
    import pyodbc

    nombre = "E406_ATM_Lab_" + uuid4().hex
    cadena = "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;Trusted_Connection=yes;Encrypt=no;"
    db = pyodbc.connect(cadena + "DATABASE=master", autocommit=True)
    db.execute(f"CREATE DATABASE [{nombre}]")
    try:
        db.execute(f"USE [{nombre}]")
        for esquema in (
            "Contabilidad",
            "Cuentas",
            "Transacciones",
            "Canal",
            "ProductosFinancieros",
        ):
            db.execute(f"CREATE SCHEMA [{esquema}]")
        db.execute("SET NOCOUNT ON")
        db.execute(DATOS)
        db.execute(VISTA)
        db.execute("EXEC sys.sp_set_session_context N'migration_database', ?", nombre)
        assert pendientes(db) == {30}
        for sentido in ("up", "up", "down", "down", "up"):
            db.execute(Path(f"{BASE}.{sentido}.sql").read_text(encoding="utf-8"))
            assert pendientes(db) == ({30} if sentido == "down" else set())
        yield db
    finally:
        db.execute("IF @@TRANCOUNT>0 ROLLBACK")
        db.execute("USE master")
        db.execute(f"DROP DATABASE [{nombre}]")
        db.close()


def pendientes(db):
    return {
        fila[0]
        for fila in db.execute(
            "SELECT IdTransaccion FROM Contabilidad.vw_TransaccionesSinAsiento"
        )
    }


@pytest.mark.parametrize(
    ("cambio", "esperado"),
    [
        ("SELECT 1", set()),
        (
            "UPDATE Transacciones.Transaccion SET IdTransaccionRelacionada=99 WHERE IdTransaccion=30",
            {30},
        ),
        ("UPDATE Canal.Canal SET CodigoCanal='WEB'", {30}),
        ("DELETE Cuentas.MovimientoTransaccion WHERE IdTransaccion=30", {30}),
        ("UPDATE Contabilidad.AsientoContable SET TotalCredito=4", {30}),
        (
            "UPDATE Contabilidad.MovimientosContables SET Monto=4 WHERE TipoMovimiento='CREDITO'",
            {30},
        ),
        ("UPDATE Contabilidad.MovimientosContables SET IdCuentaContable=99", {30}),
        ("DELETE Contabilidad.MovimientosContables", {29, 30}),
        ("DELETE Contabilidad.AsientoContable", {29, 30}),
        (REVERSO, set()),
        (DISTINTAS, set()),
        (DISTINTAS + REVERSO, {30, 40}),
        (
            DISTINTAS
            + REVERSO
            + "UPDATE Contabilidad.MovimientosContables SET IdCuentaContable=11 WHERE IdAsientoContable=916 AND TipoMovimiento='DEBITO'",
            set(),
        ),
        ("UPDATE Contabilidad.AsientoContable SET IdTransaccion=32", {30}),
        (
            "UPDATE Contabilidad.MovimientosContables SET IdTransaccion=30 WHERE TipoMovimiento='CREDITO'",
            {30},
        ),
        (
            "INSERT Transacciones.Transaccion VALUES(33,29,'Transferencia_Recibida','Normal','Completada',1,NULL,16,1,5,1,1,1,'00',3)",
            {30, 33},
        ),
        (
            REVERSO + "UPDATE Contabilidad.AsientoContable SET IdAsientoReversion=NULL",
            {30, 40},
        ),
        (
            REVERSO
            + "DELETE Contabilidad.MovimientosContables WHERE IdAsientoContable=916",
            {30, 39, 40},
        ),
    ],
)
def test_cobertura(laboratorio, cambio, esperado):
    laboratorio.execute("BEGIN TRANSACTION")
    try:
        laboratorio.execute(cambio)
        assert pendientes(laboratorio) == esperado
    finally:
        laboratorio.execute("ROLLBACK")
