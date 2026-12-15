"""Transporte y decodificación acotada del formato entrante simulado."""

import csv
import re
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from decimal import Decimal
from io import StringIO

from fastapi import Request
from python_multipart.exceptions import MultipartParseError
from sqlalchemy import Connection
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from app.core.api.errors import problema
from app.modules.interbancarias.configuracion import incompleta
from app.modules.parametros.general import valor

FORMATO = "TIB-REC-SIM-1"
COLUMNAS = ("cuenta_destino", "monto", "ordenante", "referencia")
MAX_BYTES = 1048576
MAX_LINEAS = 5000
ENVOLTURA = 16384
CUENTA = re.compile(r"[0-9]{5,20}")
MONTO = re.compile(r"(?:0|[1-9][0-9]{0,15})\.[0-9]{2}")
REFERENCIA = re.compile(r"[A-Za-z0-9_.:/-]{1,80}")


@dataclass(frozen=True)
class Linea:
    cuenta: str
    monto: Decimal
    ordenante: str
    referencia: str


def limites(conn: Connection, fecha, agencia: str) -> tuple[int, int]:
    bytes_ = valor(conn, "TIB_ARCHIVO_MAX_BYTES", fecha, agencia)
    lineas = valor(conn, "TIB_ARCHIVO_MAX_LINEAS", fecha, agencia)
    if (
        type(bytes_) is not int
        or type(lineas) is not int
        or not (1 <= bytes_ <= MAX_BYTES and 1 <= lineas <= MAX_LINEAS)
    ):
        raise incompleta()
    return bytes_, lineas


def demasiado_grande():
    return problema(
        413, "ARCHIVO_RECIBIDO_EXCESIVO", "La carga supera el límite permitido."
    )


def invalido(numero: int | None = None):
    detalle = (
        f"Revise el formato del registro {numero}."
        if numero
        else "Se requiere un CSV válido."
    )
    return problema(422, "ARCHIVO_RECIBIDO_INVALIDO", detalle)


class _Exceso(MultiPartException):
    pass


class _Multipart(MultiPartParser):
    spool_max_size = MAX_BYTES + ENVOLTURA

    def __init__(self, request: Request, limite: int):
        super().__init__(
            request.headers,
            _flujo(request, limite + ENVOLTURA),
            max_files=1,
            max_fields=0,
        )
        self.limite = limite
        self.leidos = 0
        self.completo = False

    def on_headers_finished(self) -> None:
        super().on_headers_finished()
        archivo = self._current_part.file
        if (
            archivo is None
            or self._current_part.field_name != "archivo"
            or not (
                (archivo.filename or "").lower().endswith(".csv")
                and (archivo.content_type or "").split(";", 1)[0].strip().lower()
                == "text/csv"
            )
        ):
            raise MultiPartException("Formato de archivo inválido")

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        self.leidos += end - start
        if self.leidos > self.limite:
            raise _Exceso("Archivo demasiado grande")
        super().on_part_data(data, start, end)

    def on_end(self) -> None:
        self.completo = True
        super().on_end()


async def _flujo(request: Request, maximo: int) -> AsyncGenerator[bytes, None]:
    leidos = 0
    try:
        async for fragmento in request.stream():
            leidos += len(fragmento)
            if leidos > maximo:
                raise _Exceso("Cuerpo demasiado grande")
            yield fragmento
    except ClientDisconnect as error:
        raise MultiPartException("Carga interrumpida") from error


async def recibir(request: Request, maximo: int) -> bytes:
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "multipart/form-data"
    ):
        raise invalido()
    longitud = request.headers.get("content-length")
    if longitud is not None:
        if not longitud.isascii() or not longitud.isdecimal():
            raise invalido()
        if len(longitud) > 10 or int(longitud) > maximo + ENVOLTURA:
            raise demasiado_grande()
    parser = _Multipart(request, maximo)
    try:
        formulario = await parser.parse()
    except _Exceso:
        raise demasiado_grande() from None
    except (MultiPartException, MultipartParseError):
        raise invalido() from None
    try:
        archivo = formulario.get("archivo")
        if not parser.completo or not isinstance(archivo, UploadFile):
            raise invalido()
        contenido = await archivo.read(maximo + 1)
        if len(contenido) > maximo:
            raise demasiado_grande()
        return contenido
    finally:
        await formulario.close()


def analizar(contenido: bytes, max_bytes: int, max_lineas: int) -> list[Linea]:
    if len(contenido) > max_bytes:
        raise demasiado_grande()
    try:
        lector = csv.reader(
            StringIO(contenido.decode("utf-8-sig"), newline=""), strict=True
        )
        if tuple(next(lector, ())) != COLUMNAS:
            raise invalido()
        lineas = []
        for numero, fila in enumerate(lector, 1):
            if numero > max_lineas:
                raise demasiado_grande()
            if len(fila) != len(COLUMNAS):
                raise invalido(numero)
            cuenta, monto, ordenante, referencia = fila
            if not (
                CUENTA.fullmatch(cuenta)
                and MONTO.fullmatch(monto)
                and Decimal(monto) > 0
                and REFERENCIA.fullmatch(referencia)
                and ordenante.strip()
                and ordenante.isprintable()
                and len(ordenante.encode("utf-16-le")) <= 300
            ):
                raise invalido(numero)
            lineas.append(Linea(cuenta, Decimal(monto), ordenante, referencia.upper()))
    except (UnicodeError, csv.Error):
        raise invalido() from None
    if not lineas or sum(l.monto for l in lineas) >= Decimal(10000000000000000):
        raise invalido()
    return lineas


def generar_individual(
    cuenta: str, monto: Decimal, ordenante: str, referencia: str
) -> bytes:
    salida = StringIO(newline="")
    csv.writer(salida).writerows(
        (COLUMNAS, (cuenta, f"{monto:.2f}", ordenante, referencia.upper()))
    )
    return salida.getvalue().encode("utf-8")
