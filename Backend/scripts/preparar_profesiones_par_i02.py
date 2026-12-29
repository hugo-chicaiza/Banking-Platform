"""Prepara el corte histórico CES del 25-02-2026 para revisión en QA."""

import argparse
import csv
import hashlib
import io
import itertools
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path

from pypdf import PageObject, PdfReader

FUENTE = "https://gaceta.ces.gob.ec/inicio.html?id_documento=254900"
COPIA = (
    "https://www.espoch.edu.ec/wp-content/uploads/2026/04/"
    "nomenclatura_-_febrero_2026.pdf"
)
SHA256 = "e65b1fac5f57d2356226e825cb8d59ef51c3673d1a916639d2c35614596e26a8"
CORTES = {
    (1, 0): "GRADO",
    (11, 1): "TECNICO",
    (28, 1): "TEC-UNIV",
    (35, 1): "ESP-TEC",
    (38, 1): "ESP",
    (49, 1): "ESP-SALUD",
    (55, 0): "MAE-TEC",
    (59, 1): "MAE",
    (130, 1): "DOC",
}
PATRONES_CAMPOS = (r"[0-9]{2}", r"[0-9]{1,2}", r"[0-9]{1,2}", r"[A-Z]{1,3}")
NO_TITULACIONES = {"crear titulación", "crear programa"}
TOTAL_TITULACIONES = 3269


@dataclass(frozen=True)
class Titulo:
    pagina: int
    nivel: str
    codigo: str
    nombre: str


@dataclass(frozen=True)
class Tabla:
    columnas: list[tuple[float, float]]
    lineas: dict[float, set[tuple[float, float]]]
    textos: list[tuple[float, float, str]]
    arriba: float
    abajo: float

    def bordes(self, columna: int) -> list[float]:
        izquierda, derecha = self.columnas[columna]
        centro = (izquierda + derecha) / 2
        return sorted(
            (
                ordenada
                for ordenada, segmentos in self.lineas.items()
                if self.abajo < ordenada <= self.arriba
                and any(a <= centro <= b for a, b in segmentos)
            ),
            reverse=True,
        )

    def celda(self, columna: int, arriba: float, abajo: float) -> str:
        izquierda, derecha = self.columnas[columna]
        partes = sorted(
            (
                (x, y, valor)
                for x, y, valor in self.textos
                if izquierda <= x < derecha and abajo < y < arriba
            ),
            key=lambda parte: (-parte[1], parte[0]),
        )
        return " ".join(" ".join(valor for _, _, valor in partes).split())


def tablas_de_pagina(pagina: PageObject) -> list[Tabla]:
    textos: list[tuple[float, float, str]] = []
    lineas: dict[float, set[tuple[float, float]]] = defaultdict(set)

    def dibujar(op, argumentos, _matriz, _texto):
        if op == b"re":
            x, y, ancho, alto = map(float, argumentos)
            if 25 <= x <= 480 and 45 < y < 751 and ancho >= 8 and 0.25 <= alto <= 1.25:
                lineas[round(y, 2)].add((round(x, 2), round(x + ancho, 2)))

    def leer(valor, _matriz, posicion, _fuente, _tamano):
        if valor.strip():
            textos.append(
                (round(float(posicion[4]), 2), round(float(posicion[5]), 2), valor)
            )

    pagina.extract_text(visitor_operand_before=dibujar, visitor_text=leer)
    cabeceras = sorted(
        (y for _, y, texto in textos if texto.strip() == "CAMPO AMPLIO"), reverse=True
    )
    tablas = []
    for indice, cabecera in enumerate(cabeceras):
        candidatos = [
            y
            for y, segmentos in lineas.items()
            if cabecera - 17 < y < cabecera and len(segmentos) == 10
        ]
        if not candidatos:
            raise ValueError("La tabla no tiene las diez columnas esperadas.")
        arriba = max(candidatos)
        abajo = cabeceras[indice + 1] + 12 if indice + 1 < len(cabeceras) else 46
        tablas.append(Tabla(sorted(lineas[arriba]), lineas, textos, arriba, abajo))
    return tablas


