"""Siembra catálogos, parámetros, plan de cuentas, matriz y numeraciones por entidad.

Desde Backend: python -m scripts.sembrar_entidad <id_entidad> [--plantilla 1] [--usuario N]
Es repetible: no duplica filas ni modifica lo que la entidad ya tiene.

Este script se ejecuta con login administrativo y con las políticas de aislamiento
activas: cada conexión fija la entidad en la que lee o escribe. La ruta de inicialización
de plataforma hace la misma siembra con el usuario de la aplicación, cuyo rol recibe los
permisos que deriva scripts/generar_aislamiento.py de las listas de semillas.
"""

import argparse
import sys

from app.modules.plataforma.semillas import PLANTILLA_POR_DEFECTO, sembrar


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
    parser.add_argument(
        "--usuario",
        type=int,
        help="UsuarioID de la entidad nueva, para copiar los accesos por rol",
    )
    args = parser.parse_args(argv)
    try:
        resumen = sembrar(
            args.id_entidad, plantilla=args.plantilla, id_usuario=args.usuario
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"Entidad {args.id_entidad} sembrada desde plantilla {args.plantilla}: "
        f"{sum(resumen.insertadas.values())} filas."
    )
    for tabla, motivo in sorted(resumen.excluidas.items()):
        print(f"no sembrada: {tabla} ({motivo})")
    for tabla, filas in sorted(resumen.omitidas.items()):
        print(f"descartadas: {filas} de {tabla} (su agencia o su padre no se siembra)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
