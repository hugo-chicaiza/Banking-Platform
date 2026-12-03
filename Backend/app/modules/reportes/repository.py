"""Consultas y registro de ejecuciones del motor de reportes (E8-03)."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, bindparam, text

from app.core.database.db import DbName, get_engine
from app.core.database.session_scope import ERRORES_SQL, sesion_sql_acotada
from app.core.security.auth import Usuario
from app.modules.reportes.definicion import Definicion

_LISTAR_DEFINICIONES = text(
    """
    SELECT Codigo, Nombre, Modulo, Roles, RangoMaximoDias,
           FilasMaximas, Formatos, Estado
    FROM Reportes.Definicion
    WHERE Estado = 'A'
    ORDER BY Modulo, Codigo
    """
)

_OBTENER_DEFINICION = text(
    """
    SELECT Codigo, Nombre, Modulo, Roles, RangoMaximoDias,
           FilasMaximas, Formatos, Estado
    FROM Reportes.Definicion
    WHERE Codigo = :codigo
    """
)

_INSERTAR_EJECUCION = text(
    """
    INSERT INTO Reportes.Ejecucion (
        Codigo, UsuarioID, IdAgencia, Filtros, Filas,
        Formato, DuracionMs, Resultado, IdCorrelacion
    ) VALUES (
        :codigo, :usuario_id, :id_agencia, :filtros, :filas,
        :formato, :duracion_ms, :resultado, :id_correlacion
    )
    """
)

_FILTRO_EJECUCIONES = """
    FROM Reportes.Ejecucion
    WHERE (:usuario_id IS NULL OR UsuarioID = :usuario_id)
      AND (:codigo IS NULL OR Codigo = :codigo)
      AND (:fecha_desde IS NULL OR FechaUTC >= :fecha_desde)
      AND (:fecha_hasta IS NULL OR FechaUTC < :fecha_hasta)
