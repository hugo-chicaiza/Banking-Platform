"""Vigencia y relaciones del catálogo geográfico en SQL Server aislado."""

import os
from contextlib import closing
from datetime import date
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from sqlalchemy import create_engine

from app.modules.catalogos import geografia_ec

pytestmark = pytest.mark.skipif(
    os.getenv("PAR_I02_SQL_LOCAL") != "1",
    reason="Requiere SQL Server aislado en 127.0.0.1:11435.",
)

BACKEND = Path(__file__).resolve().parents[2]
MIGRACION = BACKEND / "migrations/cooperativa/202612281600_par_i02_geografia"


def test_vigencia_del_canton_y_parroquia_en_sql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clave = os.environ["PAR_I02_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;"
    )
    nombre = f"BankingPARGeo_{uuid4().hex}"
    up = MIGRACION.with_suffix(".up.sql").read_text(encoding="utf-8")
    down = MIGRACION.with_suffix(".down.sql").read_text(encoding="utf-8")
    with closing(
        pyodbc.connect(cadena + "DATABASE=master", timeout=8, autocommit=True)
    ) as master:
        assert master.execute(
            "SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))"
        ).fetchval() in (
            2,
            3,
            4,
            9,
        )
        master.execute(f"CREATE DATABASE [{nombre}]")
        try:
            destino = cadena + f"DATABASE={nombre}"
            with closing(pyodbc.connect(destino, timeout=8, autocommit=True)) as conn:
                assert conn.execute("SELECT DB_NAME()").fetchval() == nombre
                conn.execute(
                    "EXEC sys.sp_set_session_context N'migration_database',?", nombre
                )
                conn.execute("CREATE SCHEMA Catalogo")
                conn.execute("""
                    CREATE TABLE Catalogo.Ciudad (IdCiudad int NOT NULL PRIMARY KEY);
                    INSERT Catalogo.Ciudad VALUES (100);
                    EXEC sys.sp_addextendedproperty N'multientidad',N'Común',
                        N'SCHEMA',N'Catalogo',N'TABLE',N'Ciudad';
                """)
                conn.execute(up)
                conn.execute(down)
                conn.execute(down)
                conn.execute(up)
                conn.execute(up)
                conn.execute("""
                    INSERT Catalogo.Canton
                    VALUES ('0101',N'Cantón sintético A',2025,'20260101',NULL),
                           ('0101',N'Cantón sintético revisado',2026,'20261229',NULL),
                           ('2401',N'Cantón sintético B',2026,'20261229',NULL);
                    INSERT Catalogo.Parroquia
                    VALUES ('010150',N'Parroquia de la edición anterior','0101',
                            '20260101','20260101',NULL),
                           ('010151',N'Parroquia de la edición nueva','0101',
                            '20261229','20261229',NULL);
                """)
                with pytest.raises(pyodbc.IntegrityError, match="CK_Parroquia_Codigo"):
                    conn.execute("""
                        INSERT Catalogo.Parroquia
                        VALUES ('020150',N'Prefijo inválido','0101','20260101','20260101',NULL);
                    """)
                with pytest.raises(pyodbc.IntegrityError, match="FK_Parroquia_Canton"):
                    conn.execute("""
                        INSERT Catalogo.Parroquia
                        VALUES ('010150',N'Edición sin cantón','0101','20190101','20190101',NULL);
                    """)
                with pytest.raises(pyodbc.Error, match="57962"):
                    conn.execute(down)
                assert (
                    conn.execute(
                        "SELECT COUNT(*) FROM Catalogo.Ciudad WHERE IdCiudad=100"
                    ).fetchval()
                    == 1
                )

            engine = create_engine(
                "mssql+pyodbc://", creator=lambda: pyodbc.connect(destino, timeout=8)
            )
            try:
                with engine.connect() as consulta:
                    monkeypatch.setattr(geografia_ec, "hoy", lambda: date(2026, 12, 28))
                    activos = geografia_ec.listar_cantones(consulta)
                    assert [(f.codigo, f.edicion) for f in activos] == [("0101", 2025)]
                    assert geografia_ec.listar_cantones(consulta, "24") == []
                    assert [
                        f.codigo
                        for f in geografia_ec.listar_parroquias("0101", consulta)
                    ] == ["010150"]

                    monkeypatch.setattr(geografia_ec, "hoy", lambda: date(2026, 12, 29))
                    assert [
                        (f.codigo, f.edicion)
                        for f in geografia_ec.listar_cantones(consulta)
                    ] == [
                        ("0101", 2026),
                        ("2401", 2026),
                    ]
                    assert [
                        f.codigo
                        for f in geografia_ec.listar_parroquias("0101", consulta)
                    ] == ["010151"]
            finally:
                engine.dispose()
        finally:
            assert (
                nombre.startswith("BankingPARGeo_")
                and len(nombre) == len("BankingPARGeo_") + 32
            )
            master.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{nombre}]")
