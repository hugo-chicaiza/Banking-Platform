"""PDF y auditoría de E7-07 sobre SQL Server local descartable."""

import os
import re
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4
from zlib import decompress

import pyodbc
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


def _texto(pdf: bytes) -> bytes:
    flujos = re.findall(
        rb"/Filter /FlateDecode.*?stream\n(.*?)\nendstream", pdf, re.DOTALL
    )
    return b"".join(decompress(flujo) for flujo in flujos)


def test_eventos_de_auditoria_sql() -> None:
    base = "E707_Test_" + uuid4().hex
    carpeta = MIGRACION.parent / "seguridad"
    nombre = "202612081500_e707_eventos_comprobante"
    up, down = (
        (carpeta / f"{nombre}.{lado}.sql").read_text(encoding="utf-8")
        for lado in ("up", "down")
    )
    consulta = "SELECT CodigoEvento, Severidad FROM Auditoria.TipoEvento ORDER BY 1"
    with closing(conectar("master")) as master:
        master.execute(f"CREATE DATABASE [{base}]")
        try:
            with closing(conectar(base)) as db:
                db.execute("CREATE SCHEMA Auditoria")
                db.execute("""
                    CREATE TABLE Auditoria.TipoEvento (
                        CodigoEvento varchar(100) PRIMARY KEY, Modulo varchar(50) NOT NULL,
                        Severidad varchar(12) NOT NULL CHECK
                            (Severidad IN ('Informativo','Sensible','Seguridad')),
                        EnTransaccion bit NOT NULL)
                """)
                with pytest.raises(pyodbc.Error, match="57961"):
                    db.execute(up)
                db.execute(
                    "EXEC sys.sp_set_session_context N'migration_database', ?", base
                )
                db.execute(up)
                db.execute(up)
                assert [tuple(f) for f in db.execute(consulta).fetchall()] == [
                    ("TRX_COMPROBANTE_IMPRESO", "Informativo"),
                    ("TRX_COMPROBANTE_REIMPRESO", "Sensible"),
                ]
                db.execute(down)
                assert db.execute(consulta).fetchall() == []
        finally:
            master.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{base}]")


