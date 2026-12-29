"""Vigencia de países y ciudades para nuevas selecciones."""

from typing import Literal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.parametros.service import hoy

Ubicacion = Literal["Catalogo.Paises", "Catalogo.Ciudad"]

_TOTAL_COLUMNAS = text("""
    SELECT COUNT(*) FROM sys.columns
    WHERE object_id=OBJECT_ID(:tabla, N'U')
      AND name IN (N'VigenciaDesde', N'VigenciaHasta')
""")


def instalada(conn: Connection, tabla: Ubicacion) -> bool:
    if getattr(getattr(conn, "dialect", None), "name", None) != "mssql":
        return False
    total = conn.execute(_TOTAL_COLUMNAS, {"tabla": tabla}).scalar_one()
    if total == 1:
        raise problema(
            503, "CATALOGO_NO_DISPONIBLE", "Falta completar el esquema de vigencias."
        )
    return total == 2


def pais_seleccionable(conn: Connection, codigo: str) -> bool:
    sql = "SELECT 1 FROM Catalogo.Paises WHERE CodigoPais = :codigo"
    params = {"codigo": codigo}
    if instalada(conn, "Catalogo.Paises"):
        sql += """ AND Estado='A'
            AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
            AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)"""
        return conn.execute(text(sql), {**params, "fecha": hoy()}).first() is not None
    return conn.execute(text(sql), params).first() is not None


def ciudad_seleccionable(
    conn: Connection, id_ciudad: int, codigo_pais: str | None = None
) -> bool:
    sql = """
        SELECT c.CodigoPais FROM Catalogo.Ciudad AS c
        WHERE c.IdCiudad=:id AND (:codigo IS NULL OR c.CodigoPais=:codigo)
    """
    params = {"id": id_ciudad, "codigo": codigo_pais}
    if instalada(conn, "Catalogo.Ciudad"):
        sql += """ AND c.Estado='A'
            AND (c.VigenciaDesde IS NULL OR c.VigenciaDesde<=:fecha)
            AND (c.VigenciaHasta IS NULL OR c.VigenciaHasta>=:fecha)"""
        pais = conn.execute(text(sql), {**params, "fecha": hoy()}).scalar_one_or_none()
    else:
        pais = conn.execute(text(sql), params).scalar_one_or_none()
    return pais is not None and pais_seleccionable(conn, pais)
