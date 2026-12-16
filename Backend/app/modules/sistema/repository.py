"""Consultas de tareas programadas y su historial (SeguridadDB, E8-08)."""

from typing import Any

from sqlalchemy import Connection, text

_LISTAR_TAREAS = text(
    """
    SELECT Codigo, Descripcion, Modulo, Programacion, Estado, PermiteManual,
           VentanaEsperadaMin, HorarioHora, HorarioIntervaloSeg
    FROM Sistema.Tarea
    ORDER BY Modulo ASC, Codigo ASC
    """
)

_ULTIMAS_EJECUCIONES = text(
    """
    WITH ultimas AS (
        SELECT *,
               ROW_NUMBER() OVER (
                   PARTITION BY Codigo ORDER BY IdEjecucion DESC
               ) AS _rn
        FROM Sistema.TareaEjecucion
    )
    SELECT *
    FROM ultimas
    WHERE _rn = 1
    """
)

_OBTENER_TAREA = text(
    """
    SELECT Codigo, Descripcion, Modulo, Programacion, Estado, PermiteManual,
           VentanaEsperadaMin, HorarioHora, HorarioIntervaloSeg
    FROM Sistema.Tarea
    WHERE Codigo = :codigo
    """
)

_CONTAR_EJECUCIONES = text(
    """
    SELECT COUNT(*)
    FROM Sistema.TareaEjecucion
    WHERE Codigo = :codigo
    """
)

_LISTAR_EJECUCIONES = text(
    """
    SELECT *
    FROM Sistema.TareaEjecucion
    WHERE Codigo = :codigo
    ORDER BY IdEjecucion DESC
    OFFSET :offset ROWS FETCH NEXT :page_size ROWS ONLY
    """
)

_ULTIMA_EJECUCION = text(
    """
    SELECT TOP (1) *
    FROM Sistema.TareaEjecucion
    WHERE Codigo = :codigo
    ORDER BY IdEjecucion DESC
    """
)

_CAMBIAR_ESTADO = text(
    """
    UPDATE Sistema.Tarea SET Estado = :estado
    WHERE Codigo = :codigo AND Estado = :anterior
    """
)


def cambiar_estado(conn: Connection, codigo: str, anterior: str, estado: str) -> bool:
    """Solo modifica Estado; falla (False) si otro cambio ocurrió entre lectura y escritura."""
    res = conn.execute(
        _CAMBIAR_ESTADO, {"codigo": codigo, "anterior": anterior, "estado": estado}
    )
    return res.rowcount == 1


def listar_tareas(conn: Connection) -> list[dict[str, Any]]:
    return [dict(f) for f in conn.execute(_LISTAR_TAREAS).mappings().all()]


def ultimas_ejecuciones(conn: Connection) -> list[dict[str, Any]]:
    return [dict(f) for f in conn.execute(_ULTIMAS_EJECUCIONES).mappings().all()]


def obtener_tarea(conn: Connection, codigo: str) -> dict[str, Any] | None:
    fila = conn.execute(_OBTENER_TAREA, {"codigo": codigo}).mappings().first()
    return dict(fila) if fila is not None else None


def listar_ejecuciones(
    conn: Connection, codigo: str, page: int, page_size: int
) -> tuple[list[dict[str, Any]], int]:
    total = int(conn.execute(_CONTAR_EJECUCIONES, {"codigo": codigo}).scalar_one())
    filas = (
        conn.execute(
            _LISTAR_EJECUCIONES,
            {
                "codigo": codigo,
                "offset": (page - 1) * page_size,
                "page_size": page_size,
            },
        )
        .mappings()
        .all()
    )
    return [dict(f) for f in filas], total


def ultima_ejecucion(conn: Connection, codigo: str) -> dict[str, Any] | None:
    fila = conn.execute(_ULTIMA_EJECUCION, {"codigo": codigo}).mappings().first()
    return dict(fila) if fila is not None else None


def cambiar_horario(
    conn: Connection,
    codigo: str,
    hora: str | None,
    intervalo: int | None,
    programacion: str,
) -> None:
    conn.execute(
        text(
            "UPDATE Sistema.Tarea SET HorarioHora=:hora, HorarioIntervaloSeg=:intervalo,"
            " Programacion=:programacion WHERE Codigo=:codigo"
        ),
        {
            "codigo": codigo,
            "hora": hora,
            "intervalo": intervalo,
            "programacion": programacion,
        },
    )
