"""Migración repetible de metadatos de entidad en MongoDB (AIS-I07.1 / I07.3).

Asigna `idEntidad = 1` a los documentos y sobres de PIN existentes que aún no tienen
este campo, sin re-cifrar el contenido (el descifrado de la entidad 1 mantiene la
compatibilidad con el formato previo). Es idempotente: puede ejecutarse varias veces.
"""

import argparse
import logging
from dataclasses import dataclass
from typing import Any

from app.core.database.mongo import coleccion
from app.core.documentos.almacen import COLECCION as COLECCION_DOCUMENTOS
from app.modules.tarjetas.sobre_pin import COLECCION as COLECCION_SOBRES

logger = logging.getLogger(__name__)

_FILTRO_SIN_ENTIDAD: dict[str, Any] = {
    "$or": [{"idEntidad": {"$exists": False}}, {"idEntidad": None}]
}
_ENTIDAD_INICIAL = 1


@dataclass(frozen=True)
class ResultadoMigracion:
    """Conteo de registros pendientes o actualizados por colección."""

    documentos: int
    sobres_pin: int


def migrar_coleccion(col: Any, *, solo_contar: bool = False) -> int:
    """Asigna `idEntidad = 1` a los documentos sin entidad en `col`."""
    if solo_contar:
        return int(col.count_documents(_FILTRO_SIN_ENTIDAD))
    resultado = col.update_many(
        _FILTRO_SIN_ENTIDAD, {"$set": {"idEntidad": _ENTIDAD_INICIAL}}
    )
    return int(resultado.modified_count)


def ejecutar_migracion(
    *,
    coleccion_documentos: Any | None = None,
    coleccion_sobres: Any | None = None,
    solo_contar: bool = False,
) -> ResultadoMigracion:
    """Ejecuta la migración repetible sobre `documentos` y `sobres_pin`."""
    docs = (
        coleccion_documentos
        if coleccion_documentos is not None
        else coleccion(COLECCION_DOCUMENTOS)
    )
    sobres = (
        coleccion_sobres
        if coleccion_sobres is not None
        else coleccion(COLECCION_SOBRES)
    )
    if docs is None or sobres is None:
        raise RuntimeError("MONGO_URI no está configurada para migrar metadatos.")
    total_docs = migrar_coleccion(docs, solo_contar=solo_contar)
    total_sobres = migrar_coleccion(sobres, solo_contar=solo_contar)
    return ResultadoMigracion(documentos=total_docs, sobres_pin=total_sobres)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Asigna idEntidad=1 a documentos y sobres de PIN legados en MongoDB."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo cuenta los registros sin modificar la base.",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    resultado = ejecutar_migracion(solo_contar=args.dry_run)
    logger.info(
        "migracion_entidad: dry_run=%s documentos=%d sobres_pin=%d",
        args.dry_run,
        resultado.documentos,
        resultado.sobres_pin,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
