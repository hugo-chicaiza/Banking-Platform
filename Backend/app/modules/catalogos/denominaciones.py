"""Disponibilidad del efectivo para selecciones nuevas y consultas históricas."""

from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, bindparam, text

from app.modules.catalogos.vigencias import instalada
from app.modules.parametros.service import hoy

_TABLA = "Catalogo.Denominacion"
_LISTAR = text("""
    SELECT IdDenominacion AS id_denominacion, TipoPieza AS tipo_pieza,
           Valor AS valor, Descripcion AS descripcion
    FROM Catalogo.Denominacion WHERE Estado = 'A'
    ORDER BY CASE TipoPieza WHEN 'Billete' THEN 0 ELSE 1 END, Valor DESC
""")
_LISTAR_VIGENTES = text("""
    SELECT IdDenominacion AS id_denominacion, TipoPieza AS tipo_pieza,
           Valor AS valor, Descripcion AS descripcion
    FROM Catalogo.Denominacion WHERE Estado = 'A'
      AND (VigenciaDesde IS NULL OR VigenciaDesde <= :fecha)
      AND (VigenciaHasta IS NULL OR VigenciaHasta >= :fecha)
    ORDER BY CASE TipoPieza WHEN 'Billete' THEN 0 ELSE 1 END, Valor DESC
""")
_PIEZAS = text("""
    SELECT IdDenominacion AS id_denominacion, Valor AS valor, Estado AS estado,
           TipoPieza AS tipo_pieza
    FROM Catalogo.Denominacion WITH (HOLDLOCK) WHERE IdDenominacion IN :ids
""").bindparams(bindparam("ids", expanding=True))
_PIEZAS_VIGENTES = text("""
    SELECT IdDenominacion AS id_denominacion, Valor AS valor, TipoPieza AS tipo_pieza,
           CASE WHEN (VigenciaDesde IS NULL OR VigenciaDesde <= :fecha)
                     AND (VigenciaHasta IS NULL OR VigenciaHasta >= :fecha)
                THEN Estado ELSE 'I' END AS estado
    FROM Catalogo.Denominacion WITH (HOLDLOCK) WHERE IdDenominacion IN :ids
""").bindparams(bindparam("ids", expanding=True))
_VALORES_HISTORICOS = text("""
    SELECT IdDenominacion, Valor FROM Catalogo.Denominacion WHERE IdDenominacion IN :ids
""").bindparams(bindparam("ids", expanding=True))
_BILLETES = text("""
    SELECT IdDenominacion, Valor FROM Catalogo.Denominacion
    WHERE TipoPieza = 'Billete' AND Estado = 'A' AND Valor IN :valores
""").bindparams(bindparam("valores", expanding=True))
_BILLETES_VIGENTES = text("""
    SELECT IdDenominacion, Valor FROM Catalogo.Denominacion
    WHERE TipoPieza = 'Billete' AND Estado = 'A' AND Valor IN :valores
      AND (VigenciaDesde IS NULL OR VigenciaDesde <= :fecha)
      AND (VigenciaHasta IS NULL OR VigenciaHasta >= :fecha)
""").bindparams(bindparam("valores", expanding=True))


def listar(conn: Connection) -> list[dict[str, Any]]:
    if instalada(conn, _TABLA):
        filas = conn.execute(_LISTAR_VIGENTES, {"fecha": hoy()})
    else:
        filas = conn.execute(_LISTAR)
    return [dict(fila) for fila in filas.mappings()]


def piezas(
    conn: Connection, ids: list[int], *, validar_vigencia: bool = True
) -> dict[int, dict[str, Any]]:
    if validar_vigencia and instalada(conn, _TABLA):
        filas = conn.execute(_PIEZAS_VIGENTES, {"ids": ids, "fecha": hoy()})
    else:
        filas = conn.execute(_PIEZAS, {"ids": ids})
    return {fila["id_denominacion"]: dict(fila) for fila in filas.mappings()}


def valores(conn: Connection, ids: list[int], solo_activas: bool) -> dict[int, Decimal]:
    if not ids:
        return {}
    if solo_activas:
        return {
            id_denominacion: fila["valor"]
            for id_denominacion, fila in piezas(conn, ids).items()
            if fila["estado"] == "A"
        }
    return dict(conn.execute(_VALORES_HISTORICOS, {"ids": ids}).tuples().all())


def billetes(conn: Connection, faciales: frozenset[Decimal]) -> dict[int, Decimal]:
    if not faciales:
        return {}
    params: dict[str, object] = {"valores": sorted(faciales)}
    if instalada(conn, _TABLA):
        filas = conn.execute(_BILLETES_VIGENTES, {**params, "fecha": hoy()})
    else:
        filas = conn.execute(_BILLETES, params)
    return {
        int(f["IdDenominacion"]): Decimal(str(f["Valor"])) for f in filas.mappings()
    }
