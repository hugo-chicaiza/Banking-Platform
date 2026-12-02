"""E7-01: reconciliación de SecuenciaComprobante (202612031000) en bases desechables.

Cada caso crea su propia base local y la elimina al terminar; no usa el laboratorio compartido.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.modules.transacciones.numeracion import reservar_comprobante_ventanilla
from tests.integration.e201_sql_lab import batches

pytestmark = pytest.mark.skipif(
    os.getenv("E7_NUMERACION_SQL") != "1", reason="Laboratorio SQL Server local"
)

_ODBC = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
)
_MIG = Path(__file__).resolve().parents[2] / "migrations" / "cooperativa"
_ORIGINAL = _MIG / "202612011000_e7401_secuencia_comprobante.up.sql"
_UP = _MIG / "202612031000_e7401_secuencia_comprobante_varchar.up.sql"
_DOWN = _MIG / "202612031000_e7401_secuencia_comprobante_varchar.down.sql"
_AZURE = "SQL_Latin1_General_CP1_CI_AS"  # intercalación de la columna en Azure (lectura 2026-12-02)

_COLUMNA = """
    SELECT t.name, c.max_length, c.is_nullable, c.collation_name
    FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
    WHERE c.object_id = OBJECT_ID(N'Transacciones.SecuenciaComprobante') AND c.name = N'IdAgencia'
"""
_CLAVE = """
    SELECT STRING_AGG(c.name, ',') WITHIN GROUP (ORDER BY ic.key_ordinal)
    FROM sys.key_constraints k
    JOIN sys.index_columns ic ON ic.object_id = k.parent_object_id AND ic.index_id = k.unique_index_id
    JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
    WHERE k.name = 'PK_SecuenciaComprobante' AND k.type = 'PK'
