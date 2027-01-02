"""E4-05 (#2357) · SQL de la generación anual del calendario contable (CooperativaDB)."""

from datetime import date
from typing import Any

from sqlalchemy import Connection, text


def ultima_fecha(conn: Connection) -> date | None:
    """Último día cargado; None si la cooperativa aún no tiene calendario."""
    return conn.execute(
        text("SELECT MAX(Fecha) FROM Contabilidad.FechaContable")
    ).scalar()


def contar_feriados_nacionales(conn: Connection, anio: int) -> int:
    return int(
        conn.execute(
            text(
                """
                SELECT COUNT(*) FROM Contabilidad.Feriado
                WHERE FestivaNacional = 1 AND FechaDesde BETWEEN :inicio AND :fin
                """
            ),
            {"inicio": date(anio, 1, 1), "fin": date(anio, 12, 31)},
        ).scalar_one()
    )


def insertar_dias(conn: Connection, anio: int, ultima: date) -> None:
    """Todos los días del año, con sus feriados nacionales y la hora de corte del último
    día cargado. EsDiaContable y Anio son columnas calculadas."""
    conn.execute(
        text(
            """
            INSERT INTO Contabilidad.FechaContable
                (Fecha, NumeroDiaSemana, NombreDiaSemana, EsFeriado, IdFeriado, HoraCorte)
            SELECT d.Fecha, s.Numero,
                   CHOOSE(s.Numero, N'Lunes', N'Martes', N'Miércoles', N'Jueves',
                          N'Viernes', N'Sábado', N'Domingo'),
                   CASE WHEN f.IdFeriado IS NULL THEN 0 ELSE 1 END, f.IdFeriado,
                   u.HoraCorte
            FROM (VALUES (0), (1), (2), (3)) AS c(N)
            CROSS JOIN (VALUES (0),(1),(2),(3),(4),(5),(6),(7),(8),(9)) AS x(N)
            CROSS JOIN (VALUES (0),(1),(2),(3),(4),(5),(6),(7),(8),(9)) AS y(N)
            CROSS APPLY (SELECT DATEADD(day, 100 * c.N + 10 * x.N + y.N,
                                        CONVERT(date, :inicio)) AS Fecha) AS d
            CROSS APPLY (SELECT DATEDIFF(day, '19000101', d.Fecha) % 7 + 1 AS Numero) AS s
            JOIN Contabilidad.FechaContable AS u ON u.Fecha = :ultima
            LEFT JOIN Contabilidad.Feriado AS f
              ON f.FestivaNacional = 1 AND d.Fecha BETWEEN f.FechaDesde AND f.FechaHasta
            WHERE d.Fecha <= :fin
            ORDER BY d.Fecha
            """
        ),
        {"inicio": date(anio, 1, 1), "fin": date(anio, 12, 31), "ultima": ultima},
    )


def insertar_periodos(conn: Connection, anio: int) -> None:
    conn.execute(
        text(
            """
            INSERT INTO Contabilidad.PeriodoContable (Anio, Mes, Estado)
            SELECT :anio, m.Mes, 'ABIERTO'
            FROM (VALUES (1),(2),(3),(4),(5),(6),(7),(8),(9),(10),(11),(12)) AS m(Mes)
            WHERE NOT EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable AS p
                              WHERE p.Anio = :anio AND p.Mes = m.Mes)
            ORDER BY m.Mes
            """
        ),
        {"anio": anio},
    )


def resumen(conn: Connection, anio: int) -> dict[str, Any]:
    """Lo que quedó cargado del año."""
    fila = (
        conn.execute(
            text(
                """
                SELECT COUNT(*) AS dias,
                       COALESCE(SUM(CONVERT(int, EsDiaContable)), 0) AS dias_contables,
                       COALESCE(SUM(CONVERT(int, EsFeriado)), 0) AS dias_feriados,
                       (SELECT COUNT(*) FROM Contabilidad.PeriodoContable
                        WHERE Anio = :anio) AS periodos
                FROM Contabilidad.FechaContable
                WHERE Fecha BETWEEN :inicio AND :fin
                """
            ),
            {"anio": anio, "inicio": date(anio, 1, 1), "fin": date(anio, 12, 31)},
        )
        .mappings()
        .one()
    )
    return dict(fila)
