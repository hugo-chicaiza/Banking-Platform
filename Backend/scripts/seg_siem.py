"""Ejecutar localmente con --archivo RUTA [--continuo] [--apagado]."""

import argparse
import time
from functools import partial
from pathlib import Path

from app.core.database.db import get_engine
from app.core.database.entidad import Entidad, recorrer_entidades
from app.modules.auditoria.siem import enviar, receptor


def apagado(e: int, i: int, r: str) -> None:
    raise ConnectionError


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--archivo", type=Path, required=True)
    p.add_argument("--continuo", action="store_true")
    p.add_argument("--apagado", action="store_true")
    args = p.parse_args()

    def lote(_: Entidad) -> int:
        with get_engine("seguridad").begin() as conn:
            return enviar(
                conn, apagado if args.apagado else partial(receptor, args.archivo)
            )

    while True:
        recorrer_entidades(lote)
        if not args.continuo:
            return
        time.sleep(3)


if __name__ == "__main__":
    main()
