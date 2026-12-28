"""Convierte las tablas 01, 02 y 03 del Manual SEPS 36.0 a CSV de PAR-I02."""

import argparse
import csv
import hashlib
import json
import re
from pathlib import Path

from pypdf import PdfReader

FUENTE = (
    "https://www.seps.gob.ec/wp-content/uploads/"
    "02.-Manual-Tecnico-de-Tablas-de-Informacion_version36.0_30nov2026.pdf"
)
SHA256 = "5c0fb890fe36e33b470f4914410f84efcc129330b693dd84136e4a6c56c9fcc6"


def extraer_filas(
    bloque: str, patron_codigo: str, cantidad: int, *, multilinea: bool = False
) -> list[tuple[str, str]]:
    patron_fila = re.compile(rf"^\s*({patron_codigo}) {{2,}}(\S.*)$")
    filas: dict[str, str] = {}
    codigo = ""
    for linea in bloque.splitlines():
        coincidencia = patron_fila.fullmatch(linea.rstrip())
        if coincidencia:
            codigo, nombre = coincidencia.groups()
            if codigo in filas:
                raise ValueError(f"El código {codigo} se repite en la fuente.")
            filas[codigo] = nombre
        elif multilinea and codigo and linea.strip():
            filas[codigo] += " " + linea.strip()
    if len(filas) != cantidad:
        raise ValueError(
            f"Se esperaban {cantidad} códigos, se encontraron {len(filas)}."
        )
    return [(codigo, " ".join(nombre.split())) for codigo, nombre in filas.items()]


def convertir(origen: Path, destino: Path) -> None:
    if hashlib.sha256(origen.read_bytes()).hexdigest() != SHA256:
        raise ValueError("El archivo debe coincidir con el Manual Técnico SEPS 36.0.")
    pdf = PdfReader(origen)
    pagina_11 = pdf.pages[10].extract_text(extraction_mode="layout")
    pagina_12 = pdf.pages[11].extract_text(extraction_mode="layout")
    t01_final, t02_t03 = pagina_12.split("TABLA 02: TIPO DE IDENTIFICACIÓN", 1)
    t02, t03_final = re.split(
        r"\n[ \t]*5\.3[ \t]+TABLA 03: TIPO DE CUENTA", t02_t03, maxsplit=1
    )
    t03, _ = t03_final.split("TABLA 04: ESTADO DE LA OPERACIÓN", 1)
    tablas = {
        "t01": extraer_filas(
            pagina_11.split("TABLA 01: CÓDIGO DE LA ESTRUCTURA", 1)[1] + t01_final,
            r"[A-Z]{1,2}[0-9]{2}",
            21,
        ),
        "t02": extraer_filas(t02, r"[CRPFX]", 5, multilinea=True),
        "t03": extraer_filas(t03, r"[VOPGR]", 5),
    }
    destino.mkdir(parents=True, exist_ok=True)
    archivos = {}
    for tabla, filas in tablas.items():
        archivo = destino / f"seps-{tabla}-36.0-qa.csv"
        with archivo.open("w", encoding="utf-8", newline="") as salida:
            escritor = csv.writer(salida, lineterminator="\n")
            escritor.writerow(("Codigo", "Nombre", "Padre"))
            escritor.writerows((codigo, nombre, "") for codigo, nombre in filas)
        archivos[archivo.name] = {
            "catalogo": f"seps-{tabla}",
            "filas": len(filas),
            "sha256": hashlib.sha256(archivo.read_bytes()).hexdigest(),
        }
    (destino / "seps-tablas-36.0-qa.json").write_text(
        json.dumps(
            {
                "fuente": FUENTE,
                "sha256Fuente": SHA256,
                "version": "36.0",
                "fechaDocumento": "2026-11-30",
                "paginas": [11, 12],
                "archivos": archivos,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origen", type=Path)
    parser.add_argument("destino", type=Path)
    argumentos = parser.parse_args()
    convertir(argumentos.origen, argumentos.destino)
