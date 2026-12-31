"""Reanudación y atomicidad del ejecutor de lotes en SQL Server aislado."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, create_engine, text

from app.core.database.entidad import Entidad, en_entidad, instalar_contexto
from app.modules.contabilidad.cierre_lotes import Avance, procesar_lote, publicar_cierre
from scripts.generar_aislamiento import _base, politicas

pytestmark = pytest.mark.skipif(
    os.getenv("OPE_I01_SQL_LOCAL") != "1",
    reason="Requiere SQL Server aislado en 127.0.0.1:11435.",
)
_MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612292030_ope_i01_cierre_etapas.up.sql"
)


@pytest.fixture
def motor_cierre():
    clave = os.environ["OPE_I01_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;DATABASE="
    )
    nombre = f"BankingOPELotes_{uuid4().hex}"
    with closing(
        pyodbc.connect(cadena + "master", autocommit=True, timeout=8)
    ) as admin:
        assert admin.execute(
            "SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))"
        ).fetchval() in (
            2,
            3,
            4,
            9,
        )
        admin.execute(f"CREATE DATABASE [{nombre}]")
        motor = None
        try:
            with closing(
                pyodbc.connect(cadena + nombre, autocommit=True, timeout=8)
            ) as conn:
                assert conn.execute("SELECT DB_NAME()").fetchval() == nombre
                _preparar(conn, nombre)
            motor = create_engine(
                "mssql+pyodbc://",
                creator=lambda: pyodbc.connect(cadena + nombre, timeout=8),
            )
            instalar_contexto(motor)
            yield motor
        finally:
            if motor is not None:
                motor.dispose()
            assert nombre.startswith("BankingOPELotes_")
            admin.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{nombre}]")


def _preparar(conn, nombre):
    conn.execute("EXEC sys.sp_set_session_context N'migration_database',?", nombre)
    conn.execute("CREATE SCHEMA Contabilidad")
    conn.execute("""
        CREATE ROLE multientidad_aplicacion;
        CREATE TABLE Contabilidad.FechaContable(IdFechaContable int NOT NULL PRIMARY KEY);
        CREATE TABLE Contabilidad.CierreDiario (
            IdEntidad smallint NOT NULL,IdFechaContable int NOT NULL,Estado varchar(10) NOT NULL,
            FechaCierre datetime2 NULL, CerradoPor int NULL, NumeroAsientos int NULL,
            TotalDebitos decimal(18,2) NULL, TotalCreditos decimal(18,2) NULL,
            PRIMARY KEY(IdEntidad,IdFechaContable)
        );
        CREATE TABLE Contabilidad.AsientoContable (
            IdEntidad smallint NOT NULL, IdAsiento int NOT NULL, IdFechaContable int NOT NULL,
            Estado varchar(16) NOT NULL, TotalDebito decimal(18,2) NOT NULL,
            TotalCredito decimal(18,2) NOT NULL, PRIMARY KEY(IdEntidad,IdAsiento)
        );
        CREATE TABLE Contabilidad.LoteCuentaQA (
            IdEntidad smallint NOT NULL,IdCuenta int NOT NULL,
            PRIMARY KEY(IdEntidad,IdCuenta)
        );
        CREATE TABLE Contabilidad.LoteAsientoQA (
            IdEntidad smallint NOT NULL,IdCuenta int NOT NULL,
            Debe decimal(18,2) NOT NULL,Haber decimal(18,2) NOT NULL,
            PRIMARY KEY(IdEntidad,IdCuenta)
        );
        INSERT Contabilidad.FechaContable VALUES(5);
        INSERT Contabilidad.CierreDiario(IdEntidad,IdFechaContable,Estado)
        VALUES(41,5,'EN_CIERRE'),(42,5,'EN_CIERRE');
        WITH orden AS (
            SELECT 1 AS n UNION ALL SELECT n+1 FROM orden WHERE n<50000
        )
        INSERT Contabilidad.LoteCuentaQA SELECT 41,n FROM orden OPTION(MAXRECURSION 0);
        INSERT Contabilidad.LoteCuentaQA VALUES(42,1);
    """)
    conn.execute(_base()["00_base.up.sql"])
    sql = politicas(
        [
            {
                "esquema": "Contabilidad",
                "tabla": nombre_tabla,
                "grupo": "Propia",
                "tipo": "smallint",
            }
            for nombre_tabla in (
                "CierreDiario",
                "LoteCuentaQA",
                "LoteAsientoQA",
                "AsientoContable",
            )
        ]
    )
    conn.execute(sql["10_politica_Contabilidad.up.sql"])
    conn.execute(sql["activar_Contabilidad.sql"])
    conn.execute(_MIGRACION.read_text(encoding="utf-8"))
    conn.execute(_MIGRACION.read_text(encoding="utf-8"))


def _asentar(conn: Connection, cursor: int, limite: int) -> Avance:
    ultimo, cantidad = conn.execute(
        text("""
        SET NOCOUNT ON;
        DECLARE @aplicados TABLE(IdCuenta int);
        INSERT Contabilidad.LoteAsientoQA (IdEntidad,IdCuenta,Debe,Haber)
        OUTPUT inserted.IdCuenta INTO @aplicados
        SELECT TOP (:limite) IdEntidad,IdCuenta,0.01,0.01
        FROM Contabilidad.LoteCuentaQA WHERE IdCuenta>:cursor ORDER BY IdCuenta;
        SELECT COALESCE(MAX(IdCuenta),:cursor),COUNT(*) FROM @aplicados;
    """),
        {"cursor": cursor, "limite": limite},
    ).one()
    return Avance(ultimo, cantidad, cantidad < limite)


def test_lotes_de_50000_claves_reanudables_y_atomicos(motor_cierre):
    motor = motor_cierre
    etapa = "ASIENTOS_QA"
    inicio = Event()
    continuar = Event()

    def fallar(conn, cursor, limite):
        _asentar(conn, cursor, limite)
        raise RuntimeError("Interrupción sintética")

    def esperar(conn, cursor, limite):
        inicio.set()
        assert continuar.wait(5)
        return _asentar(conn, cursor, limite)

    def otro_ejecutor():
        with en_entidad(Entidad(41)):
            return procesar_lote(motor, 5, etapa, esperar, limite=1000)

    with en_entidad(Entidad(41)):
        primero = procesar_lote(motor, 5, etapa, _asentar, limite=1000)
        assert (primero.estado, primero.procesados) == ("PENDIENTE", 1000)
        with pytest.raises(RuntimeError, match="Interrupción sintética"):
            procesar_lote(motor, 5, etapa, fallar, limite=1000)
        with motor.connect() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT COUNT(*) FROM Contabilidad.LoteAsientoQA"
                ).scalar_one()
                == 1000
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT UltimaClave FROM Contabilidad.CierreDiarioEtapa"
                ).scalar_one()
                == 1000
            )
        # REQ cruce K-DES-07
        with ThreadPoolExecutor(max_workers=1) as workers:
            futuro = workers.submit(otro_ejecutor)
            try:
                assert inicio.wait(5)
                rival = procesar_lote(motor, 5, etapa, fallar, limite=1000)
                assert rival.estado == "OCUPADO"
            finally:
                continuar.set()
            final = futuro.result(timeout=8)
            assert final.procesados == 2000

        mayor = 0.0
        for _ in range(50):
            t = monotonic()
            final = procesar_lote(motor, 5, etapa, _asentar, limite=1000)
            mayor = max(mayor, monotonic() - t)
            if final.estado == "COMPLETA":
                break
        assert (final.estado, final.procesados) == ("COMPLETA", 50000)
        assert mayor < 10
        assert procesar_lote(motor, 5, etapa, fallar, limite=1000) == final
        with motor.connect() as conn:
            cantidad, debe, haber = conn.exec_driver_sql(
                "SELECT COUNT(*),SUM(Debe),SUM(Haber) FROM Contabilidad.LoteAsientoQA"
            ).one()
            assert (cantidad, debe, haber) == (50000, 500, 500)
            assert (
                conn.exec_driver_sql(
                    "SELECT Estado FROM Contabilidad.CierreDiario"
                ).scalar_one()
                == "EN_CIERRE"
            )

    with en_entidad(Entidad(42)):
        with motor.connect() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT COUNT(*) FROM Contabilidad.CierreDiarioEtapa"
                ).scalar_one()
                == 0
            )
        separado = procesar_lote(motor, 5, etapa, _asentar, limite=1000)
        assert (separado.estado, separado.procesados) == ("COMPLETA", 1)
    print(f"Lote sintético máximo medido: {mayor:.3f} s")


def test_publicar_espera_etapas_y_confirma_solo_totales_cuadrados(motor_cierre):
    etapas = frozenset({"ASIENTOS_QA", "INTERESES_QA"})

    def listo(_conn, cursor, _limite):
        return Avance(cursor, 0, True)

    with en_entidad(Entidad(42)), motor_cierre.begin() as conn:
        conn.exec_driver_sql(
            "INSERT Contabilidad.AsientoContable VALUES (42,1,5,'CONTABILIZADO',99,99)"
        )
    with en_entidad(Entidad(41)):
        procesar_lote(motor_cierre, 5, "ASIENTOS_QA", listo)
        with (
            pytest.raises(HTTPException, match="CIERRE_ETAPAS_PENDIENTES"),
            motor_cierre.begin() as conn,
        ):
            publicar_cierre(conn, 5, etapas, 16)
        procesar_lote(motor_cierre, 5, "INTERESES_QA", listo)
        with motor_cierre.begin() as conn:
            conn.exec_driver_sql(
                "INSERT Contabilidad.AsientoContable VALUES (41,1,5,'CONTABILIZADO',50,40)"
            )
        with (
            pytest.raises(HTTPException, match="CIERRE_DESCUADRADO"),
            motor_cierre.begin() as conn,
        ):
            publicar_cierre(conn, 5, etapas, 16)
        with motor_cierre.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE Contabilidad.AsientoContable SET TotalCredito=50 WHERE IdAsiento=1"
            )
        with (
            pytest.raises(RuntimeError, match="Fallo del registro"),
            motor_cierre.begin() as conn,
        ):
            publicar_cierre(conn, 5, etapas, 16)
            raise RuntimeError("Fallo del registro")
        with motor_cierre.begin() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT Estado FROM Contabilidad.CierreDiario"
                ).scalar_one()
                == "EN_CIERRE"
            )
            resultado = publicar_cierre(conn, 5, etapas, 16)
        assert (
            resultado["numero_asientos"],
            resultado["total_debitos"],
            resultado["total_creditos"],
        ) == (1, 50, 50)
        with motor_cierre.begin() as conn:
            assert publicar_cierre(conn, 5, etapas, 17) == resultado
            assert (
                conn.exec_driver_sql(
                    "SELECT CerradoPor FROM Contabilidad.CierreDiario"
                ).scalar_one()
                == 16
            )

    with en_entidad(Entidad(42)), motor_cierre.begin() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT Estado FROM Contabilidad.CierreDiario"
            ).scalar_one()
            == "EN_CIERRE"
        )
    with pytest.raises(HTTPException, match="ENTIDAD_NO_RESUELTA"):
        procesar_lote(motor_cierre, 5, "ASIENTOS_QA", listo)


def test_el_lote_revierte_ante_un_bloqueo_y_restaura_la_sesion(motor_cierre):
    etapa = "ESPERA_QA"
    motor = motor_cierre
    with en_entidad(Entidad(41)):
        with motor.connect() as conn:
            estado_previo = conn.exec_driver_sql(
                "SELECT @@LOCK_TIMEOUT, @@OPTIONS & 512"
            ).one()
        with motor.begin() as bloqueante:
            bloqueante.exec_driver_sql("""
                UPDATE Contabilidad.CierreDiario SET Estado='EN_CIERRE'
                WHERE IdEntidad=41 AND IdFechaContable=5
            """)
            inicio = monotonic()
            with pytest.raises(HTTPException, match="CIERRE_LOTE_LENTO"):
                procesar_lote(motor, 5, etapa, _asentar)
            assert monotonic() - inicio < 10
        with motor.connect() as conn:
            assert (
                conn.exec_driver_sql("SELECT @@LOCK_TIMEOUT, @@OPTIONS & 512").one()
                == estado_previo
            )
            assert (
                conn.execute(
                    text(
                        "SELECT COUNT(*) FROM Contabilidad.CierreDiarioEtapa WHERE Etapa=:etapa"
                    ),
                    {"etapa": etapa},
                ).scalar_one()
                == 0
            )
        resultado = procesar_lote(motor, 5, etapa, _asentar)
        assert (resultado.estado, resultado.procesados) == ("PENDIENTE", 250)
