"""Bloqueo y numeración de CAJ-09 en SQL Server local descartable."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Barrier

import pytest
from sqlalchemy import Connection, text

from app.modules.transacciones.contabilidad_ventanilla import DependenciasDeposito
from app.modules.transacciones.dependencias import Numeracion
from tests.integration.test_e201_auditoria_sql_lab import base_local, motor

pytestmark = pytest.mark.skipif(
    os.getenv("E7_NUMERACION_SQL") != "1", reason="Laboratorio SQL Server local"
)


def test_consecutivos_paralelos_y_rollback_sql() -> None:
    with base_local() as base:
        engine = motor(base)
        try:
            with engine.begin() as conn:
                conn.execute(text("CREATE SCHEMA Transacciones"))
                conn.execute(
                    text("""
                    CREATE TABLE Transacciones.Transaccion (
                        FechaSistema date NOT NULL,
                        Secuencial char(6) NOT NULL,
                        NumeroComprobante varchar(30) NOT NULL UNIQUE,
                        RRN char(12) NOT NULL UNIQUE,
                        STAN char(6) NOT NULL,
                        UNIQUE (FechaSistema, Secuencial)
                    )
                """)
                )
                migracion = (
                    Path(__file__).resolve().parents[2]
                    / "migrations/cooperativa/202612011000_e7401_secuencia_comprobante.up.sql"
                )
                # Como el ejecutor E0-01: confirma la base destino antes de migrar.
                conn.exec_driver_sql(
                    "EXEC sys.sp_set_session_context N'migration_database', ?",
                    (conn.exec_driver_sql("SELECT DB_NAME()").scalar(),),
                )
                conn.exec_driver_sql(migracion.read_text(encoding="utf-8"))
                diaria = migracion.with_name(
                    "202612011200_e7401_secuencia_diaria.up.sql"
                )
                down = diaria.with_name("202612011200_e7401_secuencia_diaria.down.sql")
                for ruta in (diaria, diaria, down, diaria):
                    conn.exec_driver_sql(ruta.read_text(encoding="utf-8"))
                conn.exec_driver_sql("""
                    INSERT Transacciones.Transaccion
                    VALUES ('2026-11-29','000125','VEN-001-0000125','261129000125','000125'),
                           ('2026-11-29','000999','VEN-002-0000999','261129000999','000999');
                """)
                # Catálogo mínimo: canal VENT y la fila Deposito (prefijo y procesamiento).
                conn.exec_driver_sql("CREATE SCHEMA Canal")
                conn.exec_driver_sql("""
                    CREATE TABLE Canal.Canal (
                        IdCanal int NOT NULL PRIMARY KEY, CodigoCanal varchar(10) NOT NULL,
                        Estado char(1) NOT NULL, RequiereJornadaCaja bit NOT NULL
                    );
                    INSERT Canal.Canal VALUES (4, 'VENT', 'A', 1);
                    CREATE TABLE Transacciones.TipoTransaccionCanal (
                        CodigoTipo varchar(30) NOT NULL, IdCanal int NOT NULL,
                        PrefijoComprobante char(3) NULL, CodigoProcesamiento char(6) NULL,
                        CodigoTipoAsiento varchar(30) NULL,
                        CodigoMovimientoCaja varchar(20) NULL, Permitido bit NOT NULL,
                        PRIMARY KEY (CodigoTipo, IdCanal)
                    );
                    INSERT Transacciones.TipoTransaccionCanal
                    VALUES ('Deposito', 4, 'VEN', '210000', 'CAJA_DEPOSITO', 'DEPOSITO', 1);
                """)
                adaptador = DependenciasDeposito().con_canal(conn)
            ahora = datetime(2026, 11, 30, 11)
            entrada_simultanea = Barrier(2)

            def numerar_y_guardar(conn: Connection) -> Numeracion:
                numero = adaptador.numerar_deposito(conn, ahora, "001")
                conn.execute(
                    text("""
                            INSERT Transacciones.Transaccion
                                (FechaSistema, Secuencial, NumeroComprobante, RRN, STAN)
                            VALUES (:fecha, :secuencial, :comprobante, :rrn, :stan)
                        """),
                    {
                        "fecha": ahora.date(),
                        "secuencial": numero.secuencial,
                        "comprobante": numero.numero_comprobante,
                        "rrn": numero.rrn,
                        "stan": numero.stan,
                    },
                )
                return numero

            def registrar() -> str:
                entrada_simultanea.wait(timeout=10)
                with engine.begin() as conn:
                    return numerar_y_guardar(conn).numero_comprobante

            with ThreadPoolExecutor(max_workers=2) as ejecutores:
                registros = [ejecutores.submit(registrar) for _ in range(2)]
                assert sorted(r.result(timeout=20) for r in registros) == [
                    "VEN-001-0000126",
                    "VEN-001-0000127",
                ]
            with engine.connect() as conn:
                with conn.begin() as trx:
                    anterior = numerar_y_guardar(conn)
                    trx.rollback()
                with conn.begin():
                    posterior = adaptador.numerar_deposito(conn, ahora, "001")
            with engine.connect() as conn:
                assert (
                    conn.scalar(
                        text("SELECT UltimoNumero FROM Transacciones.SecuenciaDiaria")
                    )
                    == 3
                )
            assert anterior == posterior
            assert posterior.secuencial == "000003"
            assert posterior.numero_comprobante == "VEN-001-0000128"
            assert posterior.codigo_procesamiento == "210000"
        finally:
            engine.dispose()
