"""Atomic calendar reconciliation. Production callers cannot enable uncoordinated writes."""

from collections.abc import Callable
from datetime import date
from typing import Protocol

from sqlalchemy import Connection, text

from app.core.api.errors import problema


class AlcanceFeriado(Protocol):
    fecha_desde: date
    fecha_hasta: date
    id_ciudad: int | None


BloqueoDia = Callable[[Connection, int], None]


def reconciliar(
    conn: Connection,
    anterior: AlcanceFeriado | None,
    nuevo: AlcanceFeriado | None,
    *,
    bloquear_dia: BloqueoDia | None = None,
) -> None:
    """Caller owns the catalogue change, reconciliation and audit transaction.

    The callback must use the same lock and order as closing and all journal writers.
    Until that protocol exists, no caller supplies a callback.
    """
    if not conn.in_transaction():
        raise RuntimeError("El calendario requiere la transacción del catálogo.")
    dias: set[tuple[date, int]] = set()
    for feriado in (anterior, nuevo):
        if feriado is None or feriado.id_ciudad is not None:
            continue
        encontrados = conn.execute(
            text("""
            SELECT Fecha, IdFechaContable FROM Contabilidad.FechaContable WITH (HOLDLOCK)
            WHERE Fecha BETWEEN :inicio AND :fin
        """),
            {"inicio": feriado.fecha_desde, "fin": feriado.fecha_hasta},
        )
        dias.update((fecha, id_dia) for fecha, id_dia in encontrados)

    if dias and bloquear_dia is None:
        raise problema(
            409,
            "CALENDARIO_BLOQUEO_NO_COORDINADO",
            "El cambio afecta un calendario existente y requiere el protocolo de cierre contable.",
        )
    if bloquear_dia is None:
        return

    for _, id_dia in sorted(dias):
        bloquear_dia(conn, id_dia)
    for fecha, id_dia in sorted(dias):
        elegible = conn.execute(
            text("""
            SELECT 1
            FROM Contabilidad.FechaContable d
            JOIN Contabilidad.PeriodoContable p WITH (HOLDLOCK)
              ON p.Anio=YEAR(d.Fecha) AND p.Mes=MONTH(d.Fecha)
            WHERE d.IdFechaContable=:id AND d.EstadoDia='ABIERTO' AND p.Estado='ABIERTO'
              AND NOT EXISTS (
                SELECT 1 FROM Contabilidad.AsientoContable a WITH (HOLDLOCK)
                WHERE a.IdFechaContable=d.IdFechaContable
              )
        """),
            {"id": id_dia},
        ).scalar()
        if not elegible:
            raise problema(
                409,
                "DIA_CONTABLE_PROTEGIDO",
                "El día tiene cierre, período cerrado o asientos.",
            )
        id_feriado = conn.execute(
            text("""
            SELECT IdFeriado FROM Contabilidad.Feriado WITH (HOLDLOCK)
            WHERE Anulado=0 AND FestivaNacional=1 AND FechaDesde<=:fecha AND FechaHasta>=:fecha
        """),
            {"fecha": fecha},
        ).scalar_one_or_none()
        conn.execute(
            text("""
            UPDATE Contabilidad.FechaContable SET IdFeriado=:feriado, EsFeriado=:aplica
            WHERE IdFechaContable=:id
        """),
            {"feriado": id_feriado, "aplica": id_feriado is not None, "id": id_dia},
        )
