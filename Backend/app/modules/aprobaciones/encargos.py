"""Encargos temporales vigentes (PAR-I06). Se leen en cada decisión: empezar, vencer
o revocar un encargo surte efecto de inmediato."""

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import ProgrammingError

from app.core.database.entidad import id_actual


@dataclass(frozen=True)
class Encargo:
    id_encargo: int
    sujeto_delegante: str
    creado_por: int
    aprobado_por: int
    hasta: date | None = None


_VIGENTES = text(
    """SELECT e.IdEncargo, u.KeyUsuario, e.CreadoPor, e.AprobadoPor, e.Hasta
    FROM Organizacion.Encargo AS e
    JOIN Organizacion.Usuarios AS u
      ON u.IdEntidad = e.IdEntidad AND u.UsuarioID = e.IdDelegante
    WHERE e.IdEntidad = :entidad
      AND e.IdSustituto = :sustituto AND e.FechaRevocacionUTC IS NULL
      AND e.Desde <= :fecha AND e.Hasta >= :fecha
      AND u.Estado = 'Activo' AND u.KeyUsuario IS NOT NULL
    ORDER BY e.IdEncargo"""
)
_BLOQUEAR = text(
    """SELECT 1 FROM Organizacion.Encargo WITH (UPDLOCK, HOLDLOCK)
    WHERE IdEntidad = :entidad AND IdEncargo = :encargo
      AND FechaRevocacionUTC IS NULL
      AND Desde <= :fecha AND Hasta >= :fecha"""
)
_DE_DECISION = text(
    """SELECT u.KeyUsuario, e.CreadoPor, e.AprobadoPor
    FROM Organizacion.Encargo AS e
    JOIN Organizacion.Usuarios AS u
      ON u.IdEntidad = e.IdEntidad AND u.UsuarioID = e.IdDelegante
    WHERE e.IdEntidad = :entidad
      AND e.IdEncargo = :encargo AND e.IdSustituto = :sustituto"""
)


_REEMPLAZABA = text(
    """SELECT 1 FROM Organizacion.Encargo
    WHERE IdEntidad = :entidad AND IdDelegante = :delegante
      AND IdSustituto = :sustituto AND Desde <= :fecha AND Hasta >= :fecha
      AND (FechaRevocacionUTC IS NULL OR CAST(FechaRevocacionUTC AS date) >= :fecha)"""
)


def reemplazaba(seguridad: Engine, delegante: int, sustituto: int, fecha: date) -> bool:
    """¿`sustituto` estaba a cargo de lo de `delegante` en esa fecha?"""
    parametros = {
        "entidad": id_actual(),
        "delegante": delegante,
        "sustituto": sustituto,
        "fecha": fecha,
    }
    try:
        with seguridad.connect() as conn:
            return conn.execute(_REEMPLAZABA, parametros).first() is not None
    except ProgrammingError as error:
        if "42S02" not in str(error.orig):
            raise
        return False


def vigentes(seguridad: Engine, sustituto: int, fecha: date) -> list[Encargo]:
    try:
        with seguridad.connect() as conn:
            filas: Any = conn.execute(
                _VIGENTES,
                {"entidad": id_actual(), "sustituto": sustituto, "fecha": fecha},
            ).all()
    except ProgrammingError as error:
        # 42S02: la migración de PAR-I06 aún no está aplicada
        if "42S02" not in str(error.orig):
            raise
        return []
    return [Encargo(*f) for f in filas]


def sigue_vigente(conn: Connection, id_encargo: int, fecha: date) -> bool:
    """Bloquea el encargo dentro de la transacción que registra la decisión."""
    parametros = {"entidad": id_actual(), "encargo": id_encargo, "fecha": fecha}
    return conn.execute(_BLOQUEAR, parametros).scalar() is not None


def delegante_de_decision(
    seguridad: Engine, id_encargo: int, sustituto: int
) -> Encargo | None:
    """El encargo de una decisión ya registrada, para terminar de aplicarla."""
    parametros = {
        "entidad": id_actual(),
        "encargo": id_encargo,
        "sustituto": sustituto,
    }
    with seguridad.connect() as conn:
        fila = conn.execute(_DE_DECISION, parametros).first()
    if fila is None or fila[0] is None:
        return None
    return Encargo(id_encargo, *fila)
