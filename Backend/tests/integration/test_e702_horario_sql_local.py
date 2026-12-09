"""E7-02: migración y horario de caja en una base local desechable (valores ficticios)."""

import os
from collections.abc import Iterator
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.pool import NullPool

from app.modules.caja import horario
from app.modules.caja import service as caja
from app.modules.parametros import general
from tests.integration.test_e112_sql_local import conectar

pytestmark = pytest.mark.skipif(
    os.getenv("E702_SQL_LOCAL") != "1", reason="Laboratorio SQL Server local"
)
MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations/cooperativa"
ACTOR = "user_prueba_e702"
DESDE = date(2026, 12, 1)
DIAS = ("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES")
# Calendario y fn_IdFechaContable iguales a los de la base real.
ESQUEMA = (
    "CREATE SCHEMA Organizacion",
    "CREATE SCHEMA Contabilidad",
    """CREATE TABLE Organizacion.Agencia
        (IdAgencia char(3) PRIMARY KEY, Estado char(1), IdCiudad int)""",
    "INSERT Organizacion.Agencia VALUES ('001','A',1),('002','A',2)",
    """CREATE TABLE Contabilidad.FechaContable (IdFechaContable int PRIMARY KEY, Fecha date,
        EsFeriado bit DEFAULT 0, HoraCorte time(0) DEFAULT '19:00',
        EsFinDeSemana AS CAST(CASE WHEN DATEDIFF(day,'19000101',Fecha)%7>4 THEN 1 ELSE 0 END AS bit),
        EsDiaContable AS CAST(CASE WHEN EsFeriado=1 OR DATEDIFF(day,'19000101',Fecha)%7>4
            THEN 0 ELSE 1 END AS bit))""",
    """INSERT Contabilidad.FechaContable (IdFechaContable,Fecha)
       SELECT n, DATEADD(day,n-1,'20261201') FROM (SELECT TOP 31
        ROW_NUMBER() OVER (ORDER BY (SELECT 1)) n FROM sys.all_objects) t""",
    """CREATE TABLE Contabilidad.Feriado (IdFeriado int, FechaDesde date, FechaHasta date,
        FestivaLocal bit, IdCiudad int)""",
    """CREATE FUNCTION Contabilidad.fn_IdFechaContable (@FechaHora datetime2) RETURNS int AS
       BEGIN
        DECLARE @d date=CAST(@FechaHora AS date), @corte time(0), @id int;
        SELECT @corte=HoraCorte FROM Contabilidad.FechaContable WHERE Fecha=@d;
        IF @corte IS NOT NULL AND CAST(@FechaHora AS time(7))>=@corte SET @d=DATEADD(day,1,@d);
        SELECT TOP (1) @id=IdFechaContable FROM Contabilidad.FechaContable
        WHERE Fecha>=@d AND EsDiaContable=1 ORDER BY Fecha;
        RETURN @id;
       END""",
)


def migrar(db: pyodbc.Connection, nombre: str, *, confirmar: bool = True) -> None:
    db.execute(
        "EXEC sys.sp_set_session_context N'migration_database', ?",
        db.execute("SELECT DB_NAME()").fetchval() if confirmar else "otra",
    )
    cursor = db.execute((MIGRACIONES / nombre).read_text(encoding="utf-8"))
    while cursor.nextset():
        pass


@pytest.fixture
def base() -> Iterator[str]:
    nombre = "E702H_Test_" + uuid4().hex
    with closing(conectar("master")) as master:
        master.execute(f"CREATE DATABASE [{nombre}]")
        try:
            with closing(conectar(nombre)) as db:
                for sentencia in ESQUEMA:
                    db.execute(sentencia)
                migrar(db, "202611172000_parametros_estructura.up.sql")
                migrar(db, "202612081700_e702_horario_caja.up.sql")
            yield nombre
        finally:
            master.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{nombre}]")


@pytest.fixture
def motor(base: str) -> Engine:
    def abrir() -> pyodbc.Connection:
        conexion = conectar(base)
        conexion.autocommit = False
        return conexion

    motor = create_engine("mssql+pyodbc://", creator=abrir, poolclass=NullPool)
    with motor.begin() as conn:
        conn.execute(
            text(
                "UPDATE v SET Valor='true' FROM Parametros.ParametroValor v"
                " JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro"
                " WHERE p.Clave='FUNCION_CAJA_HORARIO'"
            )
        )
        for dia in DIAS:
            general.programar(
                conn, f"CAJ_HORARIO_{dia}", "08:00-17:00", DESDE, actor=ACTOR
            )
        for dia in ("SABADO", "DOMINGO", "FERIADO"):
            general.programar(conn, f"CAJ_HORARIO_{dia}", "CERRADO", DESDE, actor=ACTOR)
    return motor


def abrir(motor: Engine, momento: str, agencia: str = "001") -> str | None:
    with motor.connect() as conn:
        try:
            horario.exigir(conn, agencia, datetime.fromisoformat(momento))
        except HTTPException as error:
            detalle: Any = error.detail
            return detalle["code"]
    return None


