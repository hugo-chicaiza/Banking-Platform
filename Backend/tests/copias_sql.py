"""Copias desechables de bases de laboratorio en el SQL Server local.

Solo para pruebas: se niega a operar contra Azure SQL (EngineEdition 5 u 8) y borra la
copia y su respaldo al terminar.
"""

from collections.abc import Iterator
from contextlib import closing
from uuid import uuid4

import pyodbc
from sqlalchemy import Engine, create_engine
from sqlalchemy.pool import NullPool

ODBC = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
)


def ejecutar_lote(conn: pyodbc.Connection, sql: str) -> None:
    cursor = conn.execute(sql)
    while cursor.nextset():
        pass


def copia_desechable(origen: str, prefijo: str) -> Iterator[str]:
    base = f"{prefijo}_{uuid4().hex[:10]}"
    with closing(pyodbc.connect(ODBC + "DATABASE=master", autocommit=True)) as admin:
        assert admin.execute(
            "SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))"
        ).fetchval() not in (5, 8), "Solo SQL Server local"
        ruta = admin.execute(
            "SELECT CONVERT(nvarchar(4000),SERVERPROPERTY('InstanceDefaultBackupPath'))"
        ).fetchval()
        datos = admin.execute(
            "SELECT CONVERT(nvarchar(4000),SERVERPROPERTY('InstanceDefaultDataPath'))"
        ).fetchval()
        respaldo = f"{ruta.rstrip(chr(92))}\\{base}.bak"
        ejecutar_lote(
            admin,
            f"BACKUP DATABASE [{origen}] TO DISK=N'{respaldo}' WITH COPY_ONLY, INIT",
        )
        archivos = admin.execute(
            f"RESTORE FILELISTONLY FROM DISK=N'{respaldo}'"
        ).fetchall()
        mover = ", ".join(
            f"MOVE N'{f.LogicalName}' TO N'{datos.rstrip(chr(92))}\\{base}_{n}"
            f"{'.ldf' if f.Type == 'L' else '.mdf'}'"
            for n, f in enumerate(archivos)
        )
        ejecutar_lote(
            admin, f"RESTORE DATABASE [{base}] FROM DISK=N'{respaldo}' WITH {mover}"
        )
        try:
            yield base
        finally:
            admin.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{base}]")
            admin.execute("EXEC master.dbo.xp_delete_file 0, ?", respaldo)


def motor(base: str) -> Engine:
    return create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(ODBC + f"DATABASE={base}", timeout=5),
        poolclass=NullPool,
    )


def conexion_migracion(base: str) -> pyodbc.Connection:
    """Conexion autocommit con la base destino confirmada para scripts de migracion."""
    conn = pyodbc.connect(ODBC + f"DATABASE={base}", autocommit=True)
    conn.execute("EXEC sys.sp_set_session_context N'migration_database', ?", base)
    return conn
