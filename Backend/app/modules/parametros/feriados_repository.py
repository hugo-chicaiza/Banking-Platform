"""E1-11 (#368) · SQL de feriados (CooperativaDB). Consultas parametrizadas.

Tabla real de dev, `Contabilidad.Feriado`: IdFeriado (PK), Nombre varchar(150),
FechaDesde, FechaHasta, FechaOriginal, EsTrasladado, MotivoTraslado varchar(200),
FestivaNacional, FestivaLocal, IdCiudad, FechaRegistro (default, hora de Ecuador) y
RegistradoPor. Sin columna de estado: la baja es física. FechaContable.IdFeriado
tiene FK a la tabla (FK_FechaContable_Feriado): se limpia antes de borrar.
"""

from datetime import date
from typing import Any

from sqlalchemy import Connection, text


def listar(conn: Connection, inicio: date, fin: date) -> list[dict[str, Any]]:
    """Feriados (nacionales y locales) cuyo rango toca el intervalo."""
    filas = conn.execute(
        text(
            """
            SELECT IdFeriado AS id_feriado, Nombre AS nombre,
                   FechaDesde AS fecha_desde, FechaHasta AS fecha_hasta,
                   FechaOriginal AS fecha_original, EsTrasladado AS es_trasladado,
                   MotivoTraslado AS motivo_traslado,
                   FestivaNacional AS festiva_nacional, IdCiudad AS id_ciudad
            FROM Contabilidad.Feriado
            WHERE FechaDesde <= :fin AND FechaHasta >= :inicio
            ORDER BY FechaDesde, IdFeriado
            """
        ),
        {"inicio": inicio, "fin": fin},
    ).mappings()
    return [dict(f) for f in filas]


def es_feriado_local(conn: Connection, fecha: date, id_agencia: str) -> bool:
    """Si la fecha es feriado en la ciudad de la agencia. Los feriados locales no
    cambian el calendario contable (E1-11), pero sí la atención al público."""
    return (
        conn.execute(
            text(
                """
                SELECT TOP (1) 1
                FROM Contabilidad.Feriado f
                JOIN Organizacion.Agencia a ON a.IdCiudad = f.IdCiudad
                WHERE a.IdAgencia = :agencia AND f.FestivaLocal = 1
                  AND f.FechaDesde <= :fecha AND f.FechaHasta >= :fecha
                """
            ),
            {"agencia": id_agencia, "fecha": fecha},
        ).first()
        is not None
    )


def bloquear(conn: Connection, id_feriado: int) -> dict[str, Any] | None:
    """El feriado, bloqueado hasta el fin de la transacción; None si no existe."""
    fila = (
        conn.execute(
            text(
                """
                SELECT IdFeriado AS id_feriado, Nombre AS nombre,
                       FechaDesde AS fecha_desde, FechaHasta AS fecha_hasta,
                       FechaOriginal AS fecha_original, EsTrasladado AS es_trasladado,
                       MotivoTraslado AS motivo_traslado,
                       FestivaNacional AS festiva_nacional, IdCiudad AS id_ciudad
                FROM Contabilidad.Feriado WITH (UPDLOCK, HOLDLOCK)
                WHERE IdFeriado = :id
                """
            ),
            {"id": id_feriado},
        )
        .mappings()
        .first()
    )
    return dict(fila) if fila else None


def hay_solape_nacional(
    conn: Connection, desde: date, hasta: date, excepto: int | None
) -> bool:
    """FERIADO_DUPLICADO: otro feriado nacional cuyo rango se solapa. No hay índice
    único por fecha: UPDLOCK, HOLDLOCK bloquea el rango leído hasta el commit, así
    otra transacción no inserta un solape entre esta lectura y la escritura."""
    valor = conn.execute(
        text(
            """
            SELECT TOP (1) 1
            FROM Contabilidad.Feriado WITH (UPDLOCK, HOLDLOCK)
            WHERE FestivaNacional = 1
              AND FechaDesde <= :hasta AND FechaHasta >= :desde
              AND (:excepto IS NULL OR IdFeriado <> :excepto)
            """
        ),
        {"desde": desde, "hasta": hasta, "excepto": excepto},
    ).scalar()
    return valor is not None


def insertar(conn: Connection, datos: dict[str, Any]) -> int:
    """Inserta un feriado nacional; devuelve su IdFeriado.

    `datos`: nombre, fecha_desde, fecha_hasta, fecha_original, motivo_traslado,
    actor. EsTrasladado sale de fecha_original. FechaRegistro usa su default (hora de
    Ecuador). OUTPUT pasa por una variable de tabla por si la tabla tiene triggers.
    """
    return int(
        conn.execute(
            text(
                """
                SET NOCOUNT ON;
                DECLARE @ids TABLE (IdFeriado int);
                INSERT INTO Contabilidad.Feriado
                    (Nombre, FechaDesde, FechaHasta, FechaOriginal, EsTrasladado,
                     MotivoTraslado, FestivaNacional, FestivaLocal, IdCiudad,
                     RegistradoPor)
                OUTPUT INSERTED.IdFeriado INTO @ids
                VALUES (:nombre, :fecha_desde, :fecha_hasta, :fecha_original,
                        CASE WHEN :fecha_original IS NULL THEN 0 ELSE 1 END,
                        :motivo_traslado, 1, 0, NULL, :actor);
                SELECT IdFeriado FROM @ids;
                """
            ),
            datos,
        ).scalar_one()
    )


