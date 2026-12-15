"""Migración y devengo E6-13 en una base LocalDB desechable."""

import os
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pyodbc
import pytest
from sqlalchemy import URL, create_engine

from app.modules.contabilidad.cierre_diario import ContextoCierre, Dia
from app.modules.cuentas import intereses, intereses_pago
from app.modules.cuentas import intereses_repository as repo
from tests.sesion import USUARIO

pytestmark = pytest.mark.skipif(
    os.getenv("E613_LOCALDB") != "1", reason="Requiere SQL Server LocalDB desechable"
)
_DSN = r"DRIVER={ODBC Driver 18 for SQL Server};SERVER=(localdb)\MSSQLLocalDB;Trusted_Connection=yes;Encrypt=no;"
_MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612141600_e613_intereses.up.sql"
)


@pytest.fixture
def motor():
    nombre = f"Enquo_E613_Lab_{uuid4().hex[:12]}"
    with closing(
        pyodbc.connect(_DSN + "DATABASE=master;", autocommit=True, timeout=4)
    ) as raw:
        cur = raw.cursor()
        assert (
            cur.execute("SELECT CONVERT(int,SERVERPROPERTY('IsLocalDB'))").fetchval()
            == 1
        )
        assert cur.execute("SELECT DB_ID(?)", nombre).fetchval() is None
        cur.execute(f"CREATE DATABASE [{nombre}]")
        motor_sql = create_engine(
            URL.create(
                "mssql+pyodbc", query={"odbc_connect": _DSN + f"DATABASE={nombre};"}
            )
        )
        try:
            with motor_sql.begin() as conn:
                assert conn.exec_driver_sql("SELECT DB_NAME()").scalar_one() == nombre
                conn.exec_driver_sql(
                    "EXEC sys.sp_addextendedproperty N'EnquoInterestLab',N'E613'"
                )
            yield motor_sql
        finally:
            motor_sql.dispose()
            marca = cur.execute(f"""
                SELECT CONVERT(nvarchar(100),value)
                FROM [{nombre}].sys.extended_properties WHERE class=0 AND name=N'EnquoInterestLab'
            """).fetchval()
            assert marca == "E613"
            cur.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            cur.execute(f"DROP DATABASE [{nombre}]")


def _preparar(conn):
    for esquema in (
        "Auditoria",
        "Canal",
        "Cuentas",
        "Contabilidad",
        "Transacciones",
        "Parametros",
        "ProductosFinancieros",
    ):
        conn.exec_driver_sql(f"CREATE SCHEMA [{esquema}]")
    conn.exec_driver_sql("""
        CREATE TABLE Auditoria.EventoPendiente (IdEvento uniqueidentifier PRIMARY KEY,CodigoEvento varchar(50),Contenido nvarchar(max));
        CREATE TABLE Canal.Canal (IdCanal int PRIMARY KEY,CodigoCanal varchar(10),Estado char(1),RequiereJornadaCaja bit);
        CREATE TABLE Contabilidad.FechaContable (IdFechaContable int PRIMARY KEY,Fecha date);
        CREATE TABLE Contabilidad.CuentasContables (IdCuentaContable int PRIMARY KEY);
        CREATE TABLE Contabilidad.AsientoContable (IdAsientoContable int IDENTITY PRIMARY KEY);
        CREATE TABLE Transacciones.Transaccion (IdTransaccion bigint PRIMARY KEY);
        CREATE TABLE Transacciones.TipoTransaccion (CodigoTipo varchar(30) PRIMARY KEY,Nombre nvarchar(80),
            Naturaleza char(1),AfectaSaldo bit,Estado char(1) DEFAULT 'A');
        CREATE TABLE Transacciones.TipoTransaccionCanal (CodigoTipo varchar(30),IdCanal int,Permitido bit,
            CodigoProcesamiento char(6),CodigoTipoAsiento varchar(40),CodigoMovimientoCaja varchar(20),
            PrefijoComprobante varchar(10),PRIMARY KEY (CodigoTipo,IdCanal));
        CREATE TABLE Parametros.Parametro (IdParametro int IDENTITY PRIMARY KEY,Clave varchar(50),Modulo varchar(30),
            Descripcion nvarchar(150),TipoDato varchar(15),Unidad varchar(20),ValorMinimo decimal(18,2),
            ValorMaximo decimal(18,2),EsSensible bit);
        CREATE TABLE Parametros.ParametroValor (IdParametro int,Valor nvarchar(30),VigenciaDesde date);
        CREATE TABLE ProductosFinancieros.Producto (IdProducto int PRIMARY KEY,TipoCuenta varchar(40));
        CREATE TABLE ProductosFinancieros.SubProductoCondicion (IdCondicion int PRIMARY KEY,IdSubProducto int,
            MontoAperturaMinimo decimal(18,2),SaldoMinimo decimal(18,2),TasaInteresAnual decimal(7,4),
            PeriodicidadInteres varchar(12),CostoMantenimiento decimal(18,2),PeriodicidadCosto varchar(12),
            MesesInactividad int,AplicaACuentasExistentes bit,VigenciaDesde date,VigenciaHasta date,Estado varchar(12));
        CREATE TABLE Cuentas.Cuenta (IdCuenta int PRIMARY KEY,IdProducto int,IdSubProducto int,IdAgencia char(3),
            Estado varchar(20),Saldo decimal(18,2),SaldoRetenido decimal(18,2),FechaActivacion datetime2,FechaCierre datetime2);
        CREATE TABLE Cuentas.CuentaEvento (IdCuentaEvento int PRIMARY KEY,IdCuenta int,TipoEvento varchar(30),
            FechaEvento datetime2,Detalle nvarchar(200));
        CREATE TABLE Cuentas.MovimientoTransaccion (IdMovimiento bigint PRIMARY KEY,IdCuenta int,IdFechaContable int,
            SaldoAnterior decimal(18,2),SaldoPosterior decimal(18,2));
        INSERT Canal.Canal VALUES (1,'SIS','A',0);
        INSERT Contabilidad.FechaContable VALUES (1,'20261201'),(2,'20261202');
        INSERT Contabilidad.CuentasContables VALUES (20),(21);
        INSERT ProductosFinancieros.Producto VALUES(1,'Ahorro');
        INSERT ProductosFinancieros.SubProductoCondicion VALUES
          (1,1,0,0,1.5,'Mensual',0,NULL,NULL,1,'20261201','20261201','Reemplazada'),
          (2,2,0,0,3,'Mensual',0,NULL,NULL,1,'20261202',NULL,'Vigente'),
          (3,3,0,0,0,'Mensual',0,NULL,NULL,1,'20261201',NULL,'Vigente');
        INSERT Cuentas.Cuenta VALUES
          (1,1,2,'001','Bloqueada',1000,250,'20261201',NULL),
          (2,1,3,'001','Activa',700,0,'20261201',NULL);
        INSERT Cuentas.CuentaEvento VALUES (1,1,'CambioSubProducto','20261202 13:00','Subproducto 1 a 2. Solicitud 8.');
        INSERT Cuentas.MovimientoTransaccion VALUES (1,1,1,0,1000);
        DECLARE @base sysname=DB_NAME();
        EXEC sys.sp_set_session_context N'migration_database',@base;
    """)
    for _ in range(2):
        conn.exec_driver_sql(_MIGRACION.read_text(encoding="utf-8"))


