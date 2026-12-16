"""E201 WorkOS audit: disposable local SQL Server only."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pyodbc
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.modules.aprobaciones.relevo import entregar
from tests.integration.e201_corte_atomico_lab import datos_corte
from tests.integration.e201_sql_lab import batches, connect, fixture, quote

BACKEND = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(
    os.environ.get("E201_AUDITORIA_SQL_LOCAL") != "1",
    reason="Requiere instancia local descartable de SQL Server",
)


@contextmanager
def base_local():
    nombre = "CooperativaDB_E201_Lab_" + uuid4().hex
    with connect("master") as master:
        master.execute(
            "CREATE DATABASE " + quote(nombre) + " COLLATE SQL_Latin1_General_CP1_CI_AS"
        )
        try:
            yield nombre
        finally:
            master.execute(
                "ALTER DATABASE "
                + quote(nombre)
                + " SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute("DROP DATABASE " + quote(nombre))


def motor(nombre):
    def crear():
        db = connect(nombre)
        db.autocommit = False
        return db

    return create_engine("mssql+pyodbc://", creator=crear, hide_parameters=True)


def preparar_fuente(db, nombre):
    fixture(db)
    carpeta = BACKEND / "scripts/sql/e201"
    for archivo in (
        "001_solo_estructura",
        "004_corte_completo_ssms",
        "006_aprobacion_workos",
    ):
        batches(db, carpeta / f"{archivo}.sql")
    db.execute(
        "EXEC sys.sp_set_session_context @key=N'migration_database',@value=?", nombre
    )
    batches(
        db, BACKEND / "migrations/cooperativa/202611180802_aprobaciones_entrega.up.sql"
    )
    for _ in range(2):
        batches(db, carpeta / "007_auditoria_workos.sql")
    batches(db, carpeta / "006_aprobacion_workos.sql")
    for sentido in ("up", "up", "down", "up"):
        batches(db, carpeta / f"008_auditoria_ejecucion.{sentido}.sql")
    batches(
        db,
        BACKEND / "migrations/cooperativa/202611301000_contabilidad_cuenta_59.up.sql",
    )
    db.execute("""
        CREATE USER E201_LabServicio WITHOUT LOGIN;
        ALTER ROLE E201_ServicioWorkOS ADD MEMBER E201_LabServicio;
        CREATE USER E201_LabEjecutor WITHOUT LOGIN;
        ALTER ROLE E201_Ejecutor ADD MEMBER E201_LabEjecutor;
        INSERT E201.PermisoWorkOS(UsuarioID,Preparar,Aprobar,Sujeto,Organizacion)
        VALUES (901,1,1,'local-prep','org-lab'), (902,0,1,'local-approve','org-lab');
    """)


def preparar_destino(db, nombre):
    db.execute("""
        EXEC('CREATE SCHEMA Auditoria');
        EXEC('CREATE SCHEMA Organizacion');
        EXEC('CREATE SCHEMA Seguridad');
        EXEC('CREATE SCHEMA Sistema');
        CREATE TABLE Sistema.Tarea(
            Codigo varchar(80) PRIMARY KEY, Descripcion nvarchar(300), Modulo varchar(80),
            Programacion varchar(80), PermiteManual bit, VentanaEsperadaMin int
        );
        CREATE TABLE Organizacion.Usuarios(UsuarioID int PRIMARY KEY,RolesWorkOS varchar(200));
        CREATE TABLE Seguridad.LogTransacciones(Id int PRIMARY KEY);
        CREATE TABLE Auditoria.Auditoria(
            AuditoriaID int IDENTITY PRIMARY KEY, UsuarioID int NULL, NombreAccion varchar(100),
            TablaAfectada varchar(100), IDRegistro varchar(100), FechaHora datetime,
            DireccionIP varchar(45), Descripcion varchar(500), Resultado varchar(15),
            RolesWorkOS varchar(200), IdEvento uniqueidentifier, CodigoEvento varchar(100),
            FechaHoraUTC datetime2, IdAgencia char(3), IdSesion varchar(64), Canal varchar(10),
            IdCorrelacion varchar(64), TipoObjetivo varchar(100), IdObjetivo varchar(100),
            Cambios nvarchar(max), FormatoAnterior bit NOT NULL DEFAULT 0
        );
        CREATE TABLE Auditoria.EventoDetalle(
            IdEvento uniqueidentifier PRIMARY KEY, AuditoriaID int UNIQUE, CodigoEvento varchar(40),
            Contenido nvarchar(max), FechaHoraUTC datetime2(7)
        );
        CREATE TABLE Auditoria.TipoEvento(
            CodigoEvento varchar(100) PRIMARY KEY, Modulo varchar(30),
            Severidad varchar(12), EnTransaccion bit, Estado char(1) DEFAULT 'A'
        );
    """)
    db.execute(
        "EXEC sys.sp_set_session_context @key=N'migration_database',@value=?", nombre
    )
    archivo = BACKEND / "migrations/seguridad/202611271100_auditoria_integridad.up.sql"
    ddl = archivo.read_text(encoding="utf-8")
    # Solo cambia el nombre esperado por el guard de la migración en la copia local.
    cursor = db.execute(
        ddl.replace("IF DB_NAME()<>N'SeguridadDB'", f"IF DB_NAME()<>N'{nombre}'")
    )
    while cursor.nextset():
        pass
    assert (
        db.execute("SELECT OBJECT_ID('Auditoria.usp_RegistrarEvento','P')").fetchval()
        is not None
    )
    migraciones = BACKEND / "migrations/seguridad"
    batches(db, migraciones / "202611292200_trazabilidad_contabilidad_caja.up.sql")
    sello = "202611292201_e201_auditoria_transaccional"
    for sentido, esperado in (("up", 3), ("down", 0), ("up", 3)):
        batches(db, migraciones / f"{sello}.{sentido}.sql")
        assert (
            db.execute("""
            SELECT COUNT(*) FROM Auditoria.TipoEvento
            WHERE CodigoEvento IN ('CON_CORTE_PREPARADO', 'CON_CORTE_APROBADO', 'CON_CORTE_EJECUTADO')
              AND EnTransaccion = 1
        """).fetchval()
            == esperado
        )


def llamar(
    db,
    modo,
    actor,
    sujeto,
    plan,
    correlacion,
    contenido=None,
    huella=None,
    comentario=None,
):
    db.execute("EXECUTE AS USER='E201_LabServicio'")
    try:
        cursor = db.execute(
            "EXEC E201.usp_PlanWorkOSAuditado ?,?,?,?,?,?,?,?,?,?,?,?,?",
            modo,
            actor,
            sujeto,
            "org-lab",
            plan,
            contenido,
            huella,
            comentario,
            correlacion,
            "127.0.0.1",
            '["CONTADOR"]',
            "001",
            "session-fixture",
        )
        actual = cursor.fetchone()
        while cursor.nextset():
            pass
        return actual
    finally:
        db.execute("REVERT")


def ejecutar_corte(db, solicitud, correlacion=None):
    cursor = db.execute(
        "EXEC E201.usp_EjecutarCorte ?,@Correlacion=?", solicitud, correlacion
    )
    resultado = None
    while True:
        if cursor.description:
            resultado = cursor.fetchone()
        if not cursor.nextset():
            break
    assert resultado is not None
    return resultado


def test_corte_outbox_sql_mutacion_y_relevo_recuperable():
    with base_local() as fuente, base_local() as destino:
        plan = str(uuid4())
        with connect(fuente) as db:
            preparar_fuente(db, fuente)
            db.execute("CREATE USER E201_LabGeneral WITHOUT LOGIN")
            db.execute("EXECUTE AS USER='E201_LabGeneral'")
            try:
                with pytest.raises(pyodbc.Error, match="229"):
                    db.execute(
                        "EXEC E201.usp_PlanWorkOSAuditado 'VER',902,'local-approve','org-lab',?",
                        plan,
                    )
            finally:
                db.execute("REVERT")
            db.execute("EXECUTE AS USER='E201_LabServicio'")
            try:
                with pytest.raises(pyodbc.Error, match="229"):
                    db.execute(
                        "EXEC E201.usp_PlanWorkOS 'VER',902,'local-approve','org-lab',?",
                        plan,
                    )
                with pytest.raises(pyodbc.Error, match="229"):
                    db.execute(
                        "UPDATE E201.PermisoWorkOS SET Aprobar=1 WHERE UsuarioID=901"
                    )
            finally:
                db.execute("REVERT")
            corte = str(uuid4())
            datos = datos_corte(plan, corte)
            datos["privado"] = "plan-solo-negocio"
            preparado = llamar(
                db,
                "PREPARAR",
                901,
                "local-prep",
                plan,
                "e201-lab-preparacion",
                json.dumps(datos),
            )
            huella = bytes.fromhex(preparado.HashPlan)
            with pytest.raises(pyodbc.Error, match="56412"):
                llamar(
                    db,
                    "APROBAR",
                    901,
                    "local-prep",
                    plan,
                    "e201-lab-rechazo",
                    huella=huella,
                    comentario="mismo actor",
                )
            assert (
                db.execute("SELECT COUNT(*) FROM Auditoria.EventoPendiente").fetchval()
                == 1
            )

            db.execute("""
                CREATE TRIGGER Auditoria.trg_LabFallo ON Auditoria.EventoPendiente
                AFTER INSERT AS THROW 56689,N'Fallo de bandeja de ensayo',1;
            """)
            with pytest.raises(pyodbc.Error, match="56689"):
                llamar(
                    db,
                    "APROBAR",
                    902,
                    "local-approve",
                    plan,
                    "e201-lab-bandeja",
                    huella=huella,
                    comentario="comentario-solo-negocio",
                )
            assert not db.execute(
                "SELECT COUNT(*) FROM E201.AutorizacionWorkOS"
            ).fetchval()
            assert not db.execute("SELECT COUNT(*) FROM E201.ReciboReal").fetchval()
            db.execute("DROP TRIGGER Auditoria.trg_LabFallo")

            aprobado = llamar(
                db,
                "APROBAR",
                902,
                "local-approve",
                plan,
                "e201-lab-aprobacion",
                huella=huella,
                comentario="comentario-solo-negocio",
            )
            assert aprobado.IdSolicitud < 0
            with pytest.raises(pyodbc.Error, match="56413"):
                llamar(
                    db,
                    "APROBAR",
                    902,
                    "local-approve",
                    plan,
                    "e201-lab-reintento",
                    huella=huella,
                    comentario="comentario-solo-negocio",
                )
            with pytest.raises(pyodbc.Error, match="57201"):
                db.execute("UPDATE Auditoria.EventoPendiente SET Contenido=N'{}'")
            pendientes = db.execute(
                "SELECT Contenido,Enviado FROM Auditoria.EventoPendiente ORDER BY FechaCreacionUTC"
            ).fetchall()
            assert len(pendientes) == 2 and not any(p.Enviado for p in pendientes)
            for fila, traza in zip(
                pendientes, ["e201-lab-preparacion", "e201-lab-aprobacion"], strict=True
            ):
                evento = json.loads(fila.Contenido)
                assert (
                    evento["correlacion"] == traza
                    and evento["idObjetivo"].lower() == plan
                )
                assert (
                    "solo-negocio" not in fila.Contenido
                    and huella.hex() not in fila.Contenido.lower()
                )

        origen, seguridad = motor(fuente), motor(destino)
        try:
            # El destino todavía carece del escritor. El relevo falla sin consumir la bandeja.
            with pytest.raises(DBAPIError):
                entregar(origen, seguridad)
            with origen.connect() as conn:
                assert (
                    conn.scalar(
                        text(
                            "SELECT COUNT(*) FROM Auditoria.EventoPendiente WHERE Enviado=0"
                        )
                    )
                    == 2
                )
            with connect(fuente) as db:
                ejecutor = db.execute("SELECT ORIGINAL_LOGIN()").fetchval()
                historico = db.execute(
                    "SELECT * FROM Contabilidad.MovimientosContables ORDER BY IdMovimientoContable"
                ).fetchall()
                db.execute("EXECUTE AS USER='E201_LabServicio'")
                try:
                    with pytest.raises(pyodbc.Error, match="229"):
                        db.execute(
                            "EXEC E201.usp_EjecutarCorte ?", aprobado.IdSolicitud
                        )
                finally:
                    db.execute("REVERT")
                db.execute("""
                    CREATE TRIGGER Contabilidad.trg_LabFalloCorte ON Contabilidad.AsientoContable
                    AFTER UPDATE AS
                    IF EXISTS(SELECT 1 FROM inserted WHERE Estado='CONTABILIZADO')
                        THROW 56999,N'Fallo simulado al contabilizar',1;
                """)
                with pytest.raises(pyodbc.Error, match="56999"):
                    ejecutar_corte(db, aprobado.IdSolicitud)
                assert (
                    db.execute("SELECT COUNT(*) FROM E201.Reclasificacion").fetchval()
                    == 0
                )
                assert (
                    db.execute("SELECT Estado FROM E201.ReciboReal").fetchval()
                    == "AUTORIZADA"
                )
                db.execute("DROP TRIGGER Contabilidad.trg_LabFalloCorte")
                db.execute("""
                    CREATE TRIGGER Auditoria.trg_LabFalloCorte ON Auditoria.EventoPendiente
                    AFTER INSERT AS
                    IF EXISTS(SELECT 1 FROM inserted WHERE CodigoEvento='CON_CORTE_EJECUTADO')
                        THROW 56689,N'Fallo de evidencia de ejecución',1;
                """)
                with pytest.raises(pyodbc.Error, match="56689"):
                    ejecutar_corte(db, aprobado.IdSolicitud)
                assert (
                    db.execute("SELECT Estado FROM E201.ReciboReal").fetchval()
                    == "AUTORIZADA"
                )
                assert (
                    db.execute("SELECT COUNT(*) FROM E201.Reclasificacion").fetchval()
                    == 0
                )
                assert (
                    db.execute(
                        "SELECT COUNT(*) FROM Auditoria.EventoPendiente"
                    ).fetchval()
                    == 2
                )
                assert (
                    db.execute(
                        "SELECT * FROM Contabilidad.MovimientosContables ORDER BY IdMovimientoContable"
                    ).fetchall()
                    == historico
                )
                db.execute("DROP TRIGGER Auditoria.trg_LabFalloCorte")

            inicio_corte = Barrier(2, timeout=15)

            def ejecutar():
                with connect(fuente) as db:
                    inicio_corte.wait()
                    db.execute("EXECUTE AS USER='E201_LabEjecutor'")
                    try:
                        asiento = ejecutar_corte(
                            db,
                            aprobado.IdSolicitud,
                            "e201-lab-ejecucion",
                        )
                        return asiento.IdAsientoContable, asiento.Resultado
                    finally:
                        db.execute("REVERT")

            with ThreadPoolExecutor(max_workers=2) as pool:
                tareas = [pool.submit(ejecutar) for _ in range(2)]
                cortes = [tarea.result(timeout=45) for tarea in tareas]
            assert {r[1] for r in cortes} == {"CORTE_EJECUTADO", "YA_EJECUTADA"}
            assert cortes[0][0] == cortes[1][0]
            with connect(fuente) as db:
                assert (
                    db.execute("SELECT COUNT(*) FROM E201.Reclasificacion").fetchval()
                    == 1
                )
                assert (
                    db.execute("SELECT Estado FROM E201.ReciboReal").fetchval()
                    == "EJECUTADA"
                )
                assert (
                    db.execute(
                        "SELECT * FROM Contabilidad.MovimientosContables WHERE IdAsientoContable<>?"
                        " ORDER BY IdMovimientoContable",
                        cortes[0][0],
                    ).fetchall()
                    == historico
                )
                ejecucion = json.loads(
                    db.execute(
                        "SELECT Contenido FROM Auditoria.EventoPendiente WHERE CodigoEvento='CON_CORTE_EJECUTADO'"
                    ).fetchval()
                )
                assert ejecucion["sujeto"] == ejecutor
                assert ejecucion["correlacion"] == "e201-lab-ejecucion"
                assert ejecucion["idObjetivo"] == str(aprobado.IdSolicitud)
                assert ejecucion["cambios"] == {
                    "idCorte": corte,
                    "idAsientoContable": cortes[0][0],
                    "ejecutorSql": ejecutor,
                }
            with connect(destino) as db:
                preparar_destino(db, destino)
            barrera = Barrier(2, timeout=15)

            def relevar():
                barrera.wait()
                return entregar(origen, seguridad)

            with ThreadPoolExecutor(max_workers=2) as ejecutores:
                tareas = [ejecutores.submit(relevar) for _ in range(2)]
                assert sum(tarea.result(timeout=45) for tarea in tareas) == 3
            assert entregar(origen, seguridad) == 0
            # Simula confirmación perdida después del commit del destino.
            with origen.begin() as conn:
                conn.execute(text("UPDATE Auditoria.EventoPendiente SET Enviado=0"))
            assert entregar(origen, seguridad) == 3
            with seguridad.connect() as conn:
                filas = conn.execute(
                    text("""
                    SELECT CodigoEvento,IdCorrelacion,IdObjetivo,Secuencia,Hash,HashAnterior
                    FROM Auditoria.vw_Bitacora ORDER BY Secuencia
                """)
                ).all()
                assert len(filas) == 3 and [r.Secuencia for r in filas] == [1, 2, 3]
                assert [r.CodigoEvento for r in filas] == [
                    "CON_CORTE_PREPARADO",
                    "CON_CORTE_APROBADO",
                    "CON_CORTE_EJECUTADO",
                ]
                assert {r.IdObjetivo.lower() for r in filas} == {
                    plan,
                    str(aprobado.IdSolicitud),
                }
                assert {r.IdCorrelacion for r in filas} == {
                    "e201-lab-preparacion",
                    "e201-lab-aprobacion",
                    "e201-lab-ejecucion",
                }
                assert (
                    filas[0].Hash is not None
                    and filas[1].HashAnterior == filas[0].Hash
                    and filas[2].HashAnterior == filas[1].Hash
                )
            with connect(fuente) as db:
                carpeta = BACKEND / "scripts/sql/e201"
                batches(db, carpeta / "008_auditoria_ejecucion.down.sql")
                batches(db, carpeta / "007_auditoria_workos.down.sql")
                recibo = db.execute(
                    "SELECT Estado,IdAsientoContable FROM E201.ReciboReal"
                ).fetchone()
                assert recibo is not None
                assert recibo.Estado == "EJECUTADA"
                assert recibo.IdAsientoContable == cortes[0][0]
                assert (
                    db.execute(
                        "SELECT COUNT(*) FROM Auditoria.EventoPendiente WHERE Enviado=1"
                    ).fetchval()
                    == 3
                )
            with connect(destino) as db:
                db.execute(
                    "EXEC sys.sp_set_session_context @key=N'migration_database',@value=?",
                    destino,
                )
                batches(
                    db,
                    BACKEND
                    / "migrations/seguridad/202611292201_e201_auditoria_transaccional.down.sql",
                )
                assert (
                    db.execute("SELECT COUNT(*) FROM Auditoria.vw_Bitacora").fetchval()
                    == 3
                )
                assert db.execute(
                    "SELECT EnTransaccion FROM Auditoria.TipoEvento WHERE CodigoEvento='CON_CORTE_EJECUTADO'"
                ).fetchval()
        finally:
            origen.dispose()
            seguridad.dispose()
