"""Encargos temporales vigentes (PAR-I06). Se leen en cada decisión: empezar, vencer
o revocar un encargo surte efecto de inmediato."""

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import ProgrammingError


@dataclass(frozen=True)
class Encargo:
    id_encargo: int
    sujeto_delegante: str


_VIGENTES = text(
    """SELECT e.IdEncargo, u.KeyUsuario
    FROM Organizacion.Encargo AS e
    JOIN Organizacion.Usuarios AS u ON u.UsuarioID = e.IdDelegante
    WHERE e.IdSustituto = :sustituto AND e.FechaRevocacionUTC IS NULL
      AND e.Desde <= :fecha AND e.Hasta >= :fecha
      AND u.Estado = 'Activo' AND u.KeyUsuario IS NOT NULL
    ORDER BY e.IdEncargo"""
)
_BLOQUEAR = text(
    """SELECT 1 FROM Organizacion.Encargo WITH (UPDLOCK, HOLDLOCK)
    WHERE IdEncargo = :encargo AND FechaRevocacionUTC IS NULL
      AND Desde <= :fecha AND Hasta >= :fecha"""
)
_DE_DECISION = text(
    """SELECT u.KeyUsuario
    FROM Organizacion.Encargo AS e
    JOIN Organizacion.Usuarios AS u ON u.UsuarioID = e.IdDelegante
    WHERE e.IdEncargo = :encargo AND e.IdSustituto = :sustituto"""
)


def vigentes(seguridad: Engine, sustituto: int, fecha: date) -> list[Encargo]:
    try:
        with seguridad.connect() as conn:
            filas: Any = conn.execute(
                _VIGENTES, {"sustituto": sustituto, "fecha": fecha}
            ).all()
    except ProgrammingError as error:
        # 42S02: la migración de PAR-I06 aún no está aplicada
        if "42S02" not in str(error.orig):
            raise
        return []
    return [Encargo(f[0], f[1]) for f in filas]


def sigue_vigente(conn: Connection, id_encargo: int, fecha: date) -> bool:
    """Bloquea el encargo dentro de la transacción que registra la decisión."""
    return (
        conn.execute(_BLOQUEAR, {"encargo": id_encargo, "fecha": fecha}).scalar()
        is not None
    )


def delegante_de_decision(
    seguridad: Engine, id_encargo: int, sustituto: int
) -> str | None:
    """Delegante de una decisión ya registrada, para terminar de aplicarla."""
    with seguridad.connect() as conn:
        return conn.execute(
            _DE_DECISION, {"encargo": id_encargo, "sustituto": sustituto}
        ).scalar()
