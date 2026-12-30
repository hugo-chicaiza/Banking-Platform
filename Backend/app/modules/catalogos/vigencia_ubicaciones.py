"""Vigencia de países y ciudades para nuevas selecciones."""

from sqlalchemy import Connection, text

from app.modules.catalogos.vigencias import instalada
from app.modules.parametros.service import hoy


def pais_seleccionable(
    conn: Connection, codigo: str, *, bloquear: bool = False
) -> bool:
    sql = (
        "SELECT 1 FROM Catalogo.Paises WITH (HOLDLOCK) WHERE CodigoPais = :codigo"
        if bloquear
        else "SELECT 1 FROM Catalogo.Paises WHERE CodigoPais = :codigo"
    )
    params = {"codigo": codigo}
    if instalada(conn, "Catalogo.Paises"):
        sql += """ AND Estado='A'
            AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
            AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)"""
        return conn.execute(text(sql), {**params, "fecha": hoy()}).first() is not None
    if bloquear:
        sql += " AND Estado='A'"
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
