"""Tipos que pueden seleccionarse para una retención nueva."""

from typing import Literal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.catalogos.vigencias import instalada
from app.modules.parametros.service import hoy

Tipo = Literal["OrdenJudicial", "GarantiaCredito", "Administrativa"]
_TABLA = "Catalogo.TipoRetencion"
_VIGENTE = """
    AND (VigenciaDesde IS NULL OR VigenciaDesde <= :fecha)
    AND (VigenciaHasta IS NULL OR VigenciaHasta >= :fecha)
"""


class TipoRetencion(CamelModel):
    codigo: Tipo
    nombre: str


def listar(conn: Connection) -> list[TipoRetencion]:
    sql = """
        SELECT Codigo AS codigo, Nombre AS nombre FROM Catalogo.TipoRetencion
        WHERE Estado = 'A' AND Codigo IN ('OrdenJudicial','GarantiaCredito','Administrativa')
    """
    params = {}
    if instalada(conn, _TABLA):
        sql += _VIGENTE
        params["fecha"] = hoy()
    return [
        TipoRetencion.model_validate(fila)
        for fila in conn.execute(
            text(sql + " ORDER BY Nombre, Codigo"), params
        ).mappings()
    ]


def exigir_seleccionable(conn: Connection, codigo: Tipo) -> None:
    sql = """
        SELECT 1 FROM Catalogo.TipoRetencion WITH (HOLDLOCK)
        WHERE Codigo=:tipo AND Estado='A'
    """
    params: dict[str, object] = {"tipo": codigo}
    if instalada(conn, _TABLA):
        sql += _VIGENTE
        params["fecha"] = hoy()
    if not conn.execute(text(sql), params).scalar():
        raise problema(
            422, "TIPO_RETENCION_INACTIVO", "El tipo de retención no está vigente."
        )
