"""Recorrido E5-09 con las tres tareas sobre SQL Server LocalDB desechable."""

import os
from datetime import date
from pathlib import Path

import pytest

from app.core.migraciones.archivos import lotes
from app.modules.clientes import tareas
from tests.integration.test_vinculos_personales_sql_local import bd  # noqa: F401

pytestmark = pytest.mark.skipif(
    os.getenv("E5390_SQL_LOCAL") != "1", reason="Requiere SQL Server LocalDB"
)
MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"


def test_tres_tareas_y_repeticion(bd, monkeypatch):  # noqa: F811
    with bd.begin() as conn:
        for esquema in ("Seguridad", "Sistema", "Auditoria"):
            conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
        conn.exec_driver_sql(
            "ALTER TABLE Clientes.Cliente ADD FechaRegistro datetime2, MotivoEstado varchar(300)"
        )
        conn.exec_driver_sql("""
            CREATE TABLE Clientes.ClientesHis(IdCliente int,TipoOperacion char(1),CampoModificado varchar(100),
                ModificadoPor int,DireccionIP varchar(45),FechaModificacion datetime2,Observaciones varchar(500),
                ValorAnterior nvarchar(500),ValorNuevo nvarchar(500),IdSolicitud bigint);
            CREATE TABLE Catalogo.TipoDocumentoIdentidad(Codigo varchar(10),Nombre nvarchar(60),AccionAlVencer varchar(10));
            CREATE TABLE Clientes.ClienteDocumento(IdDocumento bigint,IdCliente int,TipoDocumento varchar(10),
                FechaVencimiento date,Principal bit,Estado varchar(20));
            CREATE TABLE Clientes.RiesgoCliente(IdEvaluacion bigint,IdCliente int,VigenteHasta date,EsVigente bit,
                ResultadoEvaluacion varchar(20),EsPEP bit,NivelRiesgoLAFT varchar(10),IdSolicitud bigint);
            CREATE TABLE Seguridad.AprobacionAplicada(IdSolicitud bigint,CodigoTransaccion varchar(30));
            CREATE TABLE Sistema.Tarea(Codigo varchar(40) PRIMARY KEY,Descripcion nvarchar(200),Modulo varchar(40),
                Programacion nvarchar(100),PermiteManual bit,VentanaEsperadaMin int,Estado char(1));
            CREATE TABLE Auditoria.TipoEvento(CodigoEvento varchar(40) PRIMARY KEY,Modulo varchar(40),
                Severidad varchar(20),EnTransaccion bit);
            INSERT Catalogo.TipoDocumentoIdentidad VALUES ('CED',N'Cédula','Avisar'),('PAS',N'Pasaporte','Suspender');
            INSERT Clientes.ClienteDocumento VALUES
                (1,1,'CED','20261125',1,'REGISTRADO'),(2,2,'PAS','20261126',1,'REGISTRADO'),
                (3,3,'PAS','20261127',1,'REGISTRADO'),(4,3,'PAS','20261126',0,'REGISTRADO');
            INSERT Clientes.RiesgoCliente VALUES
                (1,1,'20261220',1,'Aprobado',0,'Bajo',NULL),
                (2,3,'20261128',1,'Aprobado',0,'Bajo',NULL),
                (3,4,'20261125',1,'Aprobado',1,'Alto',98);
            UPDATE Clientes.Cliente SET FechaNacimiento='20081127',FechaRegistro='20240101' WHERE IdCliente=5;
        """)
        conn.exec_driver_sql(
            "DECLARE @base sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_database',@base;"
        )
        for ruta in (
            "cooperativa/202611282100_clientes_seguimiento_tareas.up.sql",
            "seguridad/202611282100_clientes_tareas.up.sql",
        ):
            for lote in lotes((MIGRACIONES / ruta).read_text(encoding="utf-8")):
                conn.exec_driver_sql(lote)
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Sistema.Tarea WHERE Estado='I'"
            ).scalar_one()
            == 3
        )

    eventos = []
    monkeypatch.setattr(tareas, "get_engine", lambda _: bd)
    monkeypatch.setattr(tareas, "hoy", lambda: date(2026, 11, 27))
    monkeypatch.setattr(tareas.audit, "registrar", eventos.append)
    ejecutables = list(tareas.TAREAS_CLIENTES.values())
    assert [t.funcion().modificados for t in ejecutables] == [3, 2, 1]
    assert [t.funcion().modificados for t in ejecutables] == [0, 0, 0]
    with bd.connect() as conn:
        estados = conn.exec_driver_sql(
            "SELECT IdCliente,Estado FROM Clientes.Cliente WHERE IdCliente IN (1,2,3,5)"
        ).all()
        assert dict(estados) == {1: "Activo", 2: "Suspendido", 3: "Activo", 5: "Activo"}
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Clientes.ClientesHis"
            ).scalar_one()
            == 6
        )

    monkeypatch.setattr(tareas, "hoy", lambda: date(2026, 11, 29))
    assert [t.funcion().modificados for t in ejecutables] == [1, 1, 0]
    with bd.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Clientes.SeguimientoTarea"
            ).scalar_one()
            == 8
        )
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Clientes.SeguimientoTarea WHERE Evento='CLI_RIESGO_VENCIDO'"
            ).scalar_one()
            == 1
        )
    assert len(eventos) == 5
