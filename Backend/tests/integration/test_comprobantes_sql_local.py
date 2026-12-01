"""PDF y auditoría de E7-07 sobre SQL Server local descartable."""

import os
import re
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4
from zlib import decompress

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine
from sqlalchemy.pool import NullPool

from app.core.database.db import cooperativa
from app.modules.transacciones.router import router
from tests.integration.test_e112_sql_local import conectar
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("E7_COMPROBANTES_SQL") != "1", reason="Laboratorio SQL Server local"
)
MIGRACION = Path(__file__).resolve().parents[2] / "migrations" / "cooperativa"


def test_original_reimpresion_auditoria_y_alcance_sql() -> None:
    base = "E707_Test_" + uuid4().hex
    with closing(conectar("master")) as master:
        assert (
            master.execute(
                "SELECT CONVERT(int, SERVERPROPERTY('EngineEdition'))"
            ).fetchval()
            != 5
        )
        master.execute(f"CREATE DATABASE [{base}]")
        try:
            with closing(conectar(base)) as db:
                for esquema in (
                    "Auditoria",
                    "Caja",
                    "Contabilidad",
                    "Cuentas",
                    "Organizacion",
                    "Transacciones",
                ):
                    db.execute(f"CREATE SCHEMA {esquema}")
                db.execute("""
                    CREATE TABLE Auditoria.EventoPendiente
                        (IdEvento uniqueidentifier, CodigoEvento varchar(100), Contenido nvarchar(max));
                    CREATE TABLE Caja.JornadasCaja (IdJornadaCaja int PRIMARY KEY, IdAgencia char(3), IdUsuario int);
                    CREATE TABLE Contabilidad.FechaContable (IdFechaContable int PRIMARY KEY, Fecha date);
                    CREATE TABLE Cuentas.Cuenta (IdCuenta int PRIMARY KEY, NumeroCuenta varchar(30));
                    CREATE TABLE Cuentas.MovimientoTransaccion
                        (IdTransaccion bigint, RolCuenta varchar(20), TipoMovimiento char(1),
                         Monto decimal(18,2), SaldoAnterior decimal(18,2), SaldoPosterior decimal(18,2));
                    CREATE TABLE Organizacion.Usuarios (UsuarioID int PRIMARY KEY, Nombres varchar(30), Apellidos varchar(30));
                    CREATE TABLE Transacciones.Transaccion
                        (IdTransaccion bigint PRIMARY KEY, NumeroComprobante varchar(30), TipoTransaccion varchar(20),
                         TipoOperacion varchar(10), Monto decimal(18,2), FechaHoraSistema datetime2, IdFechaContable int,
                         IdCuenta int, IdJornadaCaja int, CreadoPor int, IdAgencia char(3), Estado varchar(15), IdTarjeta int NULL);
                    CREATE TABLE Transacciones.TransaccionComision (IdTransaccion bigint, MontoAplicado decimal(18,2));
                    INSERT Caja.JornadasCaja VALUES (1,'001',7),(2,'002',7),(3,'001',8);
                    INSERT Contabilidad.FechaContable VALUES (1,'20261130');
                    INSERT Cuentas.Cuenta VALUES (1,'987654321234');
                    INSERT Organizacion.Usuarios VALUES (7,'Ana','Local');
                    INSERT Transacciones.Transaccion VALUES
                        (1,'REC-001','Deposito','Normal',100,'20261130',1,1,1,7,'001','Completada',NULL),
                        (2,'REC-002','Deposito','Normal',100,'20261130',1,1,2,7,'002','Completada',NULL),
                        (3,'REC-003','Deposito','Normal',100,'20261130',1,1,3,8,'001','Completada',NULL);
                """)
                db.execute(
                    "EXEC sys.sp_set_session_context N'migration_database', ?", base
                )
                archivo = MIGRACION / "202611301900_comprobante_impresion.up.sql"
                up = archivo.read_text(encoding="utf-8")
                down = archivo.with_name(
                    "202611301900_comprobante_impresion.down.sql"
                ).read_text(encoding="utf-8")
                db.execute(up)
                db.execute(up)
                db.execute(down)
                assert (
                    db.execute(
                        "SELECT OBJECT_ID(N'Transacciones.ComprobanteImpresion')"
                    ).fetchval()
                    is None
                )
                db.execute(up)

                def abrir():
                    conexion = conectar(base)
                    conexion.autocommit = False
                    return conexion

                engine = create_engine(
                    "mssql+pyodbc://", creator=abrir, poolclass=NullPool
                )
                app = FastAPI()
                app.include_router(router)

                def conexion_sql() -> Iterator[Connection]:
                    with engine.connect() as conn:
                        yield conn

                app.dependency_overrides[cooperativa] = conexion_sql
                actor = replace(
                    usuario_con_roles("CAJERO"), id_agencia="001", id_interno=7
                )
                simular_sesion(app, actor)
                try:
                    with TestClient(app) as cliente:
                        ruta = "/transacciones/{}/comprobante"
                        assert cliente.get(ruta.format(2)).status_code == 404
                        assert cliente.get(ruta.format(3)).status_code == 404
                        for reimpresion in (False, True):
                            respuesta = cliente.get(ruta.format(1))
                            assert respuesta.status_code == 200, respuesta.text
                            assert (
                                respuesta.headers["content-type"] == "application/pdf"
                            )
                            assert respuesta.headers["cache-control"] == "no-store"
                            assert respuesta.content.startswith(b"%PDF")
                            flujos = re.findall(
                                rb"/Filter /FlateDecode.*?stream\n(.*?)\nendstream",
                                respuesta.content,
                                re.DOTALL,
                            )
                            contenido = b"".join(decompress(flujo) for flujo in flujos)
                            assert b"****1234" in contenido
                            assert b"987654321234" not in contenido
                            assert b"Saldo" not in contenido
                            assert (b"REIMPRESI" in contenido) == reimpresion
                        db.execute("""
                            CREATE TRIGGER Auditoria.trg_FalloE707
                            ON Auditoria.EventoPendiente INSTEAD OF INSERT AS
                            THROW 57342, 'Fallo de auditoria de laboratorio.', 1;
                        """)
                        assert cliente.get(ruta.format(1)).status_code == 500
                        simular_sesion(app, replace(actor, permisos=()))
                        assert cliente.get(ruta.format(1)).status_code == 403
                    impresiones = db.execute(
                        "SELECT Tipo, ImpresoPor FROM Transacciones.ComprobanteImpresion ORDER BY IdImpresion"
                    ).fetchall()
                    assert [tuple(fila) for fila in impresiones] == [
                        ("Original", 7),
                        ("Reimpresion", 7),
                    ]
                    eventos = db.execute(
                        "SELECT CodigoEvento FROM Auditoria.EventoPendiente"
                    )
                    assert {fila[0] for fila in eventos} == {
                        "TRX_COMPROBANTE_IMPRESO",
                        "TRX_COMPROBANTE_REIMPRESO",
                    }
                finally:
                    engine.dispose()
        finally:
            master.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{base}]")
