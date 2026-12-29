#!/usr/bin/env python3
"""Bloquea un hallazgo alto de ZAP. También falla si el informe no cubre la API: eso no es «sin hallazgos».

python verificar_zap.py zap-report.json http://localhost:8471
"""

import json
import sys


def problemas(informe: dict, origen: str) -> list[str]:
    sitio = next((s for s in informe.get("site", []) if s.get("@name") == origen), None)
    if not sitio or not sitio.get("alerts"):
        return [f"El informe de ZAP no cubre {origen}: el escaneo no se ejecutó bien"]
    return [
        f"ZAP alto: {a.get('alert')} ({a.get('count')} casos)"
        for a in sitio["alerts"]
        if int(a.get("riskcode", 3)) >= 3
    ]


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as archivo:
        malos = problemas(json.load(archivo), sys.argv[2])
    for p in malos:
        print(f"::error::{p}")
    if malos:
        sys.exit(1)
    print("ZAP OK: ningún hallazgo alto.")


if __name__ == "__main__":
    main()
