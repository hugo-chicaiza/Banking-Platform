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
_CLASES_ACTIVAS = text("""
    SELECT c.Codigo AS codigo, c.Nombre AS nombre, c.ObligatorioNatural AS obligatorioNatural,
           c.ObligatorioJuridico AS obligatorioJuridico
    FROM Catalogo.ClaseDocumentoCliente AS c WHERE c.Estado='A'
    ORDER BY c.Nombre
""")
_CLASES_VIGENTES = text("""
    SELECT c.Codigo AS codigo, c.Nombre AS nombre, c.ObligatorioNatural AS obligatorioNatural,
           c.ObligatorioJuridico AS obligatorioJuridico
    FROM Catalogo.ClaseDocumentoCliente AS c WHERE c.Estado='A'
      AND (c.VigenciaDesde IS NULL OR c.VigenciaDesde<=:fecha_clase)
      AND (c.VigenciaHasta IS NULL OR c.VigenciaHasta>=:fecha_clase)
    ORDER BY c.Nombre
""")
_CLASE_ACTIVA = text("""
    SELECT c.Codigo FROM Catalogo.ClaseDocumentoCliente AS c
    WHERE c.Codigo=:clase AND c.Estado='A'
""")
_CLASE_ACTIVA_BLOQUEO = text("""
    SELECT c.Codigo FROM Catalogo.ClaseDocumentoCliente AS c WITH (HOLDLOCK)
    WHERE c.Codigo=:clase AND c.Estado='A'
""")
_CLASE_VIGENTE = text("""
    SELECT c.Codigo FROM Catalogo.ClaseDocumentoCliente AS c
    WHERE c.Codigo=:clase AND c.Estado='A'
      AND (c.VigenciaDesde IS NULL OR c.VigenciaDesde<=:fecha_clase)
      AND (c.VigenciaHasta IS NULL OR c.VigenciaHasta>=:fecha_clase)
""")
_CLASE_VIGENTE_BLOQUEO = text("""
    SELECT c.Codigo FROM Catalogo.ClaseDocumentoCliente AS c WITH (HOLDLOCK)
    WHERE c.Codigo=:clase AND c.Estado='A'
      AND (c.VigenciaDesde IS NULL OR c.VigenciaDesde<=:fecha_clase)
      AND (c.VigenciaHasta IS NULL OR c.VigenciaHasta>=:fecha_clase)
""")


def parametros_vigencia(conn: Connection) -> dict[str, date]:
    return {"fecha_clase": hoy()} if vigencias.instalada(conn, TABLA) else {}


def listar(conn: Connection) -> MappingResult:
    parametros = parametros_vigencia(conn)
    consulta = _CLASES_VIGENTES if parametros else _CLASES_ACTIVAS
    return conn.execute(consulta, parametros).mappings()


def disponible(conn: Connection, codigo: str, *, bloquear: bool = False) -> str | None:
    parametros = parametros_vigencia(conn)
    if parametros:
        consulta = _CLASE_VIGENTE_BLOQUEO if bloquear else _CLASE_VIGENTE
    else:
        consulta = _CLASE_ACTIVA_BLOQUEO if bloquear else _CLASE_ACTIVA
    return conn.execute(consulta, {"clase": codigo, **parametros}).scalar_one_or_none()
