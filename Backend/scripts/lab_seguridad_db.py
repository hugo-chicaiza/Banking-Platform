"""Conexi?n y bases sint?ticas para las pruebas de Seguridad en LocalDB."""

from uuid import uuid4

import pyodbc
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

INSTANCIA = r"(localdb)\BankSegQa"


def conectar(base, *, autocommit=False):
    return pyodbc.connect(
        f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER={INSTANCIA};DATABASE={base};"
        "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;",
        timeout=5,
        autocommit=autocommit,
    )


def motor(base):
    return create_engine(
        "mssql+pyodbc://", creator=lambda: conectar(base), poolclass=NullPool
    )


def crear_base(prefijo):
    if prefijo not in {"BankSegQaCoop", "BankSegQaAudit"}:
        raise ValueError("Prefijo de base de QA inv?lido.")
    nombre = f"{prefijo}_{uuid4().hex[:10]}"
    conn = conectar("master", autocommit=True)
    try:
        # El nombre no procede del usuario y solo contiene letras, números y guiones bajos.
        conn.execute(
            "DECLARE @nombre sysname = ?; "
            "DECLARE @ddl nvarchar(300) = N'CREATE DATABASE ' + QUOTENAME(@nombre); "
            "EXEC sys.sp_executesql @ddl;",
            nombre,
        )
    finally:
        conn.close()
    return nombre


def migrar(conn, nombre, ruta):
    conn.exec_driver_sql(
        "EXEC sys.sp_set_session_context N'migration_database', ?", (nombre,)
    )
    conn.exec_driver_sql(ruta.read_text(encoding="utf-8"))


def entidad(conn, numero):
    conn.exec_driver_sql("EXEC sys.sp_set_session_context N'IdEntidad', ?", (numero,))
