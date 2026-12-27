"""Laboratorio desechable, solo instancia local y autenticación integrada."""

import os
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import URL, create_engine
from sqlalchemy.pool import NullPool

from app.core.database import entidad
from app.core.security.auth import Usuario
from app.modules.caja import ficha
from app.modules.seguridad import funciones

pytestmark = pytest.mark.skipif(
    os.getenv("CAJ_I06_SQL_LOCAL") != "1", reason="SQL Server local optativo"
)


def _motor(base: str):
    return create_engine(
        URL.create(
            "mssql+pyodbc",
            host=".",
            database=base,
            query={
                "driver": "ODBC Driver 18 for SQL Server",
                "TrustServerCertificate": "yes",
            },
        ),
        poolclass=NullPool,
    )


@pytest.fixture
def laboratorio():
    base = "LabCAJI06_" + uuid4().hex
    with (
        _motor("master")
        .connect()
        .execution_options(isolation_level="AUTOCOMMIT") as admin
    ):
        admin.exec_driver_sql(f"CREATE DATABASE [{base}]")
        try:
            with _motor(base).connect() as conn:
                for esquema in (
                    "Clientes",
                    "Caja",
                    "Cuentas",
                    "ProductosFinancieros",
                    "Auditoria",
                ):
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql("""
                    CREATE TABLE Caja.JornadasCaja(IdJornadaCaja int PRIMARY KEY, IdEntidad smallint,
                        IdUsuario int, IdAgencia varchar(5), Estado varchar(10));
                    CREATE TABLE Clientes.Cliente(IdCliente int PRIMARY KEY, IdEntidad smallint,
                        TipoDocumento char(1), Identificacion varchar(20), Nombres varchar(20), Apellidos varchar(20), RazonSocial varchar(20), Estado varchar(15));
                    CREATE TABLE Cuentas.Cuenta(IdCuenta int, IdEntidad smallint, IdCliente int, NumeroCuenta varchar(20),
                        IdProducto int, IdAgencia int, Saldo decimal(18,2), SaldoRetenido decimal(18,2), Estado varchar(15),
                        FechaApertura datetime, FechaUltimoMovimiento datetime, FechaCierre datetime);
                    CREATE TABLE ProductosFinancieros.Producto(IdProducto int, IdEntidad smallint, TipoCuenta varchar(20),
                        IdTipoProducto int, PermiteOperacionesPresenciales bit);
                    CREATE TABLE ProductosFinancieros.TipoProducto(IdTipoProducto int,Codigo varchar(30));
                    CREATE TABLE Auditoria.EventoPendiente(IdEvento uniqueidentifier,CodigoEvento varchar(50),Contenido nvarchar(max));
                    INSERT Caja.JornadasCaja VALUES(1,1,7,'001','ABIERTA'),(2,2,7,'001','ABIERTA');
                    INSERT Clientes.Cliente VALUES(11,1,'C','1234567890','Uno','Prueba',NULL,'Activo'),
                        (22,2,'C','1234567890','Dos','Prueba',NULL,'Activo');
                    INSERT ProductosFinancieros.Producto VALUES(5,1,'Ahorro',1,1),(6,2,'Ahorro',1,1);
                    INSERT Cuentas.Cuenta VALUES(10,1,11,'987654321',5,1,35,5,'Bloqueada',NULL,NULL,NULL),
                        (20,2,22,'111111111',6,1,60,0,'Activa',NULL,NULL,NULL),
                        (21,2,11,'222222222',6,1,90,0,'Activa',NULL,NULL,NULL);
                    DECLARE @db sysname=DB_NAME();
                    EXEC sys.sp_set_session_context N'migration_database',@db;
                    EXEC sys.sp_set_session_context N'IdEntidad',1;
                """)
                ruta = Path(__file__).resolve().parents[2] / "migrations/cooperativa"
                conn.exec_driver_sql("""
                    CREATE TABLE Auditoria.TipoEvento(CodigoEvento varchar(50) PRIMARY KEY, Modulo varchar(30),
                        Severidad varchar(20), EnTransaccion bit, Estado char(1) DEFAULT 'A');
                """)
                conn.exec_driver_sql(
                    "CREATE VIEW Auditoria.vw_Bitacora AS SELECT CodigoEvento, CodigoEvento AS NombreAccion FROM Auditoria.EventoPendiente"
                )
                for paso in ("up", "up", "down", "up"):
                    conn.exec_driver_sql(
                        (ruta / f"202612271200_caj_i06_atencion.{paso}.sql").read_text()
                    )
                    conn.exec_driver_sql(
                        (
                            ruta.parent
                            / "seguridad"
                            / f"202612271201_caj_i06_eventos.{paso}.sql"
                        ).read_text()
                    )
                assert (
                    conn.exec_driver_sql(
                        "SELECT COUNT(*) FROM Auditoria.TipoEvento"
                    ).scalar()
                    == 6
                )
                conn.commit()
                try:
                    yield conn
                finally:
                    # El pool de ODBC puede conservar la conexion fisica tras close().
                    conn.rollback()
                    conn.exec_driver_sql("USE master")
                    conn.commit()
        finally:
            admin.exec_driver_sql(f"DROP DATABASE [{base}]")


