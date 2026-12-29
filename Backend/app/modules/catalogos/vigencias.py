"""Compatibilidad de catálogos durante la instalación de fechas de vigencia."""

from sqlalchemy import Connection, text

from app.core.api.errors import problema

_COLUMNAS = text("""
    SELECT COUNT(*) FROM sys.columns
    WHERE object_id=OBJECT_ID(:tabla, N'U')
      AND name IN (N'VigenciaDesde', N'VigenciaHasta')
""")


def instalada(conn: Connection, tabla: str) -> bool:
    if getattr(getattr(conn, "dialect", None), "name", None) != "mssql":
        return False
    total = conn.execute(_COLUMNAS, {"tabla": tabla}).scalar_one()
    if total == 1:
        raise problema(
            503, "CATALOGO_NO_DISPONIBLE", "Falta completar el esquema de vigencias."
        )
    return total == 2
