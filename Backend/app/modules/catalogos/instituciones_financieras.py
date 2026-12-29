"""Selección vigente de instituciones sin afectar órdenes ya registradas."""

from collections.abc import Sequence

from sqlalchemy import Connection, RowMapping, text

from app.modules.catalogos import vigencias
from app.modules.parametros.service import hoy

TABLA = "Catalogo.InstitucionFinanciera"
_LISTA = """
    SELECT IdInstitucion AS id_institucion,Codigo AS codigo,Nombre AS nombre
    FROM Catalogo.InstitucionFinanciera WHERE Activa=1
"""
_DISPONIBLE = """
    SELECT IdInstitucion FROM Catalogo.InstitucionFinanciera WITH (HOLDLOCK)
    WHERE IdInstitucion=:id AND Activa=1
"""
_VIGENTE = """
    AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
    AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)
"""


def seleccionables(conn: Connection) -> Sequence[RowMapping]:
    orden = "ORDER BY Nombre,IdInstitucion"
    if vigencias.instalada(conn, TABLA):
        return (
            conn.execute(text(_LISTA + _VIGENTE + orden), {"fecha": hoy()})
            .mappings()
            .all()
        )
    return conn.execute(text(_LISTA + orden)).mappings().all()


def disponible(conn: Connection, id_institucion: int) -> bool:
    if vigencias.instalada(conn, TABLA):
        return (
            conn.scalar(
                text(_DISPONIBLE + _VIGENTE), {"id": id_institucion, "fecha": hoy()}
            )
            is not None
        )
    return conn.scalar(text(_DISPONIBLE), {"id": id_institucion}) is not None
