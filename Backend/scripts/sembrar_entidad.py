"""Siembra catálogos, parámetros, plan de cuentas, matriz y numeraciones por entidad.

Desde Backend: python -m scripts.sembrar_entidad <id_entidad> [--plantilla 1]
Es idempotente: ejecutarlo más de una vez no duplica filas ni modifica otra entidad.
"""

import argparse
import sys

from app.modules.plataforma.semillas import PLANTILLA_POR_DEFECTO, sembrar_entidad


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "id_entidad", type=int, help="Identificador de la nueva entidad"
    )
    parser.add_argument(
        "--plantilla",
        type=int,
        default=PLANTILLA_POR_DEFECTO,
        help=f"Entidad plantilla (por defecto {PLANTILLA_POR_DEFECTO})",
    )
    args = parser.parse_args(argv)
    try:
        sembrar_entidad(args.id_entidad, plantilla=args.plantilla)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Entidad {args.id_entidad} sembrada desde plantilla {args.plantilla}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
