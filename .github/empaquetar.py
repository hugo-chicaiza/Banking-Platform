#!/usr/bin/env python3
"""Arma el paquete que se despliega y, con --produccion, lo comprueba (ASVS 15.2.3).

  python .github/empaquetar.py paquete [--produccion]

Solo entra lo que la aplicación necesita para funcionar: ni pruebas, ni scripts, ni documentación, ni ejemplos.
En producción tampoco las funciones de desarrollo. Los tres despliegues y el CI usan este mismo archivo.
"""

import shutil
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "Backend"
INCLUIDO = ("app", "migrations", "requirements.txt")
# Simuladores y laboratorios: `app.core.config.opcionales.si_viene` los omite cuando faltan
SOLO_DESARROLLO = (
    "app/smoke_test.py",
    "app/modules/atm/simulador_router.py",
    "app/modules/tarjetas/pruebas_router.py",
    "app/modules/creditos/instrumentos_demo_api.py",
    "app/modules/creditos/instrumentos_qa.py",
)


def empaquetar(destino: Path, produccion: bool) -> None:
    if destino.exists():
        sys.exit(f"::error::{destino} ya existe")
    for nombre in INCLUIDO:
        origen = BACKEND / nombre
        if origen.is_dir():
            shutil.copytree(
                origen,
                destino / nombre,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
        else:
            destino.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origen, destino / nombre)
    if produccion:
        for nombre in SOLO_DESARROLLO:
            (
                destino / nombre
            ).unlink()  # si se renombra, falla en vez de publicarse sin aviso


def problemas(paquete: Path) -> list[str]:
    """Lo que un paquete de producción no puede llevar."""
    prohibidas = {"tests", "test", "scripts", "docs", "examples", "contract", "demo"}
    return [
        r.as_posix()
        for archivo in sorted(paquete.rglob("*"))
        if archivo.is_file()
        and "__pycache__" not in (r := archivo.relative_to(paquete)).parts
        and (
            prohibidas & set(r.parts[:-1])
            or r.name.startswith(("test_", "conftest", ".env"))
            or r.as_posix() in SOLO_DESARROLLO
        )
    ]


def main() -> None:
    destino, produccion = Path(sys.argv[1]).resolve(), "--produccion" in sys.argv[2:]
    empaquetar(destino, produccion)
    if produccion and (malos := problemas(destino)):
        sys.exit("::error::El artefacto de producción lleva: " + ", ".join(malos))
    print(f"Paquete {'de producción ' if produccion else ''}en {destino}")


if __name__ == "__main__":
    main()
