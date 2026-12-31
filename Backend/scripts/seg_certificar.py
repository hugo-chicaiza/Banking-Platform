"""Ejecutar diariamente con un directorio privado de inventarios por organización."""

import argparse
from pathlib import Path

from app.core.database.db import get_engine
from app.core.database.entidad import Entidad, id_actual, recorrer_entidades
from app.modules.seguridad.programacion import Inventario, generar


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("directorio", type=Path)
    args = p.parse_args()

    def ejecutar(_: Entidad) -> None:
        archivo = args.directorio / f"{id_actual()}.json"
        inventario = Inventario.model_validate_json(archivo.read_bytes())
        with get_engine("seguridad").begin() as conn:
            resultado = generar(conn, inventario)
        print(id_actual(), resultado)

    recorrer_entidades(ejecutar)


if __name__ == "__main__":
    main()
