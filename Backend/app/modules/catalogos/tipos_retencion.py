"""Tipos que pueden seleccionarse para una retención nueva."""

from typing import Literal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.catalogos.vigencias import instalada
from app.modules.parametros.service import hoy

Tipo = Literal["OrdenJudicial", "GarantiaCredito", "Administrativa"]
_TABLA = "Catalogo.TipoRetencion"
_LISTAR = text("""
    SELECT Codigo AS codigo, Nombre AS nombre FROM Catalogo.TipoRetencion
    WHERE Estado = 'A' AND Codigo IN ('OrdenJudicial','GarantiaCredito','Administrativa')
    ORDER BY Nombre, Codigo
""")
_LISTAR_VIGENTES = text("""
    SELECT Codigo AS codigo, Nombre AS nombre FROM Catalogo.TipoRetencion
    WHERE Estado = 'A' AND Codigo IN ('OrdenJudicial','GarantiaCredito','Administrativa')
      AND (VigenciaDesde IS NULL OR VigenciaDesde <= :fecha)
      AND (VigenciaHasta IS NULL OR VigenciaHasta >= :fecha)
    ORDER BY Nombre, Codigo
""")
_CONSULTAR = text("""
    SELECT 1 FROM Catalogo.TipoRetencion WITH (HOLDLOCK)
    WHERE Codigo=:tipo AND Estado='A'
""")
_CONSULTAR_VIGENTE = text("""
    SELECT 1 FROM Catalogo.TipoRetencion WITH (HOLDLOCK)
    WHERE Codigo=:tipo AND Estado='A'
      AND (VigenciaDesde IS NULL OR VigenciaDesde <= :fecha)
      AND (VigenciaHasta IS NULL OR VigenciaHasta >= :fecha)
""")


class TipoRetencion(CamelModel):
    codigo: Tipo
    nombre: str


def listar(conn: Connection) -> list[TipoRetencion]:
    if instalada(conn, _TABLA):
        filas = conn.execute(_LISTAR_VIGENTES, {"fecha": hoy()})
    else:
        filas = conn.execute(_LISTAR)
    return [TipoRetencion.model_validate(fila) for fila in filas.mappings()]


def exigir_seleccionable(conn: Connection, codigo: Tipo) -> None:
    if instalada(conn, _TABLA):
        fila = conn.execute(_CONSULTAR_VIGENTE, {"tipo": codigo, "fecha": hoy()})
    else:
        fila = conn.execute(_CONSULTAR, {"tipo": codigo})
    if not fila.scalar():
        raise problema(
            422, "TIPO_RETENCION_INACTIVO", "El tipo de retención no está vigente."
        )
