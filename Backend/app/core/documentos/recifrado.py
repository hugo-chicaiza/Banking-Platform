"""Recifra los documentos con la versión activa de la clave (SEG-I07.1).

    python -m app.core.documentos.recifrado             # solo cuenta
    python -m app.core.documentos.recifrado --aplicar   # recifra

Rotar no lo necesita: cada documento se lee con su versión. Hace falta antes de
deshabilitar una versión del gestor, y al terminar debe quedar en 0 pendientes y 0
ilegibles. Es repetible y puede interrumpirse: cada documento se comprueba antes de
escribirlo y solo se reemplaza si nadie lo cambió entretanto.
"""

import argparse
import hashlib
import logging
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidTag

from app.core.database.mongo import coleccion
from app.core.documentos.almacen import COLECCION, AlmacenMongo
from app.core.documentos.servicio import ServicioDocumentos
from app.core.security import claves

logger = logging.getLogger(__name__)


@dataclass
class Resultado:
    al_dia: int = 0
    pendientes: int = 0
    recifrados: int = 0
    ilegibles: int = 0


def recifrar(col: Any, llavero: claves.Llavero, *, aplicar: bool) -> Resultado:
    servicio = ServicioDocumentos(AlmacenMongo(col), b"", 0, None, llavero)
    total = Resultado()
    # Primero los identificadores: recifrar mientras se recorre podría repetir documentos
    for clave in [doc["_id"] for doc in col.find({}, {"_id": 1})]:
        doc = col.find_one(
            {"_id": clave}, {"contenido": 1, "idEntidad": 1, "sha256": 1}
        )
        if doc is None:
            continue
        cifrado, entidad = bytes(doc["contenido"]), doc.get("idEntidad")
        if claves.version_de(cifrado) == llavero.activa:
            total.al_dia += 1
            continue
        destino = entidad or 1
        try:
            contenido = servicio.descifrar(clave, cifrado, destino, entidad)
        except InvalidTag:
            total.ilegibles += 1
            continue
        if hashlib.sha256(contenido).hexdigest() != doc["sha256"]:
            total.ilegibles += 1
            continue
        if not aplicar:
            total.pendientes += 1
            continue
        nuevo = servicio.cifrar(clave, contenido, destino)
        if servicio.descifrar(clave, nuevo, destino, destino) != contenido:
            raise RuntimeError("El recifrado no se pudo comprobar.")
        cambio = col.update_one(
            {"_id": clave, "contenido": doc["contenido"]},
            {"$set": {"contenido": nuevo, "idEntidad": destino}},
        )
        if cambio.modified_count:
            total.recifrados += 1
        else:
            total.pendientes += 1
    return total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Recifra documentos tras una rotación."
    )
    parser.add_argument("--aplicar", action="store_true", help="Escribe los cambios.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    llavero = claves.llavero("documentos")
    col = coleccion(COLECCION)
    if llavero is None or col is None:
        raise SystemExit("Se requieren GESTOR_CLAVES=keyvault y MONGO_URI.")
    total = recifrar(col, llavero, aplicar=args.aplicar)
    logger.info(
        "recifrado: aplicar=%s al_dia=%d pendientes=%d recifrados=%d ilegibles=%d",
        args.aplicar,
        total.al_dia,
        total.pendientes,
        total.recifrados,
        total.ilegibles,
    )
    return 1 if total.ilegibles or (args.aplicar and total.pendientes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
