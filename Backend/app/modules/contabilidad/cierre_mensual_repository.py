"""E4-07 (#385) · SQL del cierre mensual.

CooperativaDB: período, calendario, cierres diarios y asientos del mes; el cierre lo hace
`Contabilidad.usp_CerrarPeriodo`, que vuelve a verificar todo en la base. SeguridadDB: la
solicitud CON-CIERRE-MENSUAL en curso. Solo consultas parametrizadas con `text()`.

Los asientos se cuentan por el mes de FechaAsiento (YEAR/MONTH), igual que el
procedimiento y el trigger trg_PeriodoContable_Cierre.
"""

from datetime import date
from typing import Any

from sqlalchemy import Connection, text

from app.core.database.db import get_engine


def _one(
    conn: Connection, sql: str, params: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    fila = conn.execute(text(sql), params or {}).mappings().first()
    return dict(fila) if fila else None


def periodo(
    conn: Connection, anio: int, mes: int, *, bloquear: bool = False
) -> dict[str, Any] | None:
    """Estado y fecha de cierre del mes; None si no está en PeriodoContable.
    Con `bloquear`, la fila queda con UPDLOCK y HOLDLOCK hasta el commit."""
    sql = (
        """
        SELECT Estado AS estado, FechaCierre AS fecha_cierre
        FROM Contabilidad.PeriodoContable WITH (UPDLOCK, HOLDLOCK)
        WHERE Anio = :anio AND Mes = :mes
        """
        if bloquear
        else """
        SELECT Estado AS estado, FechaCierre AS fecha_cierre
        FROM Contabilidad.PeriodoContable
        WHERE Anio = :anio AND Mes = :mes
        """
    )
    return _one(conn, sql, {"anio": anio, "mes": mes})


def meses_anteriores_abiertos(conn: Connection, anio: int, mes: int) -> list[str]:
    """Meses anteriores ABIERTOS que bloquean el cierre ('AAAA-MM', en orden).

    No cuentan los anteriores al sistema: los que tienen días contables previos al
    primer día cerrado (nunca se podrán cerrar). Misma regla que 51503 en
    usp_CerrarPeriodo.
    """
    filas = conn.execute(
        text(
            """
            SELECT p.Anio AS anio, p.Mes AS mes
            FROM Contabilidad.PeriodoContable AS p
            CROSS JOIN (
                SELECT MIN(f.Fecha) AS fecha
                FROM Contabilidad.CierreDiario AS c
                JOIN Contabilidad.FechaContable AS f ON f.IdFechaContable = c.IdFechaContable
                WHERE c.Estado = 'CERRADO'
            ) AS primero
            WHERE (p.Anio < :anio OR (p.Anio = :anio AND p.Mes < :mes))
              AND p.Estado = 'ABIERTO'
              AND NOT EXISTS (
                  SELECT 1 FROM Contabilidad.FechaContable AS f
                  WHERE f.EsDiaContable = 1
                    AND f.Fecha BETWEEN DATEFROMPARTS(p.Anio, p.Mes, 1)
                                    AND EOMONTH(DATEFROMPARTS(p.Anio, p.Mes, 1))
                    AND (primero.fecha IS NULL OR f.Fecha < primero.fecha))
            ORDER BY p.Anio, p.Mes
            """
        ),
        {"anio": anio, "mes": mes},
    ).mappings()
    return [f"{fila['anio']:04d}-{fila['mes']:02d}" for fila in filas]


def dias_del_mes(conn: Connection, desde: date, hasta: date) -> dict[str, Any]:
    """Días contables del mes, cuántos no tienen fila CERRADO en CierreDiario y el
    primero de ellos."""
    fila = _one(
        conn,
        """
        SELECT COUNT(*) AS contables,
               SUM(CASE WHEN c.IdFechaContable IS NULL THEN 1 ELSE 0 END) AS sin_cerrar,
               MIN(CASE WHEN c.IdFechaContable IS NULL THEN f.Fecha END) AS primero_sin_cerrar
        FROM Contabilidad.FechaContable AS f
        LEFT JOIN Contabilidad.CierreDiario AS c
               ON c.IdFechaContable = f.IdFechaContable AND c.Estado = 'CERRADO'
        WHERE f.EsDiaContable = 1 AND f.Fecha BETWEEN :desde AND :hasta
        """,
        {"desde": desde, "hasta": hasta},
    )
    if fila is None:  # una agregación siempre devuelve una fila
        return {"contables": 0, "sin_cerrar": 0, "primero_sin_cerrar": None}
    return {
        "contables": int(fila["contables"] or 0),
        "sin_cerrar": int(fila["sin_cerrar"] or 0),
        "primero_sin_cerrar": fila["primero_sin_cerrar"],
    }


def asientos_sin_contabilizar(conn: Connection, anio: int, mes: int) -> int:
    """Asientos del mes en BORRADOR o PENDIENTE_APROBACION."""
    valor = conn.execute(
        text(
            """
            SELECT COUNT(*) FROM Contabilidad.AsientoContable
            WHERE YEAR(FechaAsiento) = :anio AND MONTH(FechaAsiento) = :mes
              AND Estado IN ('BORRADOR', 'PENDIENTE_APROBACION')
            """
        ),
        {"anio": anio, "mes": mes},
    ).scalar()
    return int(valor or 0)


def asientos_descuadrados(conn: Connection, anio: int, mes: int) -> int:
    """Asientos CONTABILIZADOS del mes cuyos totales no coinciden con sus líneas
    (la misma consulta que 51504 en usp_CerrarPeriodo)."""
    valor = conn.execute(
        text(
            """
            SELECT COUNT(*)
            FROM Contabilidad.AsientoContable AS a
            OUTER APPLY (
                SELECT SUM(CASE WHEN m.TipoMovimiento = 'DEBITO' THEN m.Monto ELSE 0 END) AS deb,
                       SUM(CASE WHEN m.TipoMovimiento = 'CREDITO' THEN m.Monto ELSE 0 END) AS cre
                FROM Contabilidad.MovimientosContables AS m
                WHERE m.IdAsientoContable = a.IdAsientoContable
            ) AS l
            WHERE YEAR(a.FechaAsiento) = :anio AND MONTH(a.FechaAsiento) = :mes
              AND a.Estado = 'CONTABILIZADO'
              AND (ISNULL(l.deb, 0) <> a.TotalDebito OR ISNULL(l.cre, 0) <> a.TotalCredito)
            """
        ),
        {"anio": anio, "mes": mes},
    ).scalar()
    return int(valor or 0)


def cerrar_periodo(conn: Connection, anio: int, mes: int, cerrado_por: int) -> None:
    """usp_CerrarPeriodo: vuelve a verificar en la base y deja el mes CERRADO."""
    conn.execute(
        text(
            "EXEC Contabilidad.usp_CerrarPeriodo "
            "@Anio = :anio, @Mes = :mes, @CerradoPor = :cerrado_por"
        ),
        {"anio": anio, "mes": mes, "cerrado_por": cerrado_por},
    )


def solicitud_en_curso(
    organizacion: str, codigo: str, tipo: str, id_objetivo: str
) -> dict[str, Any] | None:
    """La solicitud Pendiente o Aprobada (EnCurso = 1) del mes, en SeguridadDB."""
    with get_engine("seguridad").connect() as seg:
        fila = (
            seg.execute(
                text(
                    """
                    SELECT TOP (1) IdSolicitud AS id_solicitud, Estado AS estado,
                           FechaSolicitud AS fecha_solicitud
                    FROM Seguridad.SolicitudAprobacion
                    WHERE IdOrganizacion = :org AND CodigoTransaccion = :codigo
                      AND TipoObjetivo = :tipo AND IdObjetivo = :id AND EnCurso = 1
                    ORDER BY IdSolicitud DESC
                    """
                ),
                {
                    "org": organizacion,
                    "codigo": codigo,
                    "tipo": tipo,
                    "id": id_objetivo,
                },
            )
            .mappings()
            .first()
        )
    return dict(fila) if fila else None
