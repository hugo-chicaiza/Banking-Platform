"""E1-11 (#368) · SQL de feriados (CooperativaDB). Consultas parametrizadas.

Tabla real de dev, `Contabilidad.Feriado`: IdFeriado (PK), Nombre varchar(150),
FechaDesde, FechaHasta, FechaOriginal, EsTrasladado, MotivoTraslado varchar(200),
FestivaNacional, FestivaLocal, IdCiudad, FechaRegistro (default, hora de Ecuador) y
RegistradoPor. Sin columna de estado: la baja es física. FechaContable.IdFeriado
tiene FK a la tabla (FK_FechaContable_Feriado): se limpia antes de borrar.

Desde la migración 202612292000 los nacionales viven en `Contabilidad.FeriadoNacional`,
común a todas las cooperativas, y cada una tiene su copia enlazada (IdFeriadoNacional):
el calendario contable, las consultas y la FK siguen siendo de cada cooperativa.
"""

from datetime import date, timedelta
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


def dias_feriados(
    conn: Connection, desde: date, hasta: date, id_agencia: str | None
) -> frozenset[date]:
    """Días feriados del rango para una agencia: los nacionales y los de su ciudad.
    Sin agencia, solo los nacionales. Incluye los días que el calendario sembrado marca
    como feriado sin vínculo (IdFeriado nulo)."""
    filas = conn.execute(
        text(
            """
            SELECT f.FechaDesde AS desde, f.FechaHasta AS hasta
            FROM Contabilidad.Feriado AS f
            WHERE f.FechaDesde <= :hasta AND f.FechaHasta >= :desde
              AND (f.FestivaNacional = 1
                   OR (f.FestivaLocal = 1 AND EXISTS (
                       SELECT 1 FROM Organizacion.Agencia AS a
                       WHERE a.IdAgencia = :agencia AND a.IdCiudad = f.IdCiudad)))
            UNION ALL
            SELECT c.Fecha, c.Fecha
            FROM Contabilidad.FechaContable AS c
            WHERE c.Fecha BETWEEN :desde AND :hasta
              AND c.EsFeriado = 1 AND c.IdFeriado IS NULL
            """
        ),
        {"desde": desde, "hasta": hasta, "agencia": id_agencia},
    ).all()
    return frozenset(
        inicio + timedelta(days=n)
        for inicio, fin in ((max(f.desde, desde), min(f.hasta, hasta)) for f in filas)
        for n in range((fin - inicio).days + 1)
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


def hay_solape_local(
    conn: Connection, id_ciudad: int, desde: date, hasta: date, excepto: int | None
) -> bool:
    """Como hay_solape_nacional, entre los feriados de una misma ciudad."""
    valor = conn.execute(
        text(
            """
            SELECT TOP (1) 1
            FROM Contabilidad.Feriado WITH (UPDLOCK, HOLDLOCK)
            WHERE FestivaLocal = 1 AND IdCiudad = :ciudad
              AND FechaDesde <= :hasta AND FechaHasta >= :desde
              AND (:excepto IS NULL OR IdFeriado <> :excepto)
            """
        ),
        {"ciudad": id_ciudad, "desde": desde, "hasta": hasta, "excepto": excepto},
    ).scalar()
    return valor is not None


def insertar(conn: Connection, datos: dict[str, Any]) -> int:
    """Inserta un feriado; devuelve su IdFeriado. Con `id_ciudad` es local; sin ella,
    nacional.

    `datos`: nombre, fecha_desde, fecha_hasta, fecha_original, motivo_traslado,
    id_ciudad, actor. EsTrasladado sale de fecha_original. FechaRegistro usa su default (hora de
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
                        :motivo_traslado, :nacional, :local, :id_ciudad, :actor);
                SELECT IdFeriado FROM @ids;
                """
            ),
            {
                **datos,
                "nacional": datos["id_ciudad"] is None,
                "local": datos["id_ciudad"] is not None,
            },
        ).scalar_one()
    )


