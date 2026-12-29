"""Selección vigente de instituciones sin afectar órdenes ya registradas."""

from collections.abc import Sequence

from sqlalchemy import Connection, RowMapping, text

from app.modules.catalogos import vigencias
from app.modules.parametros.service import hoy

TABLA = "Catalogo.InstitucionFinanciera"
_LISTA = text("""
    SELECT IdInstitucion AS id_institucion,Codigo AS codigo,Nombre AS nombre
    FROM Catalogo.InstitucionFinanciera WHERE Activa=1
    ORDER BY Nombre,IdInstitucion
""")
_LISTA_VIGENTE = text("""
    SELECT IdInstitucion AS id_institucion,Codigo AS codigo,Nombre AS nombre
    FROM Catalogo.InstitucionFinanciera WHERE Activa=1
      AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
      AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)
    ORDER BY Nombre,IdInstitucion
""")
_DISPONIBLE = text("""
    SELECT IdInstitucion FROM Catalogo.InstitucionFinanciera WITH (HOLDLOCK)
    WHERE IdInstitucion=:id AND Activa=1
""")
_DISPONIBLE_VIGENTE = text("""
    SELECT IdInstitucion FROM Catalogo.InstitucionFinanciera WITH (HOLDLOCK)
    WHERE IdInstitucion=:id AND Activa=1
      AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
      AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)
""")


def seleccionables(conn: Connection) -> Sequence[RowMapping]:
    if vigencias.instalada(conn, TABLA):
        return conn.execute(_LISTA_VIGENTE, {"fecha": hoy()}).mappings().all()
    return conn.execute(_LISTA).mappings().all()


def disponible(conn: Connection, id_institucion: int) -> bool:
    if vigencias.instalada(conn, TABLA):
        return (
            conn.scalar(_DISPONIBLE_VIGENTE, {"id": id_institucion, "fecha": hoy()})
            is not None
        )
    return conn.scalar(_DISPONIBLE, {"id": id_institucion}) is not None