"""
_FILAS = "SELECT IdAgencia, IdCanal, UltimoNumero FROM Transacciones.SecuenciaComprobante ORDER BY 1, 2"


@contextmanager
def base(intercalacion: str = _AZURE) -> Iterator[pyodbc.Connection]:
    """Base desechable con Organizacion.Agencia como en Azure; se elimina al salir."""
    nombre = f"CooperativaDB_E7Secuencia_Lab_{uuid4().hex[:8]}"
    with pyodbc.connect(_ODBC + "DATABASE=master;", autocommit=True) as master:
        master.execute(f"CREATE DATABASE [{nombre}] COLLATE {intercalacion}")
    try:
        with pyodbc.connect(_ODBC + f"DATABASE={nombre};", autocommit=True) as conn:
            for sql in (
                "CREATE SCHEMA Transacciones",
                "CREATE SCHEMA Organizacion",
                f"CREATE TABLE Organizacion.Agencia (IdAgencia char(3) COLLATE {_AZURE} PRIMARY KEY)",
                "INSERT Organizacion.Agencia VALUES ('001'), ('002')",
                "CREATE TABLE Transacciones.Transaccion (NumeroComprobante varchar(30))",
                "EXEC sys.sp_set_session_context N'migration_database', ?",
            ):
                conn.execute(sql, nombre) if "?" in sql else conn.execute(sql)
            yield conn
    finally:
        with pyodbc.connect(_ODBC + "DATABASE=master;", autocommit=True) as master:
            master.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{nombre}]"
            )


def _crear_esquema_historico(conn: pyodbc.Connection) -> None:
    # Reproduce la declaración original de dd7499ef, conservando el resto del DDL.
    sql = _ORIGINAL.read_text(encoding="utf-8")
    conn.execute(sql.replace("IdAgencia varchar(3)", "IdAgencia char(3)", 1))


def _rechazo(conn: pyodbc.Connection, ruta: Path) -> str:
    with pytest.raises(pyodbc.Error) as error:
        batches(conn, ruta)
    return str(error.value)


def _columna(conn: pyodbc.Connection) -> tuple:
    fila = conn.execute(_COLUMNA).fetchone()
    assert fila is not None, "Falta Transacciones.SecuenciaComprobante.IdAgencia"
    return tuple(fila)


def _esquema(conn: pyodbc.Connection) -> tuple:
    return (
        _columna(conn),
        conn.execute(_CLAVE).fetchval(),
        conn.execute(
            "SELECT COUNT(*) FROM sys.check_constraints WHERE name = 'CK_SecuenciaComprobante_Agencia'"
        ).fetchval(),
    )


def test_convierte_la_tabla_aplicada_en_azure_sin_perder_datos() -> None:
    with base() as conn:
        _crear_esquema_historico(conn)
        assert _columna(conn)[0] == "char"
        conn.execute(
            "INSERT Transacciones.SecuenciaComprobante VALUES ('001', 1, 5), ('002', 1, 9), ('001', 4, 2)"
        )
        antes = [tuple(f) for f in conn.execute(_FILAS).fetchall()]

        batches(conn, _UP)
        despues = _esquema(conn)
        batches(conn, _UP)  # idempotente
        assert _esquema(conn) == despues
        assert despues == (("varchar", 3, False, _AZURE), "IdAgencia,IdCanal", 1)
        assert [tuple(f) for f in conn.execute(_FILAS).fetchall()] == antes

        # Compatible con Organizacion.Agencia (char(3)): misma intercalación y mismo valor.
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM Transacciones.SecuenciaComprobante s "
                "JOIN Organizacion.Agencia a ON a.IdAgencia = s.IdAgencia"
            ).fetchval()
            == 3
        )
        # Clave primaria y longitud: duplicado, dos o cuatro caracteres y nulo se rechazan.
        for valores in (("001", 1), ("01", 2), ("0011", 2), (None, 2)):
            with pytest.raises(pyodbc.Error):
                conn.execute(
                    "INSERT Transacciones.SecuenciaComprobante VALUES (?, ?, 0)",
                    *valores,
                )
        assert [tuple(f) for f in conn.execute(_FILAS).fetchall()] == antes

        # La numeración sigue funcionando sobre el esquema nuevo.
        motor = create_engine(
            "mssql+pyodbc://",
            creator=lambda: pyodbc.connect(
                _ODBC + f"DATABASE={conn.getinfo(pyodbc.SQL_DATABASE_NAME)};"
            ),
            poolclass=NullPool,
        )
        with motor.begin() as sa:
            assert reservar_comprobante_ventanilla(sa, "001", 1) == "VEN-001-0000006"
        motor.dispose()


def test_conserva_la_intercalacion_de_la_columna_y_no_la_de_la_base() -> None:
    with base("Modern_Spanish_CI_AS") as conn:
        conn.execute(
            f"""CREATE TABLE Transacciones.SecuenciaComprobante (
                IdAgencia char(3) COLLATE {_AZURE} NOT NULL, IdCanal int NOT NULL,
                UltimoNumero bigint NOT NULL,
                CONSTRAINT PK_SecuenciaComprobante PRIMARY KEY (IdAgencia, IdCanal))"""
        )
        batches(conn, _UP)
        assert _esquema(conn)[0] == ("varchar", 3, False, _AZURE)


def test_base_nueva_con_varchar_solo_agrega_la_restriccion() -> None:
    with base() as conn:
        batches(conn, _ORIGINAL)
        assert _columna(conn)[0] == "varchar"
        id_indice = conn.execute(
            "SELECT index_id FROM sys.indexes WHERE name = 'PK_SecuenciaComprobante'"
        ).fetchval()
        batches(conn, _UP)
        assert _esquema(conn) == (("varchar", 3, False, _AZURE), "IdAgencia,IdCanal", 1)
        # La clave primaria no se recreó.
        assert (
            conn.execute(
                "SELECT index_id FROM sys.indexes WHERE name = 'PK_SecuenciaComprobante'"
            ).fetchval()
            == id_indice
        )


def test_datos_invalidos_o_destino_sin_confirmar_no_cambian_nada() -> None:
    with base() as conn:
        _crear_esquema_historico(conn)
        conn.execute(
            "INSERT Transacciones.SecuenciaComprobante VALUES ('AB', 1, 1)"
        )  # 'AB '
        assert "57451" in _rechazo(conn, _UP)
        assert conn.execute("SELECT @@TRANCOUNT").fetchval() == 0
        assert _esquema(conn) == (("char", 3, False, _AZURE), "IdAgencia,IdCanal", 0)

        conn.execute("DELETE Transacciones.SecuenciaComprobante")
        conn.execute("EXEC sys.sp_set_session_context N'migration_database', N'otra'")
        assert "57451" in _rechazo(conn, _UP)
        assert "57451" in _rechazo(conn, _DOWN)
        assert _esquema(conn)[0][0] == "char"


def test_la_reversion_no_altera_el_esquema() -> None:
    with base() as conn:
        batches(conn, _ORIGINAL)
        batches(conn, _UP)
        antes = _esquema(conn)
        batches(conn, _DOWN)
        assert _esquema(conn) == antes
