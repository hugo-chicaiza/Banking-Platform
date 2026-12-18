"""E201 WorkOS audit: disposable local SQL Server only."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from decimal import Decimal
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
        assert actual is not None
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


def preparar_lecturas_e201(db, migraciones):
    # Las cuentas destino del ensayo deben quedar fuera de la prueba de aprobación.
    db.execute("BEGIN TRANSACTION")
    try:
        _probar_lecturas_e201(db, migraciones)
    finally:
        db.execute("IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION")


def _probar_lecturas_e201(db, migraciones):
    # El fixture contable trae el mayor histórico y omite tablas operativas.
    db.execute("EXEC E201.usp_AltaAuxiliaresEnCorte")
    db.execute("""
        EXEC('CREATE SCHEMA Boveda');
        EXEC('CREATE SCHEMA Caja');
        EXEC('CREATE SCHEMA ATM');
        EXEC('CREATE SCHEMA Catalogo');
        EXEC('CREATE SCHEMA Cuentas');
        EXEC('CREATE SCHEMA ProductosFinancieros');
        CREATE TABLE Boveda.Boveda (IdBoveda int, CodigoBoveda varchar(20),
            TipoBoveda varchar(20), IdAgencia char(3), SaldoActual decimal(18,2), Estado char(1));
        INSERT Boveda.Boveda VALUES (1,'GENERAL','General','001',120.25,'A');
        CREATE TABLE Caja.CajaFisica (IdCajaFisica int, CodigoCaja varchar(20));
        CREATE TABLE Caja.JornadasCaja (IdJornadaCaja int, IdCajaFisica int,
            IdAgencia char(3), DineroInicial decimal(18,2), FechaHoraCierre datetime2, Estado varchar(20));
        INSERT Caja.CajaFisica VALUES (1,'CAJA-01');
        INSERT Caja.JornadasCaja VALUES
            (1,1,'001',100.10,NULL,'ABIERTA'), (2,1,'001',300,NULL,'CANCELADA'),
            (3,1,'001',500,'2026-12-17','CERRADA');
        CREATE TABLE Caja.DotacionesCaja (IdJornadaCaja int, Monto decimal(18,2),
            TipoDotacion varchar(20), Estado varchar(20));
        CREATE TABLE Caja.MovimientosCaja (IdJornadaCaja int, IdTipoMovimiento int,
            Monto decimal(18,2));
        CREATE TABLE Caja.TipoMovimientoCaja (IdTipoMovimientoCaja int, Naturaleza char(1));
        CREATE TABLE Caja.DevolucionesCaja (IdJornadaCaja int, Monto decimal(18,2), Estado varchar(20));
        INSERT Caja.DotacionesCaja VALUES
            (1,100.10,'INICIAL','REGISTRADA'), (1,25.12,'ADICIONAL','REGISTRADA'),
            (1,800,'ADICIONAL','ANULADA');
        INSERT Caja.TipoMovimientoCaja VALUES (1,'I'), (2,'E');
        INSERT Caja.MovimientosCaja VALUES (1,1,0.00), (1,2,3.04);
        INSERT Caja.DevolucionesCaja VALUES (1,5.05,'REGISTRADA'), (1,800,'ANULADA');
        CREATE TABLE ATM.ATM (IdATM int, CodigoATM varchar(20), Ubicacion varchar(50), IdAgencia char(3));
        CREATE TABLE ATM.Gaveta (IdATM int, IdDenominacion int, CantidadActual int);
        CREATE TABLE Catalogo.Denominacion (IdDenominacion int, Valor decimal(18,2));
        CREATE TABLE Cuentas.Cuenta (IdCuenta int, IdSubProducto int, Saldo decimal(18,2));
        CREATE TABLE ProductosFinancieros.SubProducto (IdSubProducto int, CodigoSubProducto varchar(40), IdProducto int);
        CREATE TABLE ProductosFinancieros.Producto (IdProducto int, IdTipoProducto int);
        CREATE TABLE ProductosFinancieros.TipoProducto (IdTipoProducto int, Codigo varchar(30));
        CREATE TABLE Contabilidad.ClaseCuentaProducto (IdClase int, IdTipoProducto int, CodigoRol varchar(30),
            Estado char(1), Situacion varchar(30), Condicion varchar(30), Tramo int, Orden int);
        CREATE TABLE Contabilidad.CuentaProducto (IdCuentaProducto int, IdClase int, IdProducto int,
            IdSubProducto int, IdCuentaContable int, Estado char(1), VigenciaDesde date, VigenciaHasta date);
        INSERT ProductosFinancieros.TipoProducto VALUES (1,'CUENTA_AHORRO');
        INSERT ProductosFinancieros.Producto VALUES (1,1);
        INSERT ProductosFinancieros.SubProducto VALUES
            (1,'AHO001-OTRO-PN',1), (2,'AHO001-OTRO-PJ',1), (3,'AHO001-OTRO',1);
        INSERT Contabilidad.ClaseCuentaProducto VALUES (1,1,'CAPITAL','A',NULL,NULL,NULL,1);
        INSERT Contabilidad.CuentaProducto
        SELECT 1,1,1,NULL,IdCuentaContable,'A','20200101',NULL
        FROM Contabilidad.CuentasContables WHERE CodigoCuenta='21013505'
        UNION ALL SELECT 2,1,NULL,2,IdCuentaContable,'A','20200101',NULL
        FROM Contabilidad.CuentasContables WHERE CodigoCuenta='21013510'
        UNION ALL SELECT 3,1,NULL,3,IdCuentaContable,'A','20200101',NULL
        FROM Contabilidad.CuentasContables WHERE CodigoCuenta='210135';
        INSERT Cuentas.Cuenta VALUES (1,1,120.55),(2,2,40.05),(3,3,999);
        EXEC('CREATE FUNCTION Contabilidad.fn_IdFechaContable(@ahora datetime2)
              RETURNS int AS BEGIN RETURN 287; END');
        EXEC('CREATE PROCEDURE Contabilidad.usp_GenerarNumeroAsiento
              @FechaAsiento date, @IdAgencia char(3), @NumeroAsiento varchar(20) OUTPUT
              AS SET @NumeroAsiento=CONCAT(CONVERT(char(8),@FechaAsiento,112),''-'',@IdAgencia,''-000001'')');
    """)
    for sentido in ("up", "down", "up"):
        batches(
            db, migraciones / f"cooperativa/202612181200_e201_preparacion.{sentido}.sql"
        )
    transacciones = db.execute("""
        SELECT TOP (2) m.IdTransaccion,
            SUM(CASE WHEN m.TipoMovimiento='CREDITO' THEN m.Monto ELSE -m.Monto END) AS Saldo,
            COUNT_BIG(*) AS Lineas
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
        JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=m.IdCuentaContable
        WHERE cc.CodigoCuenta='210135' AND a.Estado IN ('CONTABILIZADO','REVERSADO')
          AND m.IdTransaccion IS NOT NULL
        GROUP BY m.IdTransaccion ORDER BY m.IdTransaccion
    """).fetchall()
    assert len(transacciones) == 2
    for id_cuenta, fila in enumerate(transacciones, 1):
        db.execute(
            "INSERT Transacciones.Transaccion VALUES (?,'Deposito',?)",
            fila.IdTransaccion,
            id_cuenta,
        )
    total_lineas = db.execute("""
        SELECT COUNT_BIG(*)
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
        JOIN Contabilidad.CuentasContables cc ON cc.IdCuentaContable=m.IdCuentaContable
        WHERE cc.CodigoCuenta='210135' AND a.Estado IN ('CONTABILIZADO','REVERSADO')
    """).fetchval()
    lineas_sin_mapeo = total_lineas - sum(f.Lineas for f in transacciones)
    assert lineas_sin_mapeo > 0
    incremental = "202612181210_e201_calculos_preparacion"
    for sentido in ("up", "down", "up"):
        batches(db, migraciones / f"cooperativa/{incremental}.{sentido}.sql")
        db.execute("EXECUTE AS USER='E201_LabServicio'")
        try:
            contexto = json.loads(
                db.execute("EXEC E201.usp_ContextoPreparacion '001'").fetchval()
            )
        finally:
            db.execute("REVERT")
        assert contexto["idFechaContable"] == 287
        auxiliares = {fila["codigoAuxiliar"]: fila for fila in contexto["auxiliares"]}
        assert len(auxiliares) == 5
        assert contexto["custodios"][0]["idCustodio"] == "BOVEDA:1"
        assert Decimal(contexto["custodios"][0]["saldoOperativo"]) == Decimal("120.25")
        if sentido == "up":
            assert Decimal(auxiliares["21013505"]["saldoOperativo"]) == Decimal(
                "120.55"
            )
            assert Decimal(auxiliares["21013510"]["saldoOperativo"]) == Decimal("40.05")
            assert (
                Decimal(auxiliares["21013505"]["saldoOrigenMapeado"])
                == transacciones[0].Saldo
            )
            assert (
                Decimal(auxiliares["21013510"]["saldoOrigenMapeado"])
                == transacciones[1].Saldo
            )
            assert Decimal(auxiliares["11010510"]["saldoOperativo"]) == Decimal(
                "117.13"
            )
            assert [
                c["idCustodio"]
                for c in contexto["custodios"]
                if c["codigoAuxiliar"] == "11010510"
            ] == ["JORNADA:1"]
            assert contexto["lineasSinMapeo"] == lineas_sin_mapeo
        else:
            assert Decimal(auxiliares["21013505"]["saldoOperativo"]) == 0
            assert contexto["lineasSinMapeo"] == total_lineas

    db.execute("EXECUTE AS USER='E201_LabServicio'")
    try:
        with pytest.raises(pyodbc.Error, match="56420"):
            db.execute("EXEC E201.usp_ContextoPreparacion '002'")
    finally:
        db.execute("REVERT")


def test_cola_e201_sql(monkeypatch):
    from dataclasses import replace
    from datetime import date

    from fastapi import HTTPException
    from fastapi.testclient import TestClient
    from sqlalchemy import event

    from app.core.security.auth import id_usuario_auditoria, usuario_actual
    from app.main import app
    from app.modules.aprobaciones import identidad, lecturas
    from app.modules.aprobaciones import router as cola_api
    from app.modules.aprobaciones.auditoria import ContextoAuditoria
    from app.modules.aprobaciones.identidad import Actor
    from app.modules.aprobaciones.registro import Objetivo, Registro
    from app.modules.aprobaciones.servicio import Servicio
    from app.modules.auth import agencias
    from app.modules.contabilidad import corte_workos
    from tests.sesion import usuario_con_roles

    with base_local() as fuente, base_local() as cola:
        migraciones = BACKEND / "migrations"
        archivo = "202612181100_e201_cola_central.up.sql"
        with connect(cola) as db:
            db.execute("EXEC sys.sp_set_session_context N'migration_database',?", cola)
            db.execute("""
            EXEC('CREATE SCHEMA Seguridad');
            CREATE TABLE Seguridad.TransaccionesInterfaz(CodigoTransaccion varchar(20) COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
             NombreTransaccion nvarchar(100),Modulo varchar(50),BaseObjetivo varchar(30),RolesEjecucion nvarchar(500),
             PermisoAprobacion varchar(80),EsSensible bit,Estado char(1));
            """)
            batches(
                db, migraciones / "cooperativa/202611180802_aprobaciones_entrega.up.sql"
            )
            db.execute("CREATE TABLE Auditoria.TipoEvento(CodigoEvento varchar(100))")
            batches(
                db,
                migraciones / "seguridad/202611180801_aprobaciones_solicitudes.up.sql",
            )
        with connect(fuente) as db:
            preparar_fuente(db, fuente)
            historico = str(uuid4())
            anterior = llamar(
                db,
                "PREPARAR",
                901,
                "local-prep",
                historico,
                "historico",
                json.dumps(datos_corte(historico, str(uuid4()))),
            )
            recibo_historico = llamar(
                db,
                "APROBAR",
                902,
                "local-approve",
                historico,
                "historico",
                huella=bytes.fromhex(anterior.HashPlan),
                comentario="flujo previo",
            ).IdSolicitud
            for _ in range(2):
                batches(db, migraciones / "cooperativa" / archivo)
            with pytest.raises(pyodbc.Error, match="56423"):
                ejecutar_corte(db, recibo_historico)
            assert (
                db.execute(
                    "SELECT Estado FROM E201.ReciboReal WHERE IdSolicitud=?",
                    recibo_historico,
                ).fetchval()
                == "AUTORIZADA"
            )
            db.execute("""
                CREATE USER E201_LabGeneral WITHOUT LOGIN;
                ALTER ROLE db_datawriter ADD MEMBER E201_LabGeneral;
                GRANT EXECUTE ON SCHEMA::E201 TO E201_LabGeneral;
            """)
            db.execute("EXECUTE AS USER='E201_LabGeneral'")
            try:
                with pytest.raises(pyodbc.Error, match="56423"):
                    db.execute("""
                        BEGIN TRANSACTION;
                        EXEC sys.sp_getapplock @Resource='APR:org-lab:1',
                             @LockMode='Exclusive',@LockOwner='Transaction';
                        EXEC E201.usp_ConsumirE008
                            'org-lab',1,'00000000-0000-0000-0000-000000000001',
                            0x00,0x00,0x00,'nuevo-a',101,'nuevo-b',102,NULL;
                    """)
                with pytest.raises(pyodbc.Error, match="229"):
                    db.execute("DELETE E201.PermisoWorkOS WHERE UsuarioID=901")
            finally:
                db.execute("REVERT")
            plan = str(uuid4())
            datos = json.dumps(datos_corte(plan, str(uuid4())))
            manifiesto = llamar(
                db, "PREPARAR", 101, "nuevo-a", plan, "cola-test", datos
            )
            repetido = llamar(db, "PREPARAR", 101, "nuevo-a", plan, "cola-test", datos)
            assert repetido.HashPlan == manifiesto.HashPlan
            assert (
                db.execute(
                    "SELECT COUNT(*) FROM Auditoria.EventoPendiente WHERE CodigoEvento='CON_CORTE_PREPARADO' "
                    "AND JSON_VALUE(Contenido,'$.idObjetivo')=?",
                    plan,
                ).fetchval()
                == 1
            )
            with pytest.raises(pyodbc.Error, match="56423"):
                llamar(
                    db,
                    "APROBAR",
                    102,
                    "nuevo-b",
                    plan,
                    "cola-test",
                    huella=bytes.fromhex(manifiesto.HashPlan),
                    comentario="no",
                )
            db.execute("EXECUTE AS USER='E201_LabEjecutor'")
            with pytest.raises(pyodbc.Error, match="229"):
                db.execute("EXEC E201.usp_EjecutarCorte 1")
            db.execute("REVERT")
            db.execute("""
                EXEC('CREATE SCHEMA Organizacion');
                CREATE TABLE Organizacion.Agencia (
                    IdAgencia char(3) PRIMARY KEY, Estado char(1), TipoAgencia varchar(20)
                );
                INSERT Organizacion.Agencia VALUES
                    ('001','A','Matriz'), ('002','A','Sucursal'), ('003','I','Matriz');
            """)
            preparar_lecturas_e201(db, migraciones)
        with connect(cola) as db:
            db.execute("EXEC sys.sp_set_session_context N'migration_database',?", cola)
            for _ in range(2):
                batches(db, migraciones / "seguridad" / archivo)
        privado = motor(fuente)
        general = motor(fuente)
        seg = motor(cola)

        @event.listens_for(privado, "connect")
        def servicio(dbapi, record):
            dbapi.execute("EXECUTE AS USER='E201_LabServicio'")

        op = replace(corte_workos.OPERACION_CORTE, motor_privado=lambda: privado)
        assert op.permiso_ejecucion is not None
        registro = Registro()
        registro.agregar(op)
        uno = Actor(
            "nuevo-a",
            "org-lab",
            "A",
            101,
            ("CONTADOR",),
            frozenset({op.permiso_ejecucion}),
            (),
        )
        dos = replace(
            uno,
            sujeto="nuevo-b",
            id_interno=102,
            permisos=frozenset({op.permiso_aprobacion}),
        )
        actores = {u.sujeto: u for u in [uno, dos]}
        api = Servicio(seg, privado, registro, lambda sujeto, org: actores[sujeto])
        ctx = ContextoAuditoria(correlacion="cola-test")
        objetivo = Objetivo(op.tipo_objetivo, plan, None)

        def solicitar(plan_actual=plan, documento=manifiesto):
            return api.solicitar(
                uno,
                op.codigo,
                replace(objetivo, id=plan_actual),
                {
                    "idPlan": plan_actual,
                    "hashPlan": documento.HashPlan,
                    "versionObjetivo": documento.VersionObjetivo,
                },
                date.today(),
                ctx,
                correlacion=corte_workos.Vinculo(uno.organizacion, plan_actual),
            )

        try:
            with monkeypatch.context() as cambios:
                sesion = replace(
                    usuario_con_roles("CONTADOR"),
                    id_usuario=uno.sujeto,
                    id_organizacion=uno.organizacion,
                    id_interno=uno.id_interno,
                    id_agencia="002",
                )
                cambios.setitem(
                    app.dependency_overrides, usuario_actual, lambda: sesion
                )
                cambios.setitem(
                    app.dependency_overrides,
                    id_usuario_auditoria,
                    lambda: sesion.id_interno,
                )
                cambios.setitem(
                    app.dependency_overrides, cola_api.servicio, lambda: api
                )
                cambios.setattr(identidad, "vigente", api.identidad_vigente)
                cambios.setattr(corte_workos, "motor_corte", lambda: privado)
                cambios.setattr(agencias, "get_engine", lambda _: general)
                cambios.setattr(lecturas.general, "valor", lambda *_: 12)
                http = TestClient(app)
                ruta = "/api/v1/contabilidad/cortes-e201"
                entrada = datos_corte(str(uuid4()), str(uuid4()))
                for campo in ("IdPlan", "PreparadoPor", "Alcance"):
                    del entrada[campo]
                fuera = http.post(ruta, json=entrada)
                assert fuera.status_code == 403
                assert fuera.json()["code"] == "ACCESO_EXCLUSIVO_MATRIZ"
                sesion = replace(sesion, id_agencia="001")
                respuesta = http.post(ruta, json=entrada)
                assert respuesta.status_code == 202, respuesta.text
                nuevo = respuesta.json()
                assert http.post(ruta, json=entrada).json() == nuevo
                sesion = replace(
                    sesion, id_usuario=dos.sujeto, id_interno=dos.id_interno
                )
                solicitud_http = f"/api/v1/aprobaciones/{nuevo['idSolicitud']}"
                for agencia in ("002", "003", None):
                    sesion = replace(sesion, id_agencia=agencia)
                    for url in (f"{ruta}/{nuevo['idPlan']}", solicitud_http):
                        assert http.get(url).json()["code"] == "ACCESO_EXCLUSIVO_MATRIZ"
                    for accion in (
                        "aprobar",
                        "rechazar",
                        "cancelar",
                        "cerrar-fallida",
                        "revocar",
                    ):
                        cuerpo = {"comentario": "ensayo"}
                        if accion == "aprobar":
                            cuerpo["hashPlan"] = nuevo["hashPlan"]
                        denegada = http.post(f"{solicitud_http}/{accion}", json=cuerpo)
                        assert denegada.status_code == 403, denegada.text
                        assert denegada.json()["code"] == "ACCESO_EXCLUSIVO_MATRIZ"
                    bandeja = http.get("/api/v1/aprobaciones")
                    assert bandeja.status_code == 200, bandeja.text
                    assert bandeja.json()["total"] == 0
                    avisos = http.get("/api/v1/aprobaciones/notificaciones")
                    assert avisos.status_code == 200, avisos.text
                    assert avisos.json()["total"] == 0
                sesion = replace(sesion, id_agencia="001")
                assert http.get("/api/v1/aprobaciones").json()["total"] == 1
                manifiesto_http = http.get(f"{ruta}/{nuevo['idPlan']}")
                assert manifiesto_http.status_code == 200, manifiesto_http.text
                assert manifiesto_http.json()["hashPlan"] == nuevo["hashPlan"]
                decision = http.post(
                    f"{solicitud_http}/rechazar", json={"comentario": "ensayo"}
                )
                assert decision.status_code == 200, decision.text
                assert decision.json()["estado"] == "Rechazada"
            solicitud = solicitar()
            assert solicitar() == solicitud
            admin = replace(dos, roles=("ADMIN",))
            with pytest.raises(HTTPException) as error:
                api.aprobar(
                    admin, solicitud, "visto", ctx, hash_plan=manifiesto.HashPlan
                )
            assert error.value.status_code == 403
            with pytest.raises(HTTPException) as error:
                api.aprobar(dos, solicitud, "visto", ctx, hash_plan="0" * 64)
            assert error.value.status_code == 409
            original = api.ejecutar
            with connect(fuente) as db:
                plan_revocado = str(uuid4())
                revocado = llamar(
                    db,
                    "PREPARAR",
                    101,
                    "nuevo-a",
                    plan_revocado,
                    "cola-test",
                    json.dumps(datos_corte(plan_revocado, str(uuid4()))),
                )
                db.execute("""
                    CREATE TRIGGER Seguridad.trg_LabFalloConsumo ON Seguridad.AprobacionAplicada AFTER INSERT
                    AS THROW 56999, 'Fallo inyectado de laboratorio', 1;
                """)
            revocada = solicitar(plan_revocado, revocado)
            monkeypatch.setattr(api, "ejecutar", lambda *args: None)
            api.aprobar(dos, revocada, "visto", ctx, hash_plan=revocado.HashPlan)
            monkeypatch.setattr(api, "ejecutar", original)
            assert (
                api.cerrar_fallida(dos, revocada, "revocar", ctx, revocar=True)[
                    "estado"
                ]
                == "Fallida"
            )
            with pytest.raises(HTTPException) as error:
                api.ejecutar(revocada, uno.organizacion, None, ctx)
            assert error.value.status_code == 409
            with pytest.raises(HTTPException) as error:
                api.aprobar(dos, solicitud, "visto", ctx, hash_plan=manifiesto.HashPlan)
            assert error.value.status_code == 503
            with connect(fuente) as db:
                assert (
                    db.execute("SELECT COUNT(*) FROM E201.ReciboReal").fetchval() == 1
                )
                assert (
                    db.execute(
                        "SELECT COUNT(*) FROM Seguridad.AprobacionAplicada"
                    ).fetchval()
                    == 0
                )
                assert (
                    db.execute("SELECT COUNT(*) FROM E201.ControlCorte").fetchval() == 0
                )
                assert (
                    db.execute("SELECT COUNT(*) FROM E201.Reclasificacion").fetchval()
                    == 0
                )
                db.execute("DROP TRIGGER Seguridad.trg_LabFalloConsumo")
            barrera = Barrier(2)

            def aplicar():
                barrera.wait()
                return api.ejecutar(solicitud, uno.organizacion, None, ctx)

            with ThreadPoolExecutor(max_workers=2) as pool:
                resultados = list(pool.map(lambda _: aplicar(), range(2)))
            assert all(r["estado"] == "Ejecutada" for r in resultados)
            assert solicitar() == solicitud
            with pytest.raises(HTTPException):
                api.cerrar_fallida(dos, solicitud, "revocar", ctx, revocar=True)
            bajada = archivo.replace(".up.sql", ".down.sql")
            with connect(cola) as db:
                db.execute(
                    "EXEC sys.sp_set_session_context N'migration_database',?", cola
                )
                batches(db, migraciones / "seguridad" / bajada)
                assert (
                    db.execute(
                        "SELECT Estado FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion=?",
                        op.codigo,
                    ).fetchval()
                    == "I"
                )
            with connect(fuente) as db:
                assert (
                    db.execute("SELECT COUNT(*) FROM E201.ConsumoE008").fetchval() == 1
                )
                assert (
                    db.execute(
                        "SELECT COUNT(*) FROM E201.ReciboReal WHERE Estado='EJECUTADA'"
                    ).fetchval()
                    == 1
                )
                db.execute(
                    "EXEC sys.sp_set_session_context N'migration_database',?", fuente
                )
                batches(db, migraciones / "cooperativa" / bajada)
                with pytest.raises(pyodbc.Error, match="229"):
                    llamar(db, "VER", 102, "nuevo-b", plan, "cola-test")
                batches(db, migraciones / "cooperativa" / archivo)
                assert (
                    llamar(db, "VER", 102, "nuevo-b", plan, "cola-test").HashPlan
                    == manifiesto.HashPlan
                )
            with connect(cola) as db:
                db.execute(
                    "EXEC sys.sp_set_session_context N'migration_database',?", cola
                )
                batches(db, migraciones / "seguridad" / archivo)
                assert (
                    db.execute(
                        "SELECT Estado FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion=?",
                        op.codigo,
                    ).fetchval()
                    == "A"
                )
        finally:
            privado.dispose()
            general.dispose()
            seg.dispose()
