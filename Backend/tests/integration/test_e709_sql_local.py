"""E7-09 sobre una base efímera de SQL Server local y el motor AC-01 real."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.security import audit
from app.modules.caja import service
from app.modules.caja.schemas import (
    AutorizacionCuadre,
    BorradorConteo,
    ConteoFisico,
    DevolucionRequest,
)
from tests.caja_contexto import ID_CAJERO, ID_SUPERVISOR, usuario
from tests.integration.e201_sql_lab import FIXTURES, batches, connect, fixture
from tests.integration.e401_catalogo_lab import _familias, _version

pytestmark = pytest.mark.skipif(
    os.environ.get("E709_SQL_LOCAL") != "1",
    reason="Requiere SQL Server local y las proyecciones AC-01 de E201_FIXTURES.",
)
MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations" / "cooperativa"


@pytest.fixture(scope="module")
def motor():
    nombre = "CooperativaDB_E201_Lab_E709_" + uuid4().hex[:10]
    with connect("master") as admin:
        admin.execute(
            f"CREATE DATABASE [{nombre}] COLLATE SQL_Latin1_General_CP1_CI_AS"
        )
    try:
        with connect(nombre) as db:
            fixture(db)
            db.execute("""
                ALTER TABLE Contabilidad.FechaContable ADD EsFeriado bit NOT NULL DEFAULT(0),
                    EsFinDeSemana bit NOT NULL DEFAULT(0), HoraCorte time NULL;
                ALTER TABLE Contabilidad.CuentasContables ADD SoloAutomatica bit NOT NULL DEFAULT(0);
                CREATE TABLE Contabilidad.ConceptoContable (
                    IdConceptoContable int PRIMARY KEY, CodigoConcepto varchar(30),
                    ConceptoDetalle varchar(100), Estado varchar(10));
                INSERT Contabilidad.ConceptoContable VALUES (1,'BASE','Base','Activo');
                EXEC('CREATE SCHEMA Organizacion');
                CREATE TABLE Organizacion.Agencia(IdAgencia char(3) PRIMARY KEY);
                INSERT Organizacion.Agencia VALUES ('001');
            """)
            cuentas = MIGRACIONES.parents[1] / "scripts" / "sql" / "e201"
            batches(db, cuentas / "001_solo_estructura.sql")
            batches(db, cuentas / "005_auxiliar_faltantes.sql")
            # Auxiliares del fixture de DEV_CAJA para una base desechable.
            db.execute("""
                UPDATE Contabilidad.CuentasContables SET EsImputable=0 WHERE CodigoCuenta='110105';
                INSERT Contabilidad.CuentasContables
                    (CodigoCuenta,NombreCuenta,IdCuentaSuperior,Naturaleza,Estado,
                     EsImputable,EsCuentaValuacion,EsCatalogoRegulador)
                SELECT hijo.Codigo,hijo.Nombre,p.IdCuentaContable,p.Naturaleza,1,1,0,0
                FROM Contabilidad.CuentasContables p
                CROSS JOIN (VALUES ('11010505','Boveda'),('11010510','Caja')) hijo(Codigo,Nombre)
                WHERE p.CodigoCuenta='110105'
                  AND NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables c WHERE c.CodigoCuenta=hijo.Codigo);
            """)
            proyecciones = json.loads(
                (FIXTURES / "e201-inspect.json").read_text(encoding="utf-8")
            )
            numeracion = next(
                modulo["definition"]
                for proyeccion in proyecciones.values()
                for modulo in proyeccion.get("modules", [])
                if modulo["name"] == "usp_GenerarNumeroAsiento"
            )
            db.execute(numeracion)
            for migracion in (
                "20261111_ac01_01_plantillas_asiento.sql",
                "20261111_ac01_02_periodo_asiento.sql",
                "20261117_e401_versiones.sql",
            ):
                batches(db, MIGRACIONES.parent / migracion)
            batches(db, MIGRACIONES / "202611301000_contabilidad_cuenta_59.up.sql")
            for esquema in ("Caja", "Boveda", "Catalogo", "Auditoria"):
                db.execute(f"CREATE SCHEMA {esquema}")
            db.execute("""
                CREATE TABLE Caja.JornadasCaja (
                    IdJornadaCaja int PRIMARY KEY, IdUsuario int, IdCajaFisica int,
                    IdAgencia char(3), FechaHoraApertura datetime2, FechaHoraCierre datetime2,
                    DineroInicial decimal(18,2), Estado varchar(20), Observacion varchar(500));
                CREATE TABLE Caja.CuadreCaja (
                    IdCuadreCaja int PRIMARY KEY, IdJornadaCaja int, IdUsuario int,
                    FechaHoraCuadre datetime2, SaldoInicial decimal(18,2),
                    TotalDotaciones decimal(18,2), TotalDepositos decimal(18,2),
                    TotalRetiros decimal(18,2), TotalPagos decimal(18,2),
                    TotalDevolucionesBoveda decimal(18,2), SaldoFinalFisico decimal(18,2),
                    DiferenciaDinero decimal(18,2), EstadoCuadre varchar(20),
                    IdAutorizadoPor int NULL, IdFechaContable int, Observaciones varchar(500));
                ALTER TABLE Caja.CuadreCaja ADD UNIQUE (IdCuadreCaja, IdJornadaCaja);
                CREATE TABLE Caja.DotacionesCaja (
                    IdDotacionCaja int IDENTITY PRIMARY KEY,
                    IdJornadaCaja int, Monto decimal(18,2), TipoDotacion varchar(20), Estado varchar(20));
                CREATE TABLE Caja.MovimientosCaja (
                    IdMovimientoCaja bigint IDENTITY PRIMARY KEY,
                    IdJornadaCaja int, Monto decimal(18,2), IdTipoMovimiento int, IdTransaccion bigint);
                CREATE TABLE Caja.TipoMovimientoCaja (IdTipoMovimientoCaja int, Naturaleza char(1), Codigo varchar(30));
                CREATE TABLE Caja.DevolucionesCaja (
                    IdDevolucionCaja int IDENTITY PRIMARY KEY, IdCuadreCaja int NOT NULL,
                    IdJornadaCaja int, IdBovedaDestino int, AutorizadoPor int, Monto decimal(18,2),
                    FechaHora datetime2, Observacion varchar(500), IdMovimientoBoveda bigint,
                    IdFechaContable int, Estado varchar(20) DEFAULT 'REGISTRADA',
                    FOREIGN KEY (IdCuadreCaja, IdJornadaCaja) REFERENCES Caja.CuadreCaja(IdCuadreCaja, IdJornadaCaja));
                CREATE INDEX IX_DevolucionesCaja_Cuadre ON Caja.DevolucionesCaja(IdCuadreCaja);
                CREATE TABLE Caja.DevolucionCajaDenominacion (
                    IdDevolucionCaja int, IdDenominacion int, Cantidad int);
                CREATE TABLE Catalogo.Denominacion (IdDenominacion int PRIMARY KEY, Valor decimal(10,2), Estado char(1));
                CREATE TABLE Boveda.Boveda (
                    IdBoveda int PRIMARY KEY, IdAgencia char(3), Estado char(1),
                    SaldoActual decimal(18,2), LimiteMaximo decimal(18,2));
                CREATE TABLE Boveda.BovedaDenominacion (
                    IdBoveda int, IdDenominacion int, CantidadActual int, FechaActualizacion datetime2,
                    PRIMARY KEY (IdBoveda, IdDenominacion));
                CREATE TABLE Boveda.MovimientoBoveda (
                    IdMovimiento bigint IDENTITY PRIMARY KEY, IdBoveda int, IdBovedaContraparte int,
                    TipoMovimiento varchar(30), Naturaleza char(1), Monto decimal(18,2),
                    SaldoAnterior decimal(18,2), SaldoPosterior decimal(18,2), AutorizadoPor int,
                    IdUsuarioMovimiento int, Observaciones varchar(300), FechaMovimiento datetime2,
                    IdFechaContable int, IdAsientoContable int NULL);
                CREATE TABLE Boveda.MovimientoBovedaDenominacion (
                    IdMovimiento bigint, IdDenominacion int, Cantidad int);
                CREATE TABLE Auditoria.EventoPendiente (
                    IdEvento uniqueidentifier PRIMARY KEY, CodigoEvento varchar(100), Contenido nvarchar(max));
                INSERT Catalogo.Denominacion VALUES (1,10,'A');
                INSERT Boveda.Boveda VALUES (2,'001','A',1000,2000);
            """)
            # Se fija la fecha de la proyección contable de E4-01 sin cambiar el reloj.
            db.execute("""CREATE FUNCTION Contabilidad.fn_IdFechaContable (@FechaHora datetime2)
                       RETURNS int AS BEGIN RETURN CASE WHEN @FechaHora < DATEADD(day,-1,SYSDATETIME()) THEN 286 ELSE 287 END END""")
            # Completa la proyección con los objetos previos al cierre mensual.
            db.execute("""
                ALTER TABLE Contabilidad.PeriodoContable ADD
                    IdPeriodoContable int IDENTITY,
                    FechaCierre datetime2 NULL, CerradoPor int NULL;
                CREATE TABLE Contabilidad.CierreDiario (IdFechaContable int PRIMARY KEY, Estado varchar(20));
                EXEC('CREATE PROCEDURE Contabilidad.usp_CerrarPeriodo AS RETURN 0');
                EXEC('CREATE TRIGGER Contabilidad.trg_PeriodoContable_Cierre ON Contabilidad.PeriodoContable
                      AFTER UPDATE AS BEGIN SET NOCOUNT ON; END');
                DECLARE @Base sysname = DB_NAME();
                EXEC sys.sp_set_session_context N'migration_database', @Base;
            """)
            batches(db, MIGRACIONES / "202612031200_contabilidad_cierre_mensual.up.sql")
            objetos_cierre = """SELECT name, OBJECT_DEFINITION(object_id) FROM sys.objects
                WHERE object_id IN (OBJECT_ID('Contabilidad.usp_CerrarPeriodo'),
                                    OBJECT_ID('Contabilidad.trg_PeriodoContable_Cierre')) ORDER BY name"""
            cierre = db.execute(objetos_cierre).fetchall()
            assert len(cierre) == 2
            batches(db, MIGRACIONES / "202612031220_e709_devolucion_parcial.up.sql")
            batches(db, MIGRACIONES / "202612031220_e709_devolucion_parcial.down.sql")
            batches(db, MIGRACIONES / "202612031220_e709_devolucion_parcial.up.sql")
            assert db.execute(objetos_cierre).fetchall() == cierre
            for inventario in (
                "202612031630_e708_movimiento_caja_denominacion.up.sql",
                "202612031650_e708_inventario_jornada.up.sql",
            ):
                batches(db, MIGRACIONES / inventario)

        def conexion():
            db = connect(nombre)
            db.autocommit = False
            return db

        engine = create_engine("mssql+pyodbc://", creator=conexion)
        try:
            with engine.begin() as conn:
                dev = next(f for f in _familias() if f.codigo == "DEV_CAJA")
                _version(conn, dev, 1, date(2026, 10, 14))
            yield engine
        finally:
            engine.dispose()
    finally:
        with connect("master") as admin:
            admin.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{nombre}]")


def _codigo_problema(detalle: object) -> str:
    assert isinstance(detalle, dict)
    codigo = detalle["code"]
    assert isinstance(codigo, str)
    return codigo


def _jornada(motor, id_jornada):
    with motor.begin() as conn:
        conn.execute(
            text("""INSERT Caja.JornadasCaja VALUES
                 (:id,:cajero,1,'001',SYSDATETIME(),NULL,100,'ABIERTA',NULL)"""),
            {"id": id_jornada, "cajero": ID_CAJERO},
        )


def _devolver(motor, jornada, clave, cantidad):
    datos = DevolucionRequest.model_validate(
        {
            "idBovedaDestino": 2,
            "autorizadoPor": ID_SUPERVISOR,
            "desglose": [{"idDenominacion": 1, "cantidad": cantidad}],
        }
    )
    with motor.connect() as conn:
        service.solicitar_devolucion(
            conn, usuario("CAJERO"), ID_CAJERO, jornada, datos, clave, "127.0.0.1"
        )
    with motor.connect() as conn:
        return service.registrar_devolucion(
            conn,
            usuario("SUPERVISOR"),
            ID_SUPERVISOR,
            jornada,
            datos,
            "127.0.0.1",
            clave,
        )


def test_parcial_concurrencia_reintento_saldo_y_rollback(motor, monkeypatch):
    monkeypatch.setattr(audit, "registrar", lambda evento: None)
    monkeypatch.setattr(
        service.repo,
        "autorizadores_dotacion",
        lambda agencia, cajero, actor: (
            [{"UsuarioID": actor}]
            if actor == ID_SUPERVISOR and agencia == "001"
            else []
        ),
    )
    _jornada(motor, 55)
    barrera = Barrier(2)

    def devolver():
        barrera.wait(timeout=10)
        return _devolver(motor, 55, "parcial-55", 6)

    with ThreadPoolExecutor(max_workers=2) as pool:
        primera, segunda = [
            t.result(timeout=25) for t in (pool.submit(devolver), pool.submit(devolver))
        ]
    assert primera == segunda
    assert primera.id_asiento_contable is not None
    with pytest.raises(HTTPException) as conflicto:
        _devolver(motor, 55, "parcial-55", 2)
    assert _codigo_problema(conflicto.value.detail) == "CLAVE_IDEMPOTENCIA_REUTILIZADA"
    with motor.connect() as conn, pytest.raises(HTTPException) as suplantacion:
        service.registrar_devolucion(
            conn,
            usuario("SUPERVISOR"),
            ID_SUPERVISOR + 1,
            55,
            DevolucionRequest.model_validate(
                {
                    "idBovedaDestino": 2,
                    "desglose": [{"idDenominacion": 1, "cantidad": 6}],
                }
            ),
            "127.0.0.1",
            "parcial-55",
        )
    assert _codigo_problema(suplantacion.value.detail) == "CUSTODIO_NO_HABILITADO"
    with pytest.raises(DBAPIError, match="51117"):
        _devolver(motor, 55, "segunda-55", 5)

    with motor.connect() as conn:
        assert service.saldo_esperado(service._totales(conn, 55)) == Decimal(40)
        assert conn.execute(
            text("""
            SELECT b.SaldoActual, bd.CantidadActual, m.IdAsientoContable, d.IdAsientoContable,
                   p.CodigoPlantilla, a.TotalDebito, a.TotalCredito
            FROM Caja.DevolucionesCaja d
            JOIN Boveda.MovimientoBoveda m ON m.IdMovimiento=d.IdMovimientoBoveda
            JOIN Boveda.Boveda b ON b.IdBoveda=m.IdBoveda
            JOIN Boveda.BovedaDenominacion bd ON bd.IdBoveda=b.IdBoveda
            JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=d.IdAsientoContable
            JOIN Contabilidad.PlantillaAsiento p ON p.IdPlantillaAsiento=a.IdPlantillaAsiento
        """)
        ).one() == (
            1060,
            6,
            primera.id_asiento_contable,
            primera.id_asiento_contable,
            "DEV_CAJA",
            60,
            60,
        )
        assert (
            conn.scalar(
                text(
                    "SELECT COUNT(*) FROM Auditoria.EventoPendiente WHERE JSON_VALUE(Contenido, '$.tipoObjetivo') = 'Boveda.MovimientoBoveda'"
                )
            )
            == 1
        )

    def fallar(*args):
        raise RuntimeError("Fallo contable inducido")

    with monkeypatch.context() as patch:
        patch.setattr(service, "generar_asiento", fallar)
        with pytest.raises(RuntimeError, match="Fallo contable"):
            _devolver(motor, 55, "rollback-55", 2)
    with motor.connect() as conn:
        assert conn.scalar(text("SELECT COUNT(*) FROM Caja.DevolucionesCaja")) == 1
        assert conn.scalar(text("SELECT COUNT(*) FROM Boveda.MovimientoBoveda")) == 1
        assert conn.scalar(text("SELECT SaldoActual FROM Boveda.Boveda")) == 1060
        assert (
            conn.scalar(text("SELECT CantidadActual FROM Boveda.BovedaDenominacion"))
            == 6
        )

    with motor.begin() as conn:
        conn.execute(
            text("""
            INSERT Caja.CuadreCaja
            SELECT 71,55,:cajero,SYSDATETIME(),100,0,0,0,0,SUM(Monto),NULL,NULL,'PENDIENTE',NULL,287,NULL,NULL
            FROM Caja.DevolucionesCaja WHERE IdJornadaCaja=55
        """),
            {"cajero": ID_CAJERO},
        )
    borrador = BorradorConteo.model_validate(
        {"desglose": [{"idDenominacion": 1, "cantidad": 4}]}
    )
    with motor.connect() as conn:
        service.borrador_conteo(conn, usuario("CAJERO"), ID_CAJERO, 55, borrador)
    with motor.connect() as conn:
        sesion_renovada = replace(usuario("CAJERO"), id_sesion="sesion-renovada")
        assert service.borrador_conteo(conn, sesion_renovada, ID_CAJERO, 55) == borrador
    with motor.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE Caja.JornadasCaja SET FechaHoraApertura=DATEADD(day,-2,SYSDATETIME()) WHERE IdJornadaCaja=55"
        )
    with motor.connect() as conn, pytest.raises(HTTPException) as corte:
        service.repo.exigir_jornada_en_dia_contable(
            conn, service.jornada_bloqueada(conn, 55)
        )
    assert _codigo_problema(corte.value.detail) == "JORNADA_FUERA_DE_CORTE"
    with motor.connect() as conn:
        cuenta = service.registrar_conteo(
            conn,
            usuario("CAJERO"),
            ID_CAJERO,
            55,
            ConteoFisico.model_validate({"saldoFinalFisico": "40.00"}),
            "127.0.0.1",
        )
        assert cuenta.total_devoluciones_boveda == 60
        assert cuenta.estado_cuadre == "CUADRADO"
    for clave in ("segunda-55", "rollback-55"):
        with motor.connect() as conn:
            service.cancelar_solicitud_devolucion(
                conn, usuario("CAJERO"), ID_CAJERO, 55, clave, "127.0.0.1"
            )
    with motor.connect() as conn, pytest.raises(HTTPException) as exc:
        service.cerrar_jornada(conn, usuario("CAJERO"), ID_CAJERO, 55, "127.0.0.1")
    assert _codigo_problema(exc.value.detail) == "EFECTIVO_NO_DEVUELTO"

    datos = DevolucionRequest.model_validate(
        {
            "idCuadreCaja": 71,
            "idBovedaDestino": 2,
            "autorizadoPor": ID_SUPERVISOR,
            "desglose": [{"idDenominacion": 1, "cantidad": 4}],
        }
    )
    with motor.connect() as conn:
        service.solicitar_devolucion(
            conn, usuario("CAJERO"), ID_CAJERO, 55, datos, "final-55", "127.0.0.1"
        )
    with motor.connect() as conn:
        final = service.registrar_devolucion(
            conn,
            usuario("SUPERVISOR"),
            ID_SUPERVISOR,
            55,
            datos,
            "127.0.0.1",
            "final-55",
        )
        assert final.id_asiento_contable is not None
    with motor.connect() as conn:
        cerrada = service.cerrar_jornada(
            conn, usuario("CAJERO"), ID_CAJERO, 55, "127.0.0.1"
        )
        assert cerrada.estado == "CERRADA"
    with motor.connect() as conn:
        assert service.saldo_esperado(service._totales(conn, 55)) == Decimal(0)
        assert (
            conn.scalar(text("SELECT CantidadActual FROM Boveda.BovedaDenominacion"))
            == 10
        )
        assert conn.scalar(text("SELECT SaldoActual FROM Boveda.Boveda")) == 1100


def test_faltante_sin_plantilla_revierte_autorizacion(motor, monkeypatch):
    monkeypatch.setattr(audit, "registrar", lambda evento: None)
    _jornada(motor, 56)
    with motor.begin() as conn:
        conn.execute(
            text("""
            INSERT Caja.CuadreCaja VALUES
            (70,56,:cajero,SYSDATETIME(),100,0,0,0,0,0,95,-5,'FALTANTE',NULL,287,NULL,NULL)
        """),
            {"cajero": ID_CAJERO},
        )
    with motor.connect() as conn, pytest.raises(HTTPException) as exc:
        service.autorizar_cuadre(
            conn,
            usuario("SUPERVISOR"),
            ID_SUPERVISOR,
            56,
            AutorizacionCuadre(observaciones="Faltante verificado"),
            "127.0.0.1",
        )
    assert _codigo_problema(exc.value.detail) == "PLANTILLA_NO_DEFINIDA"
    with motor.connect() as conn:
        assert conn.execute(
            text("""
            SELECT IdAutorizadoPor,Observaciones FROM Caja.CuadreCaja WHERE IdCuadreCaja=70
        """)
        ).one() == (None, None)
        assert (
            conn.scalar(
                text("""
            SELECT COUNT(*) FROM Auditoria.EventoPendiente WHERE CodigoEvento='AUTORIZAR_CUADRE'
        """)
            )
            == 0
        )

    familia = next(f for f in _familias() if f.codigo == "CAJA_FALTANTE")
    with motor.begin() as conn:
        _version(conn, familia, 1, date(2026, 10, 14))

    barrera = Barrier(2)

    def autorizar():
        barrera.wait(timeout=10)
        with motor.connect() as conn:
            try:
                service.autorizar_cuadre(
                    conn,
                    usuario("SUPERVISOR"),
                    ID_SUPERVISOR,
                    56,
                    AutorizacionCuadre(observaciones="Faltante verificado"),
                    "127.0.0.1",
                )
            except HTTPException as error:
                return _codigo_problema(error.detail)
        return "AUTORIZADO"

    with ThreadPoolExecutor(max_workers=2) as pool:
        futuros = [pool.submit(autorizar), pool.submit(autorizar)]
        assert {f.result(timeout=25) for f in futuros} == {
            "AUTORIZADO",
            "CUADRE_YA_AUTORIZADO",
        }
    with motor.connect() as conn:
        lineas = conn.execute(
            text("""
            SELECT c.CodigoCuenta,m.TipoMovimiento,m.Monto FROM Contabilidad.AsientoContable a
            JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
            JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
            WHERE a.ClaveEventoContable='DIFERENCIA_CUADRE_CAJA:70'
            ORDER BY m.TipoMovimiento DESC
        """)
        ).all()
        assert lineas == [("19902505", "DEBITO", 5), ("11010510", "CREDITO", 5)]
        assert (
            conn.scalar(
                text("""
            SELECT COUNT(*) FROM Auditoria.EventoPendiente WHERE CodigoEvento='AUTORIZAR_CUADRE'
        """)
            )
            == 1
        )


def test_sobrante_con_plantilla_configurada(motor, monkeypatch):
    monkeypatch.setattr(audit, "registrar", lambda evento: None)
    _jornada(motor, 57)
    with motor.begin() as conn:
        familia = next(f for f in _familias() if f.codigo == "CAJA_SOBRANTE")
        _version(conn, familia, 1, date(2026, 10, 14))
        conn.execute(
            text("""
            INSERT Caja.CuadreCaja VALUES
            (72,57,:cajero,SYSDATETIME(),100,0,0,0,0,0,105,5,'SOBRANTE',NULL,287,NULL,NULL)
        """),
            {"cajero": ID_CAJERO},
        )
    with motor.connect() as conn:
        service.autorizar_cuadre(
            conn,
            usuario("SUPERVISOR"),
            ID_SUPERVISOR,
            57,
            AutorizacionCuadre(observaciones="Sobrante verificado"),
            "127.0.0.1",
        )
    with motor.connect() as conn:
        assert conn.execute(
            text("""
            SELECT c.CodigoCuenta,m.TipoMovimiento,m.Monto FROM Contabilidad.AsientoContable a
            JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
            JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
            WHERE a.ClaveEventoContable='DIFERENCIA_CUADRE_CAJA:72'
            ORDER BY m.TipoMovimiento DESC
        """)
        ).all() == [("11010510", "DEBITO", 5), ("299005", "CREDITO", 5)]
