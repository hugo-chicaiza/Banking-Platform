"""Motivos de reverso vigentes del catálogo propio de la entidad."""

from datetime import date

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.database.entidad import actual


class MotivoVigente(CamelModel):
    codigo: str
    nombre: str


_MOTIVOS = text("""
    SELECT v.Codigo AS codigo,v.Nombre AS nombre
    FROM Catalogo.DefinicionEntidad c
    JOIN Catalogo.ValorEntidad v ON v.IdEntidad=c.IdEntidad AND v.IdCatalogo=c.IdCatalogo
    WHERE c.IdEntidad=:entidad AND c.Codigo='motivos-reverso'
      AND v.VigenciaDesde<=:fecha AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta>=:fecha)
      AND (:codigo IS NULL OR v.Codigo=:codigo)
    ORDER BY v.Nombre,v.Codigo
""")


def vigentes(
    conn: Connection, fecha: date, *, codigo: str | None = None
) -> list[MotivoVigente]:
    entidad = actual()
    if entidad is None:
        raise problema(
            403, "ENTIDAD_NO_RESUELTA", "La sesión no tiene una entidad válida."
        )
    filas = conn.execute(
        _MOTIVOS, {"entidad": entidad.id, "fecha": fecha, "codigo": codigo}
    ).mappings()
    return [MotivoVigente.model_validate(fila) for fila in filas]


def nombre_vigente(conn: Connection, fecha: date, codigo: str) -> str:
    motivos = vigentes(conn, fecha, codigo=codigo)
    if len(motivos) != 1:
        raise problema(
            409,
            "MOTIVO_REVERSO_NO_VIGENTE",
            "El motivo ya no está disponible. Selecciona un motivo vigente.",
        )
    return motivos[0].nombre
