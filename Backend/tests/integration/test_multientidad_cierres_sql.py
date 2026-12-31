"""Cierres de caja, bóveda y contables con dos cooperativas en SQL Server y las políticas
activas.

Laboratorio desechable, solo instancia local y autenticación integrada: crea su base,
usa el generador de políticas, el procedimiento y el disparador del cierre mensual y las
consultas de la aplicación, y la elimina.
"""

import os
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import URL, create_engine
from sqlalchemy.pool import NullPool

from app.core.database import entidad
from app.modules.caja import fin_de_dia
from app.modules.contabilidad import cierre_diario_repository as diario
from app.modules.contabilidad import cierre_mensual_repository as mensual
from app.modules.contabilidad import repository as contabilidad
from scripts import generar_aislamiento as rls

pytestmark = pytest.mark.skipif(
    os.getenv("AIS_CIERRES_SQL_LOCAL") != "1", reason="SQL Server local optativo"
)

_SQL = Path(__file__).resolve().parents[1] / "sql"
_DIA = date(2026, 1, 30)
_DEFECTO = "DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')))"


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


def _preparar(conn) -> None:
    for esquema in ("Contabilidad", "Caja", "Boveda", "Catalogo"):
        conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
    conn.exec_driver_sql(f"""
        CREATE TABLE Contabilidad.FechaContable(
            IdFechaContable int NOT NULL, IdEntidad smallint NOT NULL {_DEFECTO},
            Fecha date NOT NULL, EsDiaContable bit NOT NULL, Anio smallint, Mes tinyint,
            PRIMARY KEY(IdEntidad, IdFechaContable));
        CREATE TABLE Contabilidad.PeriodoContable(
            IdPeriodoContable int IDENTITY PRIMARY KEY,
            IdEntidad smallint NOT NULL {_DEFECTO}, Anio smallint, Mes tinyint,
            Estado varchar(10), FechaCierre datetime2 NULL, CerradoPor int NULL);
        CREATE TABLE Contabilidad.CierreDiario(
            IdFechaContable int NOT NULL, IdEntidad smallint NOT NULL {_DEFECTO},
            Estado varchar(10), FechaInicio datetime2, IniciadoPor int,
            FechaCierre datetime2, CerradoPor int, NumeroAsientos int,
            TotalDebitos decimal(18,2), TotalCreditos decimal(18,2),
            PRIMARY KEY(IdEntidad, IdFechaContable));
        CREATE TABLE Contabilidad.AsientoContable(
            IdAsientoContable int IDENTITY PRIMARY KEY,
            IdEntidad smallint NOT NULL {_DEFECTO}, IdFechaContable int,
            FechaAsiento date, Estado varchar(25),
            TotalDebito decimal(18,2), TotalCredito decimal(18,2));
        CREATE TABLE Contabilidad.MovimientosContables(
            IdEntidad smallint NOT NULL {_DEFECTO}, IdAsientoContable int,
            TipoMovimiento varchar(10), Monto decimal(18,2));
        CREATE TABLE Caja.JornadasCaja(
            IdJornadaCaja int NOT NULL, IdEntidad smallint NOT NULL {_DEFECTO},
            Estado varchar(10), FechaHoraApertura datetime,
            PRIMARY KEY(IdEntidad, IdJornadaCaja));
        CREATE TABLE Boveda.Boveda(
            IdBoveda int NOT NULL, IdEntidad smallint NOT NULL {_DEFECTO},
            IdAgencia char(3), SaldoActual decimal(18,2),
            PRIMARY KEY(IdEntidad, IdBoveda));
        CREATE TABLE Boveda.BovedaDenominacion(
            IdBoveda int, IdEntidad smallint NOT NULL {_DEFECTO},
            IdDenominacion int, CantidadActual int);
        CREATE TABLE Catalogo.Denominacion(IdDenominacion int, Valor decimal(18,2));
    """)
    conn.exec_driver_sql(
        "CREATE FUNCTION Contabilidad.fn_IdFechaContable(@momento datetime) RETURNS int"
        " AS BEGIN RETURN (SELECT IdFechaContable FROM Contabilidad.FechaContable"
        " WHERE Fecha = CAST(@momento AS date)) END"
    )
    for nombre in ("e407_usp_CerrarPeriodo.sql", "e407_trg_PeriodoContable_Cierre.sql"):
        conn.exec_driver_sql((_SQL / nombre).read_text(encoding="utf-8-sig"))
    for esquema, tabla in (
        ("Contabilidad", "FechaContable"),
        ("Contabilidad", "PeriodoContable"),
        ("Contabilidad", "CierreDiario"),
        ("Contabilidad", "AsientoContable"),
        ("Contabilidad", "MovimientosContables"),
        ("Caja", "JornadasCaja"),
        ("Boveda", "Boveda"),
        ("Boveda", "BovedaDenominacion"),
    ):
        conn.exec_driver_sql(
            "EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',"
            f" @level0type=N'SCHEMA', @level0name=N'{esquema}',"
            f" @level1type=N'TABLE', @level1name=N'{tabla}'"
        )
    # El SQL generado exige confirmar la base destino
    conn.exec_driver_sql(
        "DECLARE @db sysname=DB_NAME();"
        " EXEC sys.sp_set_session_context N'migration_database',@db;"
    )
    conn.exec_driver_sql(rls._base()["00_base.up.sql"])
    politicas = rls.politicas(conn.execute(rls.TABLAS_SQL).mappings().all())
    for nombre, sql in sorted(politicas.items()):
        if nombre.endswith(".up.sql") or nombre.startswith("activar_"):
            conn.exec_driver_sql(sql)
    conn.commit()