def test_ficha_aislada_y_auditada(laboratorio, monkeypatch):
    conn = laboratorio
    monkeypatch.setattr(funciones, "activa", lambda: False)
    usuario = Usuario(
        "operador", "sesion", None, "", "", ("CAJERO", "SUPERVISOR"), (), "001", 7
    )
    entidad.fijar(entidad.Entidad(1))
    args = (conn, usuario, 7, "127.0.0.1")
    dato = ficha.BuscarSocio(cedula="1234567890")
    resultado = ficha.consultar(*args, dato)
    # REQ asvs 14.2.6, REQ asvs 15.3.1
    assert resultado.nombre == "Uno Prueba" and resultado.identificacion == "******7890"
    assert len(resultado.cuentas) == 1 and resultado.cuentas[0].saldo_disponible == 30
    assert resultado.cuentas[0].numero_cuenta == "*****4321"
    with conn.begin():
        # REQ asvs 16.3.2
        eventos = conn.exec_driver_sql(
            "SELECT CodigoEvento,Contenido FROM Auditoria.EventoPendiente"
        ).all()
        assert {e[0] for e in eventos} == {"CAJ_FICHA", "CAJ_FOTO", "CAJ_FIRMA"}
        for _, contenido in eventos:
            assert "operador" in contenido and "11" in contenido
            assert all(
                v not in contenido
                for v in (
                    "1234567890",
                    "987654321",
                    resultado.foto_png,
                    resultado.firma_png,
                )
            )
    cierre = ficha.Atencion(id_atencion=resultado.id_atencion)
    with pytest.raises(HTTPException, match="404"):
        ficha.finalizar(conn, replace(usuario, id_sesion="otra"), 7, "", cierre)
    revelar = ficha.RevelarFicha(
        id_atencion=cierre.id_atencion,
        campo="numeroCuenta",
        indice=0,
        id_desafio="prueba",
        comprobante="prueba",
        codigo="123456",
    )
    solicitud = ficha.CampoFicha(
        id_atencion=cierre.id_atencion, campo="numeroCuenta", indice=0
    )
    monkeypatch.setattr(
        ficha.mfa,
        "pedir_desafio",
        lambda *_: ficha.mfa.Desafio("reto", "firma", "fecha"),
    )
    reto = ficha.identificador(*args, solicitud)
    assert isinstance(reto, ficha.DesafioRevelacion) and reto.id_desafio == "reto"
    with pytest.raises(HTTPException, match="403"):
        ficha.identificador(conn, replace(usuario, roles=("CAJERO",)), 7, "", solicitud)
    monkeypatch.setattr(ficha.mfa, "verificar", lambda *_: False)
    with pytest.raises(HTTPException, match="422"):
        ficha.identificador(*args, revelar)
    monkeypatch.setattr(ficha.mfa, "verificar", lambda *_: True)
    assert ficha.identificador(*args, revelar) == ficha.ValorFicha(valor="987654321")
    with conn.begin():
        conn.exec_driver_sql("EXEC sys.sp_set_session_context N'IdEntidad',2")
    entidad.fijar(entidad.Entidad(2))
    assert ficha.consultar(*args, dato).nombre == "Dos Prueba"
    with pytest.raises(HTTPException, match="404"):
        ficha.consultar(*args, ficha.BuscarSocio(numero_cuenta="987654321"))
    with pytest.raises(HTTPException, match="404"):
        ficha.finalizar(*args, cierre)
    with pytest.raises(HTTPException, match="404"):
        ficha.identificador(*args, revelar)
    entidad.fijar(entidad.Entidad(1))
    with conn.begin():
        conn.exec_driver_sql("EXEC sys.sp_set_session_context N'IdEntidad',1")
    fin = ficha.finalizar(*args, cierre)
    assert fin.duracion_ms > 0 and ficha.finalizar(*args, cierre) == fin
    with pytest.raises(HTTPException, match="404"):
        ficha.identificador(*args, revelar)

    segunda = ficha.consultar(*args, ficha.BuscarSocio(numero_cuenta="987654321"))
    assert segunda.nombre == resultado.nombre
    with conn.begin():
        conn.exec_driver_sql(
            "ALTER TABLE Auditoria.EventoPendiente WITH NOCHECK ADD CONSTRAINT CK_SinFirma CHECK (CodigoEvento <> 'CAJ_FIRMA')"
        )
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        ficha.consultar(*args, dato)
    with conn.begin():
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Caja.AtencionSocio WHERE IdEntidad=1"
            ).scalar()
            == 2
        )
