"""Consulta del Clasificador Geográfico Estadístico del INEC."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy import Connection, text

from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.modules.catalogos.service import hoy

router = APIRouter()
Db = Annotated[Connection, Depends(cooperativa)]
Provincia = Annotated[str | None, Query(pattern=r"^[0-9]{2}$")]
Canton = Annotated[str, Path(pattern=r"^[0-9]{4}$")]


class Jurisdiccion(CamelModel):
    codigo: str
    nombre: str
    edicion: int
    vigencia_desde: date
    vigencia_hasta: date | None


_CANTONES = text("""
    WITH Vigentes AS (
        SELECT Codigo AS codigo, Nombre AS nombre, Edicion AS edicion,
               VigenciaDesde AS vigencia_desde, VigenciaHasta AS vigencia_hasta,
               ROW_NUMBER() OVER (PARTITION BY Codigo ORDER BY VigenciaDesde DESC) AS orden
        FROM Catalogo.Canton
        WHERE VigenciaDesde <= :fecha AND (VigenciaHasta IS NULL OR VigenciaHasta >= :fecha)
          AND (CAST(:provincia AS char(2)) IS NULL OR LEFT(Codigo, 2) = :provincia)
    )
    SELECT codigo,nombre,edicion,vigencia_desde,vigencia_hasta
    FROM Vigentes WHERE orden=1 ORDER BY codigo
""")

_PARROQUIAS = text("""
    WITH CantonVigente AS (
        SELECT TOP (1) Codigo, VigenciaDesde, Edicion
        FROM Catalogo.Canton
        WHERE Codigo=:canton AND VigenciaDesde<=:fecha
          AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)
        ORDER BY VigenciaDesde DESC
    ), Vigentes AS (
        SELECT p.Codigo AS codigo, p.Nombre AS nombre, c.Edicion AS edicion,
               p.VigenciaDesde AS vigencia_desde, p.VigenciaHasta AS vigencia_hasta,
               ROW_NUMBER() OVER (PARTITION BY p.Codigo ORDER BY p.VigenciaDesde DESC) AS orden
        FROM Catalogo.Parroquia p
        JOIN CantonVigente c ON p.CodigoCanton=c.Codigo
            AND p.VigenciaDesdeCanton=c.VigenciaDesde
        WHERE p.VigenciaDesde<=:fecha AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta>=:fecha)
    )
    SELECT codigo,nombre,edicion,vigencia_desde,vigencia_hasta
    FROM Vigentes WHERE orden=1 ORDER BY codigo
""")


@router.get("/cantones")
def listar_cantones(conn: Db, provincia: Provincia = None) -> list[Jurisdiccion]:
    filas = conn.execute(_CANTONES, {"fecha": hoy(), "provincia": provincia}).mappings()
    return [Jurisdiccion.model_validate(fila) for fila in filas]


@router.get("/cantones/{canton}/parroquias")
def listar_parroquias(canton: Canton, conn: Db) -> list[Jurisdiccion]:
    filas = conn.execute(_PARROQUIAS, {"fecha": hoy(), "canton": canton}).mappings()
    return [Jurisdiccion.model_validate(fila) for fila in filas]
