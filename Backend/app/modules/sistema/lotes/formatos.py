"""Lectura de los archivos de un lote (PAR-I08.2). Un solo analizador: lo que se valida es
lo mismo que se guarda y se aplica (ASVS 1.5.3)."""

import io
import json
import re
import zipfile
from typing import Any
from xml.etree.ElementTree import Element  # nosec B405 - solo el tipo

from defusedxml import ElementTree as XML

from app.core.documentos.analisis import analizar

MAX_BYTES = 2 * 1024 * 1024
MAX_FILAS = 1000  # el lote se aplica dentro de la petición
_MAX_DESCOMPRIMIDO = 20 * 1024 * 1024
_CELDA = re.compile(r"([A-Z]+)\d+")


class ArchivoIlegible(ValueError):
    """El mensaje es fijo y apto para el usuario."""


def _limpio(contenido: bytes) -> None:
    if analizar(contenido, "text/plain").veredicto == "Rechazado":
        raise ArchivoIlegible("El archivo no superó el análisis de seguridad.")


def _sin_repetidas(pares: list[tuple[str, Any]]) -> dict[str, Any]:
    objeto = dict(pares)
    if len(objeto) != len(pares):
        raise ArchivoIlegible("El JSON repite una clave.")
    return objeto


def _json(contenido: bytes) -> list[dict[str, Any]]:
    _limpio(contenido)
    datos = json.loads(contenido.decode("utf-8-sig"), object_pairs_hook=_sin_repetidas)
    if not isinstance(datos, list) or not all(isinstance(f, dict) for f in datos):
        raise ArchivoIlegible("El JSON debe ser una lista de filas.")
    return datos


def _xml(contenido: bytes) -> list[dict[str, Any]]:
    """`<lote><fila><idCliente>1</idCliente></fila></lote>`."""
    _limpio(contenido)
    filas = []
    for fila in XML.fromstring(contenido, forbid_dtd=True):
        nombres = [campo.tag for campo in fila]
        if fila.tag != "fila" or len(set(nombres)) != len(nombres):
            raise ArchivoIlegible(
                "El XML debe ser <lote> con <fila> sin campos repetidos."
            )
        filas.append({campo.tag: (campo.text or "") for campo in fila})
    return filas


def _texto(nodo: Element) -> str:
    return "".join(t.text or "" for t in nodo.iter() if t.tag.endswith("}t"))


def _excel(contenido: bytes) -> list[dict[str, Any]]:
    """Primera hoja de un .xlsx; la primera fila son los nombres de columna."""
    with zipfile.ZipFile(io.BytesIO(contenido)) as libro:
        if sum(i.file_size for i in libro.infolist()) > _MAX_DESCOMPRIMIDO:
            raise ArchivoIlegible("El libro es demasiado grande.")

        def parte(nombre: str) -> Element:
            crudo = libro.read(nombre)
            _limpio(crudo)
            return XML.fromstring(crudo, forbid_dtd=True)

        compartidas = []
        if "xl/sharedStrings.xml" in libro.namelist():
            compartidas = [_texto(n) for n in parte("xl/sharedStrings.xml")]
        hoja = parte("xl/worksheets/sheet1.xml")
    tabla: list[dict[str, str]] = []
    for fila in (n for n in hoja.iter() if n.tag.endswith("}row")):
        celdas: dict[str, str] = {}
        for celda in fila:
            columna = _CELDA.fullmatch(celda.get("r", ""))
            if columna is None:
                raise ArchivoIlegible("El libro tiene celdas sin referencia.")
            valor = next((h.text or "" for h in celda if h.tag.endswith("}v")), "")
            tipo = celda.get("t")
            if tipo == "s":
                valor = compartidas[int(valor)]
            elif tipo == "inlineStr":
                valor = _texto(celda)
            celdas[columna[1]] = valor
        if any(v.strip() for v in celdas.values()):
            tabla.append(celdas)
    if not tabla:
        return []
    cabecera = tabla[0]
    if len(set(cabecera.values())) != len(cabecera):
        raise ArchivoIlegible("El libro repite un nombre de columna.")
    return [
        {nombre: f.get(col, "") for col, nombre in cabecera.items()} for f in tabla[1:]
    ]


_LECTORES = {"JSON": _json, "XML": _xml, "EXCEL": _excel}


def leer(formato: str, contenido: bytes) -> list[dict[str, Any]]:
    if not contenido or len(contenido) > MAX_BYTES:
        raise ArchivoIlegible("El archivo está vacío o supera 2 MB.")
    try:
        filas = _LECTORES[formato](contenido)
    except ArchivoIlegible:
        raise
    except Exception as exc:  # cualquier fallo del analizador es del archivo
        raise ArchivoIlegible(f"El archivo no es un {formato} válido.") from exc
    if not filas or len(filas) > MAX_FILAS:
        raise ArchivoIlegible(f"El archivo debe tener de 1 a {MAX_FILAS} filas.")
    return filas