def test_original_reimpresion_auditoria_y_alcance_sql(monkeypatch) -> None:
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
                    "Clientes",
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
                        (IdMovimiento bigint IDENTITY, IdTransaccion bigint, IdCuenta int,
                         RolCuenta varchar(20), TipoMovimiento char(1),
                         Monto decimal(18,2), SaldoAnterior decimal(18,2), SaldoPosterior decimal(18,2));
                    CREATE TABLE Organizacion.Usuarios (UsuarioID int PRIMARY KEY, Nombres varchar(30), Apellidos varchar(30));
                    CREATE TABLE Transacciones.Transaccion
                        (IdTransaccion bigint PRIMARY KEY, NumeroComprobante varchar(30), TipoTransaccion varchar(30),
                         TipoOperacion varchar(10), Monto decimal(18,2), FechaHoraSistema datetime2, IdFechaContable int,
                         IdCuenta int, IdJornadaCaja int, CreadoPor int, IdAgencia char(3), Estado varchar(15), IdTarjeta int NULL,
                         IdCuentaDestino int NULL);
                    CREATE TABLE Clientes.Cliente (IdCliente int PRIMARY KEY, RazonSocial nvarchar(100),
                         Nombres nvarchar(50), Apellidos nvarchar(50));
                    CREATE TABLE Transacciones.TransaccionPersona
                        (IdTransaccion bigint PRIMARY KEY, Rol varchar(12), IdCliente int, Nombre nvarchar(150),
                         DocumentoVerificado bit);
                    CREATE TABLE Transacciones.TransaccionComision
                        (IdTransaccion bigint, IdTransaccionCobro bigint, MontoAplicado decimal(18,2));
                    INSERT Caja.JornadasCaja VALUES (1,'001',7),(2,'002',7),(3,'001',8);
                    INSERT Contabilidad.FechaContable VALUES (1,'20261130');
                    INSERT Cuentas.Cuenta VALUES (1,'987654321234'),(2,'987654329876');
                    INSERT Organizacion.Usuarios VALUES (7,'Ana','Local');
                    INSERT Transacciones.Transaccion VALUES
                        (1,'REC-001','Deposito','Normal',100,'20261130',1,1,1,7,'001','Completada',NULL,NULL),
                        (2,'REC-002','Deposito','Normal',100,'20261130',1,1,2,7,'002','Completada',NULL,NULL),
                        (3,'REC-003','Deposito','Normal',100,'20261130',1,1,3,8,'001','Completada',NULL,NULL),
                        -- Retiro del titular con comisión cobrada en la transacción 5
                        (4,'REC-004','Retiro','Normal',100,'20261130',1,1,1,7,'001','Completada',NULL,NULL),
                        (5,NULL,'Cobro_Comision','Normal',0.5,'20261130',1,1,1,7,'001','Completada',NULL,NULL),
                        -- Transferencia con comisión en el origen (7) y en el destino (8)
                        (6,'REC-006','Transferencia_Enviada','Normal',40,'20261130',1,1,1,7,'001','Completada',NULL,2),
                        (7,NULL,'Cobro_Comision','Normal',0.25,'20261130',1,1,1,7,'001','Completada',NULL,NULL),
                        (8,NULL,'Cobro_Comision','Normal',0.75,'20261130',1,2,1,7,'001','Completada',NULL,NULL);
                    INSERT Transacciones.TransaccionComision VALUES (4,5,0.5),(6,7,0.25),(6,8,0.75);
                    INSERT Cuentas.MovimientoTransaccion VALUES
                        (4,1,'Origen','D',100,1000,900),(5,1,'Origen','D',0.5,900,899.5),
                        (6,1,'Origen','D',40,899.5,859.5),(6,2,'Destino','C',40,5000,5040),
                        (7,1,'Origen','D',0.25,859.5,859.25),(8,2,'Origen','D',0.75,5040,5039.25);
                    INSERT Clientes.Cliente VALUES (50,NULL,N'Luz',N'Prueba');
                    INSERT Transacciones.TransaccionPersona VALUES
                        (1,'Tercero',NULL,N'Tercero Prueba',1),(4,'Titular',50,NULL,1),
                        (6,'Autorizado',50,NULL,1);
                    -- E7-08: el comprobante de reverso cita la transacción original.
                    ALTER TABLE Transacciones.Transaccion ADD IdTransaccionRelacionada bigint NULL;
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
                from app.modules.transacciones import comprobantes

                monkeypatch.setattr(comprobantes, "get_engine", lambda _: engine)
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
                            contenido = _texto(respuesta.content)
                            assert b"Tercero Prueba" in contenido
                            assert b"********1234" in contenido
                            assert b"987654321234" not in contenido
                            assert b"Saldo" not in contenido
                            assert (b"REIMPRESI" in contenido) == reimpresion
                        retiro = _texto(cliente.get(ruta.format(4)).content)
                        assert b"Luz Prueba" in retiro
                        assert b"Saldo posterior" in retiro and b"$899,50" in retiro
                        copia = _texto(cliente.get(ruta.format(4)).content)
                        assert b"REIMPRESI" in copia
                        assert b"Saldo" not in copia
                        envio = _texto(cliente.get(ruta.format(6)).content)
                        assert b"********9876" in envio
                        assert b"987654329876" not in envio
                        assert b"$0,25" in envio
                        assert b"Saldo posterior" in envio and b"$859,25" in envio
                        assert b"$5.039,25" not in envio
                        # El cobro de comisión no tiene comprobante propio
                        assert cliente.get(ruta.format(5)).status_code == 404
                        # Con la migración de E7-05; la recepción la paga el destinatario
                        db.execute(
                            "ALTER TABLE Transacciones.TransaccionComision"
                            " ADD MontoImpuesto decimal(18,2) NULL"
                        )
                        db.execute(
                            "UPDATE Transacciones.TransaccionComision SET MontoImpuesto=0.05"
                            " WHERE IdTransaccionCobro IN (5,8)"
                        )
                        gravado = _texto(cliente.get(ruta.format(4)).content)
                        assert b"$0,45" in gravado
                        assert b"$0,05" in gravado
                        envio = _texto(cliente.get(ruta.format(6)).content)
                        assert b"$0,25" in envio
                        assert b"Impuesto" not in envio
                        db.execute("""
                            CREATE TRIGGER Auditoria.trg_FalloE707
                            ON Auditoria.EventoPendiente INSTEAD OF INSERT AS
                            THROW 57342, 'Fallo de auditoria de laboratorio.', 1;
                        """)
                        assert cliente.get(ruta.format(1)).status_code == 500
                        simular_sesion(app, replace(actor, permisos=()))
                        assert cliente.get(ruta.format(1)).status_code == 403
                    impresiones = db.execute(
                        "SELECT Tipo, ImpresoPor FROM Transacciones.ComprobanteImpresion WHERE IdTransaccion=1 ORDER BY IdImpresion"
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