def leer_titulos(pdf: PdfReader) -> list[Titulo]:
    titulos: list[Titulo] = []
    nivel = ""
    campos = [""] * 4
    for numero, pagina in enumerate(pdf.pages[:133], 1):
        for indice, tabla in enumerate(tablas_de_pagina(pagina)):
            if nuevo_nivel := CORTES.get((numero, indice)):
                nivel = nuevo_nivel
                campos = [""] * 4
            bordes_titulo = tabla.bordes(8)
            bordes_campos = [tabla.bordes(columna) for columna in (0, 2, 4, 6)]
            for fila, (arriba, abajo) in enumerate(itertools.pairwise(bordes_titulo)):
                nombre = tabla.celda(9, arriba, abajo)
                sufijo = "".join(tabla.celda(8, arriba, abajo).split())
                if not (nombre or sufijo):
                    continue
                if not sufijo and fila == 0 and titulos and titulos[-1].nivel == nivel:
                    previo = titulos[-1]
                    titulos[-1] = replace(previo, nombre=f"{previo.nombre} {nombre}")
                    continue
                if numero == 122 and sufijo == "O1j":
                    # En el PDF, la mención 01j de Psicología Clínica comienza con O.
                    sufijo = "01j"
                if not nombre or not re.fullmatch(r"[0-9]{2}[a-z]{0,3}", sufijo):
                    raise ValueError(
                        f"Titulación incompleta o inválida en página {numero}."
                    )
                centro = (arriba + abajo) / 2
                for col, bordes in enumerate(bordes_campos):
                    intervalo = next(
                        (
                            (a, b)
                            for a, b in itertools.pairwise(bordes)
                            if b < centro < a
                        ),
                        None,
                    )
                    if intervalo is None:
                        continue
                    codigo = "".join(tabla.celda(col * 2, *intervalo).split())
                    if codigo:
                        if not re.fullmatch(PATRONES_CAMPOS[col], codigo):
                            raise ValueError(
                                f"Código jerárquico inválido en página {numero}."
                            )
                        campos[col] = codigo
                if not all(campos) or not nivel:
                    raise ValueError(
                        f"Falta la clasificación de un título en página {numero}."
                    )
                if nombre.casefold().rstrip(".") not in NO_TITULACIONES:
                    titulos.append(
                        Titulo(
                            numero, nivel, "-".join([nivel, *campos, sufijo]), nombre
                        )
                    )
    return titulos


def preparar(origen: bytes) -> tuple[bytes, dict[str, object]]:
    if hashlib.sha256(origen).hexdigest() != SHA256:
        raise ValueError(
            "El PDF debe coincidir con el corte CES del 25 de febrero de 2026."
        )
    pdf = PdfReader(io.BytesIO(origen))
    titulos = leer_titulos(pdf)
    codigos = {item.codigo.upper() for item in titulos}
    if len(codigos) != len(titulos) or len(titulos) != TOTAL_TITULACIONES:
        raise ValueError(
            "La extracción contiene códigos duplicados o un total inesperado."
        )

    archivo = io.StringIO(newline="")
    csv_datos = csv.writer(archivo, lineterminator="\n")
    csv_datos.writerow(("Codigo", "Nombre", "Padre"))
    for titulo in titulos:
        csv_datos.writerow((titulo.codigo, titulo.nombre, ""))
    contenido = archivo.getvalue().encode("utf-8")
    return contenido, {
        "fuente": FUENTE,
        "copia_consultada": COPIA,
        "sha256_origen": SHA256,
        "corte_ces": "2026-02-25",
        "ultima_resolucion_incorporada": "RPC-SO-08-No.132-2026",
        "reformas_posteriores": "pendientes de incorporar antes de publicar como vigente",
        "codigos": "prefijo de nivel del importador más los cinco códigos de la fuente",
        "paginas_de_datos": "1-133",
        "paginas_de_reformas_incluidas": "133-135",
        "conteo_por_nivel": dict(Counter(t.nivel for t in titulos)),
        "total": len(titulos),
        "sha256_csv": hashlib.sha256(contenido).hexdigest(),
    }


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pdf", type=Path)
    cli.add_argument("salida", type=Path)
    args = cli.parse_args()
    csv_datos, manifiesto = preparar(args.pdf.read_bytes())
    args.salida.mkdir(parents=True, exist_ok=True)
    nombre = "profesiones-ces-20260225-historico"
    (args.salida / f"{nombre}.csv").write_bytes(csv_datos)
    (args.salida / f"{nombre}.json").write_text(
        json.dumps(manifiesto, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