def actualizar(conn: Connection, id_feriado: int, datos: dict[str, Any]) -> int:
    """Reescribe un feriado sin cambiar su ámbito: un nacional sigue sin ciudad y un
    local puede pasar a otra. Filas afectadas."""
    return conn.execute(
        text(
            """
            UPDATE Contabilidad.Feriado
            SET Nombre = :nombre,
                FechaDesde = :fecha_desde,
                FechaHasta = :fecha_hasta,
                FechaOriginal = :fecha_original,
                EsTrasladado = CASE WHEN :fecha_original IS NULL THEN 0 ELSE 1 END,
                MotivoTraslado = :motivo_traslado,
                IdCiudad = :id_ciudad
            WHERE IdFeriado = :id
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
# Feriados nacionales, comunes a todas las cooperativas
# ---------------------------------------------------------------------------


def hay_nacionales_comunes(conn: Connection) -> bool:
    """Si la migración 202612292000 ya está aplicada."""
    valor = conn.execute(
        text("SELECT OBJECT_ID(N'Contabilidad.FeriadoNacional', N'U')")
    ).scalar()
    return valor is not None


def enlace_nacional(conn: Connection, id_feriado: int) -> int | None:
    """IdFeriadoNacional de un feriado; None si es local o no existe."""
    return conn.execute(
        text(
            "SELECT IdFeriadoNacional FROM Contabilidad.Feriado WHERE IdFeriado = :id"
        ),
        {"id": id_feriado},
    ).scalar()


def bloquear_nacional(conn: Connection, id_nacional: int) -> dict[str, Any] | None:
    """El feriado nacional, bloqueado hasta el fin de la transacción."""
    fila = (
        conn.execute(
            text(
                """
                SELECT Nombre AS nombre, FechaDesde AS fecha_desde,
                       FechaHasta AS fecha_hasta, FechaOriginal AS fecha_original,
                       MotivoTraslado AS motivo_traslado
                FROM Contabilidad.FeriadoNacional WITH (UPDLOCK, HOLDLOCK)
                WHERE IdFeriadoNacional = :id
                """
            ),
            {"id": id_nacional},
        )
        .mappings()
        .first()
    )
    return {**fila, "id_ciudad": None} if fila else None


def insertar_nacional(conn: Connection, datos: dict[str, Any]) -> int:
    return int(
        conn.execute(
            text(
                """
                SET NOCOUNT ON;
                INSERT INTO Contabilidad.FeriadoNacional
                    (Nombre, FechaDesde, FechaHasta, FechaOriginal, MotivoTraslado,
                     RegistradoPor)
                OUTPUT INSERTED.IdFeriadoNacional
                VALUES (:nombre, :fecha_desde, :fecha_hasta, :fecha_original,
                        :motivo_traslado, :actor);
                """
            ),
            datos,
        ).scalar_one()
    )


def actualizar_nacional(
    conn: Connection, id_nacional: int, datos: dict[str, Any]
) -> None:
    conn.execute(
        text(
            """
            UPDATE Contabilidad.FeriadoNacional
            SET Nombre = :nombre, FechaDesde = :fecha_desde, FechaHasta = :fecha_hasta,
                FechaOriginal = :fecha_original, MotivoTraslado = :motivo_traslado
            WHERE IdFeriadoNacional = :id
            """
        ),
        {**datos, "id": id_nacional},
    )


def eliminar_nacional(conn: Connection, id_nacional: int) -> None:
    """Después de quitar todas las copias (FK_Feriado_FeriadoNacional)."""
    conn.execute(
        text("DELETE FROM Contabilidad.FeriadoNacional WHERE IdFeriadoNacional = :id"),
        {"id": id_nacional},
    )


def id_de_la_copia(conn: Connection, id_nacional: int) -> int | None:
    """IdFeriado de la copia de un feriado nacional en la cooperativa en curso."""
    return conn.execute(
        text(
            """
            SELECT IdFeriado FROM Contabilidad.Feriado WITH (UPDLOCK, HOLDLOCK)
            WHERE IdFeriadoNacional = :id
            """
        ),
        {"id": id_nacional},
    ).scalar()


def insertar_copia(conn: Connection, id_nacional: int) -> int:
    """Copia el feriado nacional a la cooperativa en curso; devuelve su IdFeriado."""
    return int(
        conn.execute(
            text(
                """
                SET NOCOUNT ON;
                DECLARE @ids TABLE (IdFeriado int);
                INSERT INTO Contabilidad.Feriado
                    (Nombre, FechaDesde, FechaHasta, FechaOriginal, EsTrasladado,
                     MotivoTraslado, FestivaNacional, FestivaLocal, IdCiudad,
                     RegistradoPor, IdFeriadoNacional)
                OUTPUT INSERTED.IdFeriado INTO @ids
                SELECT Nombre, FechaDesde, FechaHasta, FechaOriginal,
                       CASE WHEN FechaOriginal IS NULL THEN 0 ELSE 1 END,
                       MotivoTraslado, 1, 0, NULL, RegistradoPor, IdFeriadoNacional
                FROM Contabilidad.FeriadoNacional
                WHERE IdFeriadoNacional = :id;
                SELECT IdFeriado FROM @ids;
                """
            ),
            {"id": id_nacional},
        ).scalar_one()
    )


def hay_calendario(conn: Connection) -> bool:
    """Si la cooperativa en curso ya tiene calendario contable."""
    valor = conn.execute(
        text("SELECT TOP (1) 1 FROM Contabilidad.FechaContable")
    ).scalar()
    return valor is not None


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
