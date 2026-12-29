"""Lee el Manual SEPS 36.0 de stdin y devuelve los CSV de PAR-I02 en un ZIP por stdout."""

import csv
import hashlib
import io
import json
import re
import sys
from zipfile import ZIP_DEFLATED, ZipFile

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


def convertir(origen: bytes) -> dict[str, bytes]:
    if hashlib.sha256(origen).hexdigest() != SHA256:
        raise ValueError("El archivo debe coincidir con el Manual Técnico SEPS 36.0.")
    pdf = PdfReader(io.BytesIO(origen))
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
    contenido = {}
    metadatos = {}
    for tabla, filas in tablas.items():
        nombre_archivo = f"seps-{tabla}-36.0-qa.csv"
        salida = io.StringIO(newline="")
        escritor = csv.writer(salida, lineterminator="\n")
        escritor.writerow(("Codigo", "Nombre", "Padre"))
        escritor.writerows((codigo, nombre, "") for codigo, nombre in filas)
        datos = salida.getvalue().encode("utf-8")
        contenido[nombre_archivo] = datos
        metadatos[nombre_archivo] = {
            "catalogo": f"seps-{tabla}",
            "filas": len(filas),
            "sha256": hashlib.sha256(datos).hexdigest(),
        }
    manifiesto = (
        json.dumps(
            {
                "fuente": FUENTE,
                "sha256Fuente": SHA256,
                "version": "36.0",
                "fechaDocumento": "2026-11-30",
                "paginas": [11, 12],
                "archivos": metadatos,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    contenido["seps-tablas-36.0-qa.json"] = manifiesto.encode("utf-8")
    return contenido


if __name__ == "__main__":
    archivos = convertir(sys.stdin.buffer.read(3_000_000))
    paquete = io.BytesIO()
    with ZipFile(paquete, mode="w", compression=ZIP_DEFLATED) as zip_:
        for nombre, datos in archivos.items():
            zip_.writestr(nombre, datos)
    sys.stdout.buffer.write(paquete.getvalue())
