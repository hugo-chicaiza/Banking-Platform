"""Migración de horarios en una base desechable de SQL Server local."""

import os
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest

from scripts.generar_aislamiento import _base, politicas, rol

pytestmark = pytest.mark.skipif(
    os.environ.get("PAR_I04_SQL_LOCAL") != "1",
    reason="Requiere SQL Server aislado en 127.0.0.1:11435.",
)
MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612281740_par_i04_horario_canal"
)


def test_horario_por_entidad_y_reversion_segura() -> None:
    clave = os.environ["PAR_I04_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;DATABASE="
    )
    nombre = f"BankingPARHorario_{uuid4().hex}"
    with closing(
        pyodbc.connect(cadena + "master", autocommit=True, timeout=8)
    ) as master:
        master.execute(f"CREATE DATABASE [{nombre}]")
        try:
            with closing(
                pyodbc.connect(cadena + nombre, autocommit=True, timeout=8)
            ) as conn:
                _comprobar(conn, nombre)
        finally:
            master.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{nombre}]")


def _comprobar(conn: pyodbc.Connection, nombre: str) -> None:
    conn.execute("EXEC sys.sp_set_session_context N'migration_database',?", nombre)
    conn.execute("CREATE SCHEMA Canal")
    conn.execute("""
        CREATE TABLE Canal.Canal(IdCanal int PRIMARY KEY);
        INSERT Canal.Canal VALUES (1);
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
           @level0type=N'SCHEMA',@level0name=N'Canal',@level1type=N'TABLE',@level1name=N'Canal';
        CREATE TABLE Canal.OtraConfiguracion(IdEntidad smallint NOT NULL);
    """)
    conn.execute(_base()["00_base.up.sql"])
    archivos = politicas(
        [
            {
                "esquema": "Canal",
                "tabla": "OtraConfiguracion",
                "grupo": "Propia",
                "tipo": "smallint",
            }
        ]
    )
    conn.execute(archivos["10_politica_Canal.up.sql"])
    conn.execute(archivos["activar_Canal.sql"])
    conn.execute(rol([])["20_rol.up.sql"])
    up = MIGRACION.with_suffix(".up.sql").read_text(encoding="utf-8")
    down = MIGRACION.with_suffix(".down.sql").read_text(encoding="utf-8")
    conn.execute(up)
    conn.execute(up)
    conn.execute(down)
    conn.execute(down)
    conn.execute(up)
    conn.execute("CREATE USER qa_horarios WITHOUT LOGIN")
    conn.execute("ALTER ROLE multientidad_aplicacion ADD MEMBER qa_horarios")
    conn.execute("EXECUTE AS USER='qa_horarios'")
    try:
        conn.execute("EXEC sys.sp_set_session_context N'IdEntidad',41")
        conn.execute(
            "INSERT Canal.HorarioAtencion(IdCanal,DiaISO,AbreMinuto,CierraMinuto) VALUES(1,1,480,1020)"
        )
        with pytest.raises(pyodbc.Error, match="CK_HorarioAtencion_Intervalo"):
            conn.execute(
                "INSERT Canal.HorarioAtencion(IdCanal,DiaISO,AbreMinuto) VALUES(1,2,480)"
            )
        with pytest.raises(pyodbc.Error):
            conn.execute(
                "INSERT Canal.HorarioAtencion(IdEntidad,IdCanal,DiaISO) VALUES(42,1,2)"
            )
        conn.execute("EXEC sys.sp_set_session_context N'IdEntidad',42")
        assert (
            conn.execute("SELECT COUNT(*) FROM Canal.HorarioAtencion").fetchval() == 0
        )
        conn.execute("INSERT Canal.HorarioAtencion(IdCanal,DiaISO) VALUES(1,1)")
        assert (
            conn.execute("SELECT AbreMinuto FROM Canal.HorarioAtencion").fetchval()
            is None
        )
    finally:
        conn.execute("REVERT")
    conn.execute("EXEC sys.sp_set_session_context N'IdEntidad',99")
    with pytest.raises(pyodbc.Error, match="57982"):
        conn.execute(down)
    assert (
        conn.execute("""
        SELECT COUNT(*) FROM sys.security_predicates
        WHERE target_object_id=OBJECT_ID(N'Canal.HorarioAtencion')
    """).fetchval()
        == 2
    )
    assert conn.execute("SELECT COUNT(*) FROM Canal.Canal").fetchval() == 1