def actualizar(conn: Connection, id_feriado: int, datos: dict[str, Any]) -> int:
    """Reescribe un feriado nacional; filas afectadas."""
    return conn.execute(
        text(
            """
            UPDATE Contabilidad.Feriado
            SET Nombre = :nombre,
                FechaDesde = :fecha_desde,
                FechaHasta = :fecha_hasta,
                FechaOriginal = :fecha_original,
                EsTrasladado = CASE WHEN :fecha_original IS NULL THEN 0 ELSE 1 END,
                MotivoTraslado = :motivo_traslado
            WHERE IdFeriado = :id AND FestivaNacional = 1
            """
        ),
        {**datos, "id": id_feriado},
    ).rowcount


def eliminar(conn: Connection, id_feriado: int) -> int:
    """Borrado físico; filas afectadas. Antes hay que limpiar FechaContable."""
    return conn.execute(
        text("DELETE FROM Contabilidad.Feriado WHERE IdFeriado = :id"),
        {"id": id_feriado},
    ).rowcount


# ---------------------------------------------------------------------------
# Calendario contable
# ---------------------------------------------------------------------------


def dias_del_calendario(
    conn: Connection, desde: date, hasta: date
) -> dict[date, dict[str, Any]]:
    """Las filas de FechaContable del rango (las que existan), bloqueadas: fecha ->
    {es_feriado, id_feriado}."""
    filas = conn.execute(
        text(
            """
            SELECT Fecha AS fecha, EsFeriado AS es_feriado, IdFeriado AS id_feriado
            FROM Contabilidad.FechaContable WITH (UPDLOCK, HOLDLOCK)
            WHERE Fecha BETWEEN :desde AND :hasta
            """
        ),
        {"desde": desde, "hasta": hasta},
    ).mappings()
    return {
        f["fecha"]: {"es_feriado": bool(f["es_feriado"]), "id_feriado": f["id_feriado"]}
        for f in filas
    }


def dias_marcados_por(
    conn: Connection, id_feriado: int, desde: date, hasta: date
) -> set[date]:
    """Días que hoy marca el feriado: los que apuntan a él (IdFeriado) y, en su rango,
    los marcados como feriado sin IdFeriado (calendario sembrado sin el vínculo)."""
    filas = conn.execute(
        text(
            """
            SELECT Fecha
            FROM Contabilidad.FechaContable WITH (UPDLOCK, HOLDLOCK)
            WHERE IdFeriado = :id
               OR (Fecha BETWEEN :desde AND :hasta
                   AND EsFeriado = 1 AND IdFeriado IS NULL)
            """
        ),
        {"id": id_feriado, "desde": desde, "hasta": hasta},
    ).scalars()
    return set(filas)


def marcar_dia(conn: Connection, fecha: date, id_feriado: int) -> int:
    """EsFeriado = 1 e IdFeriado del día (si existe en el calendario)."""
    return conn.execute(
        text(
            """
            UPDATE Contabilidad.FechaContable
            SET EsFeriado = 1, IdFeriado = :id
            WHERE Fecha = :fecha
            """
        ),
        {"fecha": fecha, "id": id_feriado},
    ).rowcount


def desmarcar_dia(conn: Connection, fecha: date) -> int:
    """EsFeriado = 0 e IdFeriado NULL del día."""
    return conn.execute(
        text(
            """
            UPDATE Contabilidad.FechaContable
            SET EsFeriado = 0, IdFeriado = NULL
            WHERE Fecha = :fecha
            """
        ),
        {"fecha": fecha},
    ).rowcount


def fecha_contable_vigente(conn: Connection) -> date | None:
    """Fecha del día contable en curso, con la misma expresión que usa
    fn_FechaModificable para FECHA_EN_CURSO (fn_IdFechaContable con la hora de
    Ecuador). None si el calendario no tiene fecha vigente."""
    return conn.execute(
        text(
            """
            SELECT v.Fecha
            FROM Contabilidad.FechaContable AS v
            WHERE v.IdFechaContable = Contabilidad.fn_IdFechaContable(
                CONVERT(datetime2, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time'))
            """
        )
    ).scalar()


def es_dia_contable(conn: Connection, fecha: date) -> bool | None:
    """FechaContable.EsDiaContable del día; None si no está en el calendario."""
    valor = conn.execute(
        text("SELECT EsDiaContable FROM Contabilidad.FechaContable WHERE Fecha = :f"),
        {"f": fecha},
    ).scalar()
    return None if valor is None else bool(valor)