"""

_CONTAR_EJECUCIONES = text("SELECT COUNT(*) " + _FILTRO_EJECUCIONES)

_PAGINA_EJECUCIONES = text(
    """
    SELECT IdEjecucion, Codigo, UsuarioID, IdAgencia, FechaUTC,
           Filtros, Filas, Formato, DuracionMs, Resultado, IdCorrelacion
    """
    + _FILTRO_EJECUCIONES
    + """
    ORDER BY FechaUTC DESC, IdEjecucion DESC
    OFFSET :offset ROWS FETCH NEXT :page_size ROWS ONLY
    """
)


@contextmanager
def conexion_reportes(base: DbName) -> Iterator[Connection]:
    """Único punto que abre conexiones para ejecutar reportes; siempre revierte."""
    with get_engine(base).connect() as conn:
        try:
            with sesion_sql_acotada(conn):
                yield conn
        finally:
            try:
                conn.rollback()
            except ERRORES_SQL:
                pass


def listar_definiciones_activas(conn: Connection) -> list[dict[str, Any]]:
    return [dict(f) for f in conn.execute(_LISTAR_DEFINICIONES).mappings().all()]


def obtener_definicion(conn: Connection, codigo: str) -> dict[str, Any] | None:
    fila = conn.execute(_OBTENER_DEFINICION, {"codigo": codigo}).mappings().first()
    return dict(fila) if fila is not None else None


def registrar_ejecucion(
    *,
    codigo: str,
    usuario_id: int,
    id_agencia: str | None,
    filtros_json: str,
    filas: int,
    formato: str,
    duracion_ms: int,
    resultado: str,
    id_correlacion: str | None,
) -> None:
    """Inserta en Reportes.Ejecucion en su propia transacción confirmada."""
    with get_engine("cooperativa").begin() as conn:
        conn.execute(
            _INSERTAR_EJECUCION,
            {
                "codigo": codigo,
                "usuario_id": usuario_id,
                "id_agencia": id_agencia,
                "filtros": filtros_json[:1000],
                "filas": filas,
                "formato": formato,
                "duracion_ms": max(duracion_ms, 0),
                "resultado": resultado,
                "id_correlacion": id_correlacion[:64] if id_correlacion else None,
            },
        )


def _a_decimal(valor: Any) -> Decimal:
    if isinstance(valor, Decimal):
        return valor
    if valor is None:
        return Decimal(0)
    return Decimal(str(valor))


def _preparar_consulta(
    sql_texto: str, agencias: tuple[str, ...] | None, params: dict[str, Any]
):
    # Toda consulta e identificador proviene del registro validado en definicion.py.
    stmt = text(sql_texto)  # nosec B608
    if agencias is not None:
        stmt = stmt.bindparams(bindparam("_agencias_permitidas", expanding=True))
        params = {**params, "_agencias_permitidas": list(agencias)}
    return stmt, params


def _clausula_agencia(defn: Definicion, agencias: tuple[str, ...] | None) -> str:
    if defn.columna_agencia is not None and agencias is not None:
        return " WHERE _rep." + defn.columna_agencia + " IN :_agencias_permitidas"
    return ""


def _filtrar_fuente(
    conn: Connection,
    defn: Definicion,
    filtros: dict[str, Any],
    agencias: tuple[str, ...] | None,
    usuario: Usuario | None,
) -> list[dict[str, Any]]:
    if defn.fuente is None or usuario is None:
        raise ValueError("El reporte requiere fuente y usuario.")
    filas = defn.fuente(conn, filtros, usuario)
    if defn.columna_agencia is not None and agencias is not None:
        return [f for f in filas if f.get(defn.columna_agencia) in agencias]
    return filas


def ejecutar_vista(
    conn: Connection,
    defn: Definicion,
    filtros: dict[str, Any],
    agencias: tuple[str, ...] | None,
    page: int,
    page_size: int,
    usuario: Usuario | None = None,
) -> tuple[list[dict[str, Any]], int, dict[str, Decimal]]:
    if defn.fuente is not None:
        todas = _filtrar_fuente(conn, defn, filtros, agencias, usuario)
        totales = {
            c.clave: sum(
                (_a_decimal(f[c.clave]) for f in todas if f.get(c.clave) is not None),
                Decimal(0),
            )
            for c in defn.columnas
            if c.total
        }
        offset = (page - 1) * page_size
        return todas[offset : offset + page_size], len(todas), totales

    where_agencia = _clausula_agencia(defn, agencias)
    orden_sql = ", ".join("_rep." + c for c in defn.orden)
    cols_sql = ", ".join("_rep." + c.clave for c in defn.columnas)
    cols_total = [c for c in defn.columnas if c.total]
    sum_exprs = ", ".join(
        "COALESCE(SUM(_rep." + c.clave + "), 0) AS _tot_" + c.clave for c in cols_total
    )

    sql_totales = (
        "SELECT COUNT(*) AS total_filas"  # nosec B608
        + (", " + sum_exprs if sum_exprs else "")
        + " FROM ("
        + defn.sql
        + ") AS _rep"
        + where_agencia
    )
    stmt_totales, params_totales = _preparar_consulta(sql_totales, agencias, filtros)
    res_totales = conn.execute(stmt_totales, params_totales).mappings().one()
    total = int(res_totales["total_filas"])
    totales = {c.clave: _a_decimal(res_totales["_tot_" + c.clave]) for c in cols_total}

    sql_pagina = (
        "SELECT "  # nosec B608
        + cols_sql
        + " FROM ("
        + defn.sql
        + ") AS _rep"
        + where_agencia
        + " ORDER BY "
        + orden_sql
        + " OFFSET :_offset ROWS FETCH NEXT :_limit ROWS ONLY"
    )
    params_pagina = {
        **filtros,
        "_offset": (page - 1) * page_size,
        "_limit": page_size,
    }
    stmt_pagina, params_pagina = _preparar_consulta(sql_pagina, agencias, params_pagina)
    filas = [dict(f) for f in conn.execute(stmt_pagina, params_pagina).mappings().all()]
    return filas, total, totales


def ejecutar_exportacion(
    conn: Connection,
    defn: Definicion,
    filtros: dict[str, Any],
    agencias: tuple[str, ...] | None,
    max_filas: int,
    usuario: Usuario | None = None,
) -> list[dict[str, Any]]:
    if defn.fuente is not None:
        todas = _filtrar_fuente(conn, defn, filtros, agencias, usuario)
        return todas[: max_filas + 1]

    where_agencia = _clausula_agencia(defn, agencias)
    orden_sql = ", ".join("_rep." + c for c in defn.orden)
    cols_sql = ", ".join("_rep." + c.clave for c in defn.columnas)

    sql_export = (
        "SELECT TOP (:_top_limite) "  # nosec B608
        + cols_sql
        + " FROM ("
        + defn.sql
        + ") AS _rep"
        + where_agencia
        + " ORDER BY "
        + orden_sql
    )
    params_export = {**filtros, "_top_limite": max_filas + 1}
    stmt_export, params_export = _preparar_consulta(sql_export, agencias, params_export)
    return [dict(f) for f in conn.execute(stmt_export, params_export).mappings().all()]


def listar_ejecuciones(
    conn: Connection,
    *,
    usuario_id: int | None,
    desde: date | None,
    hasta: date | None,
    codigo: str | None,
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    params = {
        "usuario_id": usuario_id,
        "codigo": codigo,
        "fecha_desde": datetime.combine(desde, time.min) if desde else None,
        "fecha_hasta": (
            datetime.combine(hasta + timedelta(days=1), time.min) if hasta else None
        ),
    }
    total = int(conn.execute(_CONTAR_EJECUCIONES, params).scalar_one())
    filas = (
        conn.execute(
            _PAGINA_EJECUCIONES,
            {
                **params,
                "offset": (page - 1) * page_size,
                "page_size": page_size,
            },
        )
        .mappings()
        .all()
    )
    return [dict(f) for f in filas], total