def _asiento(conn, *_):
    return conn.exec_driver_sql(
        "INSERT Contabilidad.AsientoContable OUTPUT INSERTED.IdAsientoContable DEFAULT VALUES"
    ).scalar_one()


def test_devengo_historico_y_saldos_en_sql(motor, monkeypatch):
    with motor.begin() as conn:
        _preparar(conn)
    monkeypatch.setattr(
        intereses,
        "get_settings",
        lambda: SimpleNamespace(e613_inicio_devengo=date(2026, 12, 1)),
    )
    monkeypatch.setattr(
        intereses,
        "cuenta_contable",
        lambda _, __, rol, ___: 20 if rol == "INTERES_POR_PAGAR" else 21,
    )
    monkeypatch.setattr(intereses_pago, "asiento_verificado", _asiento)
    fecha = date(2026, 12, 2)
    contexto = ContextoCierre(USUARIO, 14, "")
    with motor.begin() as conn:
        intereses.aplicar(conn, Dia(2, fecha), contexto)
        intereses.aplicar(conn, Dia(2, fecha), contexto)
        filas = conn.exec_driver_sql(
            "SELECT IdCuenta,IdSubProducto,SaldoBase,Interes FROM Cuentas.InteresDevengado ORDER BY Fecha"
        ).all()
        assert [tuple(f) for f in filas] == [
            (1, 1, Decimal(1000), Decimal("0.041667")),
            (1, 2, Decimal(1000), Decimal("0.083333")),
        ]
        assert repo.pendientes(conn, fecha, 1)[0].Contabilizado == Decimal("0.13")
        eventos = conn.exec_driver_sql("""
            SELECT JSON_VALUE(Contenido,'$.idObjetivo'), COUNT(*)
            FROM Auditoria.EventoPendiente WHERE CodigoEvento='CTA_INTERES_DEVENGADO'
            GROUP BY JSON_VALUE(Contenido,'$.idObjetivo') ORDER BY 1
        """).all()
        assert [tuple(f) for f in eventos] == [("2026-12-01", 1), ("2026-12-02", 1)]
    with motor.connect() as conn:
        transaccion = conn.begin()
        conn.exec_driver_sql("INSERT Transacciones.Transaccion VALUES (90)")
        repo.guardar_pago(
            conn, 1, fecha, 2, 90, _asiento(conn), Decimal(0), {20: Decimal("0.13")}
        )
        assert repo.pendientes(conn, fecha, 1)[0].Contabilizado == 0
        transaccion.rollback()
    with motor.connect() as conn:
        assert repo.pendientes(conn, fecha, 1)[0].Contabilizado == Decimal("0.13")
        eventos = conn.exec_driver_sql("""
            SELECT JSON_VALUE(Contenido,'$.idObjetivo'), COUNT(*)
            FROM Auditoria.EventoPendiente WHERE CodigoEvento='CTA_INTERES_DEVENGADO'
            GROUP BY JSON_VALUE(Contenido,'$.idObjetivo') ORDER BY 1
        """).all()
        assert [tuple(f) for f in eventos] == [("2026-12-01", 1), ("2026-12-02", 1)]
