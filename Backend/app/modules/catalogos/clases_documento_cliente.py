"""Vigencia de las clases que se pueden elegir para una nueva carga."""

from datetime import date

from sqlalchemy import Connection, text
from sqlalchemy.engine import MappingResult

from app.modules.catalogos import vigencias
from app.modules.parametros.service import hoy

TABLA = "Catalogo.ClaseDocumentoCliente"
EVIDENCIAS_CONDICIONALES = frozenset(
    {
        "PASAPORTE_DATOS",
        "RESPALDO_TUTOR",
        "LEVANTAMIENTO_JUDICIAL",
        "ORDEN_PAGO_JUDICIAL",
    }
)
_VIGENCIA = """
    AND (c.VigenciaDesde IS NULL OR c.VigenciaDesde<=:fecha_clase)
    AND (c.VigenciaHasta IS NULL OR c.VigenciaHasta>=:fecha_clase)
"""
_CLASES_ACTIVAS = """
    SELECT c.Codigo AS codigo, c.Nombre AS nombre, c.ObligatorioNatural AS obligatorioNatural,
           c.ObligatorioJuridico AS obligatorioJuridico
    FROM Catalogo.ClaseDocumentoCliente AS c WHERE c.Estado='A'
"""
_CODIGO_CLASE = "SELECT c.Codigo FROM Catalogo.ClaseDocumentoCliente AS c"
_CLASE_ACTIVA = " WHERE c.Codigo=:clase AND c.Estado='A'"
_ORDEN = " ORDER BY c.Nombre"


def filtro_vigente(conn: Connection) -> tuple[str, dict[str, date]]:
    if vigencias.instalada(conn, TABLA):
        return _VIGENCIA, {"fecha_clase": hoy()}
    return "", {}


def listar(conn: Connection) -> MappingResult:
    filtro, parametros = filtro_vigente(conn)
    return conn.execute(text(_CLASES_ACTIVAS + filtro + _ORDEN), parametros).mappings()


def disponible(conn: Connection, codigo: str, *, bloquear: bool = False) -> str | None:
    filtro, parametros = filtro_vigente(conn)
    bloqueo = " WITH (HOLDLOCK)" if bloquear else ""
    return conn.execute(
        text(_CODIGO_CLASE + bloqueo + _CLASE_ACTIVA + filtro),
        {"clase": codigo, **parametros},
    ).scalar_one_or_none()