@contextmanager
def _en(motor, numero: int):
    with (
        entidad.en_entidad(entidad.Entidad(numero)),
        motor.connect() as conn,
        conn.begin(),
    ):
        yield conn


@pytest.fixture
def motor():
    base = "LabAISCierres_" + uuid4().hex
    with (
        entidad.en_entidad(entidad.Entidad(1)),
        _motor("master")
        .connect()
        .execution_options(isolation_level="AUTOCOMMIT") as admin,
    ):
        admin.exec_driver_sql(f"CREATE DATABASE [{base}]")
        try:
            motor = _motor(base)
            with motor.connect() as conn:
                _preparar(conn)
            entidad.instalar_contexto(motor)
            for numero in (1, 2):
                with _en(motor, numero) as conn:
                    conn.exec_driver_sql(
                        "INSERT Contabilidad.FechaContable"
                        "(IdFechaContable,Fecha,EsDiaContable,Anio,Mes)"
                        " VALUES(1,'2026-01-30',1,2026,1)"
                    )
                    conn.exec_driver_sql(
                        "INSERT Contabilidad.PeriodoContable(Anio,Mes,Estado)"
                        " VALUES(2026,1,'ABIERTO')"
                    )
            # Solo B tiene una caja abierta y una bóveda descuadrada, en la agencia 001
            with _en(motor, 2) as conn:
                conn.exec_driver_sql(
                    "INSERT Caja.JornadasCaja(IdJornadaCaja,Estado,FechaHoraApertura)"
                    " VALUES(1,'ABIERTA','2026-01-30T09:00:00')"
                )
                conn.exec_driver_sql(
                    "INSERT Boveda.Boveda(IdBoveda,IdAgencia,SaldoActual)"
                    " VALUES(1,'001',100)"
                )
            yield motor
        finally:
            admin.exec_driver_sql(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.exec_driver_sql(f"DROP DATABASE [{base}]")


def test_la_caja_y_la_boveda_de_b_no_cuentan_en_el_cierre_de_a(motor):
    with _en(motor, 1) as a:
        assert diario.jornadas_abiertas(a, _DIA) == 0
        assert fin_de_dia.bovedas_descuadradas(a, "001") == []
    with _en(motor, 2) as b:
        assert diario.jornadas_abiertas(b, _DIA) == 1
        assert fin_de_dia.bovedas_descuadradas(b, "001") == [{"Id": 1}]


@pytest.mark.parametrize(("entidad_cierra", "entidad_abierta"), [(1, 2), (2, 1)])
def test_cerrar_el_dia_y_el_mes_de_a_no_cambia_nada_de_b(
    motor, entidad_cierra, entidad_abierta
):
    with _en(motor, entidad_cierra) as a:
        contabilidad.bloquear_dia_contable(a, 1)
        contabilidad.bloquear_contabilizacion(a)
        diario.insertar_cierre(
            a,
            {
                "id": 1,
                "actor": 7,
                "numero_asientos": 0,
                "total_debitos": 0,
                "total_creditos": 0,
            },
        )
        # El cierre sigue excluyendo a otras transacciones de su cooperativa.
        with _en(motor, entidad_cierra) as otra:
            assert (
                otra.exec_driver_sql("""
                DECLARE @entidad smallint=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'));
                DECLARE @recurso nvarchar(255)=CONCAT(N'Contabilidad.ContabilizarAsiento',
                    CASE WHEN @entidad<>1 THEN CONCAT(N':',@entidad) END);
                SELECT APPLOCK_TEST(N'public', @recurso, N'Exclusive', N'Transaction');
            """).scalar_one()
                == 0
            )
            assert (
                contabilidad.fijar_dia_contable(otra, datetime(2026, 1, 30, 12)) is None
            )
        # Con el cierre de A sin confirmar, B toma su propio bloqueo sin esperar
        with _en(motor, entidad_abierta) as b:
            b.exec_driver_sql("SET LOCK_TIMEOUT 2000")
            assert contabilidad.fijar_dia_contable(b, datetime(2026, 1, 30, 12)) == 1
            contabilidad.bloquear_contabilizacion(b)
            assert not contabilidad.dia_cerrado(b, 1)
            assert contabilidad.periodo_abierto(b, _DIA)
    with _en(motor, entidad_cierra) as a:
        mensual.cerrar_periodo(a, 2026, 1, 7)
    with _en(motor, entidad_cierra) as a:
        assert contabilidad.dia_cerrado(a, 1)
        assert not contabilidad.periodo_abierto(a, _DIA)
    with _en(motor, entidad_abierta) as b:
        assert not contabilidad.dia_cerrado(b, 1)
        assert contabilidad.periodo_abierto(b, _DIA)
        assert diario.ultimo_cerrado(b) is None
        dia = diario.dia_por_fecha(b, _DIA)
        assert dia is not None and dia["estado_cierre"] is None