def programar(motor: Engine, clave: str, valor: str, desde: date, agencia=None) -> None:
    with motor.begin() as conn:
        general.programar(
            conn, f"CAJ_HORARIO_{clave}", valor, desde, agencia=agencia, actor=ACTOR
        )


def test_habil_fin_de_semana_y_feriados(motor: Engine) -> None:
    assert abrir(motor, "2026-12-09T09:00") is None
    assert abrir(motor, "2026-12-09T17:00") == "FUERA_DE_HORARIO"
    assert abrir(motor, "2026-12-12T09:00") == "FUERA_DE_HORARIO"
    assert abrir(motor, "2027-01-04T09:00") == "CALENDARIO_SIN_FECHA"
    with motor.begin() as conn:
        conn.execute(
            text(
                "UPDATE Contabilidad.FechaContable SET EsFeriado=1 WHERE Fecha='20261225'"
            )
        )
        conn.execute(
            text("INSERT Contabilidad.Feriado VALUES (1,'20261208','20261209',1,1)")
        )
    assert abrir(motor, "2026-12-25T09:00") == "FUERA_DE_HORARIO"
    # Feriado de la ciudad de la agencia 001; la 002 atiende.
    assert abrir(motor, "2026-12-09T09:00") == "FUERA_DE_HORARIO"
    assert abrir(motor, "2026-12-09T09:00", "002") is None


def test_cambio_de_vigencia_y_agencia(motor: Engine) -> None:
    programar(motor, "MIERCOLES", "10:00-17:00", date(2026, 12, 16))
    assert abrir(motor, "2026-12-09T09:00") is None
    assert abrir(motor, "2026-12-16T09:00") == "FUERA_DE_HORARIO"
    programar(motor, "MIERCOLES", "07:00-10:00", date(2026, 12, 16), "002")
    assert abrir(motor, "2026-12-16T09:00", "002") is None
    assert abrir(motor, "2026-12-16T09:00") == "FUERA_DE_HORARIO"


def test_horario_especial_por_fecha(motor: Engine) -> None:
    programar(motor, "EXCEPCIONES", '["2026-12-09 CERRADO"]', DESDE)
    programar(motor, "EXCEPCIONES", '["2026-12-12 08:00-12:00"]', DESDE, "002")
    assert abrir(motor, "2026-12-09T09:00") == "FUERA_DE_HORARIO"
    assert abrir(motor, "2026-12-09T09:00", "002") == "FUERA_DE_HORARIO"
    assert abrir(motor, "2026-12-12T09:00", "002") is None
    assert abrir(motor, "2026-12-12T09:00") == "FUERA_DE_HORARIO"


def test_la_administracion_rechaza_un_horario_mal_escrito(motor: Engine) -> None:
    with pytest.raises(HTTPException) as error:
        programar(motor, "LUNES", "de 8 a 5", date(2026, 12, 14))
    assert error.value.status_code == 422


def test_la_hora_real_no_es_la_fecha_contable(motor: Engine) -> None:
    """Después del corte del viernes el día contable es el lunes, pero rige el viernes."""
    programar(motor, "VIERNES", "08:00-20:00", date(2026, 12, 11))
    viernes = datetime(2026, 12, 11, 19, 30)
    with motor.connect() as conn:
        assert caja.fecha_contable(conn, viernes) == 14
    assert abrir(motor, viernes.isoformat()) is None


def test_migracion_apagada_repetible_y_reversible(base: str) -> None:
    up, down = (f"202612081700_e702_horario_caja.{s}.sql" for s in ("up", "down"))
    claves = (
        "SELECT COUNT(*) FROM Parametros.Parametro WHERE Clave LIKE '%CAJ%HORARIO%'"
    )
    with closing(conectar(base)) as db:
        valores = "SELECT Valor, CreadoPor FROM Parametros.ParametroValor"
        assert [tuple(f) for f in db.execute(valores).fetchall()] == [("false", None)]
        migrar(db, up)
        assert db.execute(claves).fetchval() == 10
        assert len(db.execute(valores).fetchall()) == 1
        for archivo in (up, down):
            with pytest.raises(pyodbc.Error, match="57964"):
                migrar(db, archivo, confirmar=False)
        migrar(db, down)
        assert db.execute(claves).fetchval() == 0
        migrar(db, up)
        db.execute(
            "INSERT Parametros.ParametroValor (IdParametro,Valor,VigenciaDesde)"
            " SELECT IdParametro,'CERRADO','20261201' FROM Parametros.Parametro"
            " WHERE Clave='CAJ_HORARIO_DOMINGO'"
        )
        with pytest.raises(pyodbc.Error, match="57964"):
            migrar(db, down)
        assert db.execute(claves).fetchval() == 10


def test_apagada_no_restringe(base: str, motor: Engine) -> None:
    with motor.begin() as conn:
        conn.execute(
            text(
                "UPDATE Parametros.ParametroValor SET Valor='false' WHERE Valor='true'"
            )
        )
    assert abrir(motor, "2026-12-13T03:00") is None
