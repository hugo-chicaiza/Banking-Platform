"""E4-05 against a new synthetic database on the local SQL Server only."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text

from app.modules.contabilidad import calendario_service as calendario
from tests.integration.e201_sql_lab import batches
from tests.sesion import usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.environ.get("E405_SQL_LOCAL") != "1", reason="E4-05 local SQL lab disabled"
)
_MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202611301530_contabilidad_calendario_anual.up.sql"
)
_ODBC = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
)


@pytest.fixture
def engine():
    db = f"CooperativaDB_E405_Lab_{uuid4().hex[:10]}"
    with pyodbc.connect(_ODBC + "DATABASE=master;", autocommit=True) as master:
        master.execute(f"CREATE DATABASE [{db}]")
    with pyodbc.connect(_ODBC + f"DATABASE={db};", autocommit=True) as local:
        for sql in (
            "CREATE SCHEMA Contabilidad",
            "CREATE SCHEMA Parametros",
            "CREATE SCHEMA Auditoria",
            "CREATE SCHEMA Sistema",
            "CREATE TABLE Auditoria.TipoEvento (CodigoEvento varchar(50) PRIMARY KEY, Modulo varchar(20), Severidad varchar(20), EnTransaccion bit)",
            "CREATE TABLE Sistema.Tarea (Codigo varchar(50) PRIMARY KEY, Descripcion nvarchar(150), Modulo varchar(20), Programacion nvarchar(30), PermiteManual bit, VentanaEsperadaMin int)",
            """CREATE TABLE Contabilidad.FechaContable(
                IdFechaContable int IDENTITY PRIMARY KEY, Fecha date UNIQUE NOT NULL,
                NumeroDiaSemana tinyint NOT NULL, NombreDiaSemana varchar(15) NOT NULL,
                EsFeriado bit NOT NULL, IdFeriado int NULL, FechaRegistro datetime2 NOT NULL,
                HoraCorte time(0) NOT NULL,
                EsFinDeSemana AS CONVERT(bit, CASE WHEN NumeroDiaSemana >= 6 THEN 1 ELSE 0 END),
                EsDiaContable AS CONVERT(bit, CASE WHEN NumeroDiaSemana < 6 AND EsFeriado = 0
                    THEN 1 ELSE 0 END))""",
            """CREATE TABLE Contabilidad.PeriodoContable(
                IdPeriodoContable int IDENTITY PRIMARY KEY, Anio int NOT NULL, Mes int NOT NULL,
                Estado varchar(10), CerradoPor int NULL, FechaCierre datetime2 NULL,
                UNIQUE (Anio, Mes))""",
            "CREATE TABLE Contabilidad.Feriado (IdFeriado int PRIMARY KEY, Nombre varchar(50))",
            "INSERT Contabilidad.Feriado VALUES (1, 'Ejemplo ficticio')",
            "CREATE TABLE Parametros.Parametro (IdParametro int, Clave varchar(30), TipoDato varchar(20), Estado char(1))",
            "CREATE TABLE Parametros.ParametroValor (IdParametro int, Valor varchar(20), VigenciaDesde date, VigenciaHasta date)",
            "INSERT Parametros.Parametro VALUES (1, 'CON_HORA_CORTE', 'Hora', 'A')",
            "INSERT Parametros.ParametroValor VALUES (1, '19:00', '20280101', NULL)",
            "CREATE TABLE Contabilidad.PruebaAuditoria (Evento varchar(40))",
            "CREATE FUNCTION Contabilidad.fn_IdFechaContable(@FechaHora datetime2) RETURNS int AS BEGIN RETURN NULL; END",
            "DECLARE @db sysname = DB_NAME(); EXEC sys.sp_set_session_context N'migration_database', @db;",
        ):
            local.execute(sql)
        batches(local, _MIGRACION)
        seguridad = _MIGRACION.parents[1] / "seguridad" / _MIGRACION.name
        batches(local, seguridad)
        assert local.execute(
            "SELECT EnTransaccion FROM Auditoria.TipoEvento WHERE CodigoEvento='CON_CALENDARIO_GENERADO'"
        ).fetchval()
        assert (
            local.execute(
                "SELECT VentanaEsperadaMin FROM Sistema.Tarea WHERE Codigo='CON_AVISO_CALENDARIO'"
            ).fetchval()
            == 1440
        )
    eng = create_engine(
        "mssql+pyodbc://", creator=lambda: pyodbc.connect(_ODBC + f"DATABASE={db};")
    )
    try:
        yield eng
    finally:
        eng.dispose()


def test_generacion_bisiesta_traslado_corte_huecos_y_reversion(engine, monkeypatch):
    monkeypatch.setattr(calendario, "_ahora", lambda conn: datetime(2027, 11, 1))
    usuario = usuario_con_roles("CONTADOR")

    class Auditoria:
        def confirmar(self, conn, **kwargs):
            conn.execute(
                text(
                    "INSERT Contabilidad.PruebaAuditoria VALUES ('CON_CALENDARIO_GENERADO')"
                )
            )
            if falla_auditoria:
                raise RuntimeError("auditoria")

    @contextmanager
    def auditar(*args):
        yield Auditoria()

    monkeypatch.setattr(calendario, "auditar", auditar)
    with engine.connect() as conn:
        assert calendario.aviso_calendario_siguiente(conn)
        conn.rollback()
        with pytest.raises(HTTPException) as error:
            calendario.generar_anual(conn, 2028, usuario, "")
        assert (
            cast(dict[str, str], error.value.detail)["code"]
            == "CONFIGURACION_CALENDARIO_FALTANTE"
        )

    monkeypatch.setattr(
        calendario, "feriados_efectivos", lambda conn, anio: {date(2028, 2, 28): 1}
    )
    with engine.connect() as conn:
        falla_auditoria = True
        with pytest.raises(RuntimeError, match="auditoria"):
            calendario.generar_anual(conn, 2028, usuario, "")
        assert calendario._estado(conn, 2028) == (0, 0)
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Contabilidad.PruebaAuditoria")
            ).scalar_one()
            == 0
        )
        conn.rollback()

        falla_auditoria = False

        def intentar():
            with engine.connect() as sesion:
                try:
                    return calendario.generar_anual(sesion, 2028, usuario, "")
                except HTTPException as exc:
                    return cast(dict[str, str], exc.detail)["code"]

        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            resultados = list(ejecutor.map(lambda _: intentar(), range(2)))
        assert "CALENDARIO_EXISTENTE" in resultados
        assert {
            "anio": 2028,
            "dias_generados": 366,
            "periodos_generados": 12,
        } in resultados
        anual = calendario.consultar_anual(conn, 2028)
        assert not anual["aviso_calendario_siguiente"]
        dias = {fila["fecha"]: fila for fila in anual["dias"]}
        assert dias[date(2028, 2, 27)]["es_fin_de_semana"]
        assert dias[date(2028, 2, 28)]["nombre_feriado"] == "Ejemplo ficticio"
        assert dias[date(2028, 2, 29)]["estado_dia"] == "ABIERTO"
        assert len(calendario.consultar_periodos(conn, 2028)) == 12

        def fecha_contable(instante):
            return conn.execute(
                text(
                    "SELECT Contabilidad.fn_IdFechaContable(CONVERT(datetime2(7), :instante))"
                ),
                {"instante": instante},
            ).scalar_one()

        assert (
            fecha_contable("2028-02-25T18:59:59.9999999")
            == dias[date(2028, 2, 25)]["id_fecha_contable"]
        )
        assert (
            fecha_contable("2028-02-25T19:00:00.0000000")
            == dias[date(2028, 2, 29)]["id_fecha_contable"]
        )
        conn.execute(text("DELETE Contabilidad.FechaContable WHERE Fecha = '20280227'"))
        assert fecha_contable("2028-02-25T19:00:00.0000000") is None
        with pytest.raises(HTTPException) as error:
            calendario.consultar_anual(conn, 2028)
        assert (
            cast(dict[str, str], error.value.detail)["code"] == "CALENDARIO_INCOMPLETO"
        )
        conn.rollback()
