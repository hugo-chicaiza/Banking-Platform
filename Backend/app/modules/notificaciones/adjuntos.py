"""Recepción acotada del PDF que acompaña a una plantilla de correo (NOT-I02)."""

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request
from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from app.core.api.errors import problema

# Con qué origen quedan en el almacén; la limpieza de archivos sin uso lo busca
ORIGEN = "notificaciones"
MAX_BYTES = 2 * 1024 * 1024
MAX_ADJUNTOS = 3
# Por persona. Con el máximo de 2 MB, nadie ocupa más de 100 MB al mes
MAX_POR_PERSONA = 50
DIAS_CUOTA = 30
_ENVOLTURA = 16 * 1024

CUERPO_OPENAPI: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["archivo"],
                    "properties": {
                        "archivo": {
                            "type": "string",
                            "format": "binary",
                            "description": (
                                "PDF con extensión .pdf, de 2 MB como máximo. Uno por "
                                f"solicitud y hasta {MAX_ADJUNTOS} por versión."
                            ),
                        }
                    },
                },
                "encoding": {"archivo": {"contentType": "application/pdf"}},
            }
        },
    }
}


@dataclass(frozen=True)
class Archivo:
    nombre: str
    contenido: bytes


class _Exceso(MultiPartException):
    pass


class _Formulario(MultiPartParser):
    # Siempre en memoria: el archivo no toca el disco antes de analizarlo
    spool_max_size = MAX_BYTES + _ENVOLTURA
    completo = False

    def on_end(self) -> None:
        self.completo = True
        super().on_end()


async def _flujo(request: Request) -> AsyncGenerator[bytes, None]:
    total = 0
    try:
        async for fragmento in request.stream():
            total += len(fragmento)
            if total > MAX_BYTES + _ENVOLTURA:
                raise _Exceso("Archivo demasiado grande")
            yield fragmento
    except ClientDisconnect as exc:
        raise MultiPartException("Carga interrumpida") from exc


def _invalido() -> HTTPException:
    return problema(422, "CARGA_INVALIDA", "Seleccione un archivo PDF válido.")


def _grande() -> HTTPException:
    return problema(413, "ARCHIVO_MUY_GRANDE", "El archivo supera el máximo de 2 MB.")


async def recibir(request: Request) -> Archivo:
    tipo = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if tipo != "multipart/form-data":
        raise _invalido()
    parser = _Formulario(request.headers, _flujo(request), max_files=1, max_fields=0)
    try:
        formulario = await parser.parse()
    except _Exceso:
        raise _grande() from None
    except (MultiPartException, MultipartParseError):
        raise _invalido() from None
    try:
        archivo = formulario.get("archivo")
        if not parser.completo or not isinstance(archivo, UploadFile):
            raise _invalido()
        contenido = await archivo.read(MAX_BYTES + 1)
        if len(contenido) > MAX_BYTES:
            raise _grande()
        nombre = (archivo.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
        nombre = "".join(c for c in nombre if c.isprintable()).strip()
        base, _, extension = nombre.rpartition(".")
        if not contenido or not base.strip() or extension.lower() != "pdf":
            raise _invalido()
        return Archivo(f"{base[:71]}.{extension}", contenido)
    finally:
        await formulario.close()
