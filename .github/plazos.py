#!/usr/bin/env python3
"""Regla de excepciones de dependencias de la política de seguridad (igual en ambos repositorios).

Una excepción lleva issue, severidad y fecha límite; la fecha no pasa de la publicación del aviso más el plazo de
esa severidad, y vencida bloquea. Mientras está vigente, también un aviso sin parche queda exceptuado:
  { "allowlist": [ { "GHSA-...": { "active": true, "expiry": "AAAA-MM-DD", "notes": "#123 severidad=alta motivo" } } ] }

  python plazos.py                      # imprime los --ignore-vuln de las excepciones válidas (pip-audit)
  npm audit --json | python plazos.py --npm   # además falla si un aviso de npm superó su plazo
"""

import json
import re
import sys
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ARCHIVOS = (".github/excepciones-dependencias.json", "audit-ci.jsonc")
PLAZO_DIAS = {"critica": 7, "alta": 30, "media": 90, "baja": 180}
NIVEL = {
    "critical": "critica",
    "high": "alta",
    "moderate": "media",
    "medium": "media",
    "low": "baja",
    "info": "baja",
}
IDENTIFICADOR = re.compile(
    r"GHSA(-[23456789cfghjmpqrvwx]{4}){3}|PYSEC-\d{4}-\d+|CVE-\d{4}-\d+"
)


def consultar(identificador: str) -> tuple[date, str | None]:
    """(publicación, severidad del aviso si la declara) según OSV."""
    with urllib.request.urlopen(
        f"https://api.osv.dev/v1/vulns/{identificador}", timeout=30
    ) as respuesta:
        aviso = json.load(respuesta)
    severidad = str(aviso.get("database_specific", {}).get("severity", "")).lower()
    return date.fromisoformat(aviso["published"][:10]), NIVEL.get(severidad)


def excepciones(
    entradas: list, hoy: date, buscar=consultar
) -> tuple[list[str], list[str]]:
    """(identificadores exceptuados, problemas)."""
    validas, problemas = [], []
    for entrada in entradas:
        identificador, regla = (
            next(iter(entrada.items()))
            if isinstance(entrada, dict)
            else (str(entrada), {})
        )
        notas = str(regla.get("notes", ""))
        severidad = re.search(r"severidad=(critica|alta|media|baja)\b", notas)
        try:
            vence = date.fromisoformat(str(regla.get("expiry", "")))
        except ValueError:
            vence = None
        if not (
            IDENTIFICADOR.fullmatch(identificador)
            and re.search(r"#\d+", notas)
            and severidad
            and vence
        ):
            problemas.append(
                f"excepción {identificador}: falta issue (#N), severidad= o expiry (AAAA-MM-DD)"
            )
            continue
        publicado, del_aviso = buscar(identificador)
        limite = publicado + timedelta(days=PLAZO_DIAS[severidad.group(1)])
        if del_aviso and PLAZO_DIAS[severidad.group(1)] > PLAZO_DIAS[del_aviso]:
            problemas.append(
                f"excepción {identificador}: el aviso es de severidad {del_aviso}"
            )
        elif vence > limite:
            problemas.append(
                f"excepción {identificador}: la fecha límite según la tabla es {limite}"
            )
        elif vence < hoy:
            problemas.append(f"excepción {identificador}: venció el {vence}")
        else:
            validas.append(identificador)
    return validas, problemas


def vencidos(informe: dict, hoy: date, buscar=consultar) -> list[str]:
    """Avisos de `npm audit` publicados hace más que el plazo de su severidad."""
    avisos = {
        via["url"].rsplit("/", 1)[-1]: via
        for paquete in informe["vulnerabilities"].values()
        for via in paquete["via"]
        if isinstance(via, dict)
    }
    problemas = []
    for identificador, via in sorted(avisos.items()):
        if not IDENTIFICADOR.fullmatch(identificador):
            problemas.append(f"aviso no reconocido: {via.get('name')}")
            continue
        dias, plazo = (
            (hoy - buscar(identificador)[0]).days,
            PLAZO_DIAS[NIVEL[via["severity"]]],
        )
        print(
            f"{identificador} {via.get('name')}: {dias} de {plazo} días",
            file=sys.stderr,
        )
        if dias > plazo:
            problemas.append(
                f"{identificador} ({via.get('name')}): {dias} días, el plazo es {plazo}"
            )
    return problemas


def main() -> None:
    archivo = next(Path(a) for a in ARCHIVOS if Path(a).is_file())
    # JSONC: comentarios solo en línea propia
    texto = re.sub(r"(?m)^\s*//.*$", "", archivo.read_text(encoding="utf-8"))
    hoy = date.today()
    validas, problemas = excepciones(json.loads(texto).get("allowlist", []), hoy)
    npm = "--npm" in sys.argv[1:]
    if npm:
        problemas += vencidos(json.load(sys.stdin), hoy)
    for p in problemas:
        print(f"::error::{p}", file=sys.stderr)
    if problemas:
        sys.exit(1)
    if npm:
        print("Plazos de dependencias: en regla.")
    else:
        print(" ".join(f"--ignore-vuln {i}" for i in validas))


if __name__ == "__main__":
    main()
