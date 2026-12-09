"""Definiciones y registro en código de los reportes (E8-03).

El registro de producción arranca vacío; las historias posteriores (E8-04..E8-08,
E9-17) registran cada reporte al importarse. Toda consulta SQL vive aquí y los
valores del cliente solo viajan como parámetros enlazados.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import Connection

from app.core.database.db import DbName
from app.core.security.auth import Usuario

TipoFiltro = Literal["fecha", "entero", "texto", "opcion"]
TipoColumna = Literal["texto", "numero", "fecha"]
TipoSensible = Literal["documento", "tarjeta"]
FuenteReporte = Callable[[Connection, dict[str, Any], Usuario], list[dict[str, Any]]]

_IDENTIFICADOR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CODIGO_RE = re.compile(r"^[A-Z0-9-]{1,10}$")
_INICIO_SELECT_RE = re.compile(r"^\s*SELECT\b", re.IGNORECASE)
_PALABRAS_PROHIBIDAS_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|EXEC|EXECUTE|INTO|GRANT|REVOKE)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Filtro:
    nombre: str
    etiqueta: str
    tipo: TipoFiltro
    obligatorio: bool = False
    opciones: tuple[str, ...] = ()
    identificador: bool = False


@dataclass(frozen=True)
class Columna:
    clave: str
    titulo: str
    tipo: TipoColumna
    total: bool = False
    sensible: TipoSensible | None = None
    permiso_completo: str | None = None


@dataclass(frozen=True)
class Definicion:
    codigo: str
    base: DbName
    sql: str
    columnas: tuple[Columna, ...]
    filtros: tuple[Filtro, ...]
    orden: tuple[str, ...]
    filtro_desde: str | None = None
    filtro_hasta: str | None = None
    columna_agencia: str | None = None
    fuente: FuenteReporte | None = None
    permiso_exportacion: str | None = None


_REGISTRO: dict[str, Definicion] = {}


def _validar_identificador(nombre: str, contexto: str) -> None:
    if not _IDENTIFICADOR_RE.fullmatch(nombre):
        raise ValueError(f"Identificador SQL inválido en {contexto}: {nombre!r}")


def _validar_sql(sql: str) -> None:
    if not _INICIO_SELECT_RE.match(sql):
        raise ValueError("La consulta del reporte debe iniciar con SELECT.")
    if ";" in sql:
        raise ValueError("La consulta del reporte no puede contener ';'.")
    prohibida = _PALABRAS_PROHIBIDAS_RE.search(sql)
    if prohibida is not None:
        raise ValueError(
            f"La consulta del reporte contiene palabra prohibida: {prohibida.group(0)}"
        )


def registrar(definicion: Definicion) -> Definicion:
    """Registra la definición de un reporte tras validar código, SQL e identificadores."""
    if not _CODIGO_RE.fullmatch(definicion.codigo):
        raise ValueError(f"Código de reporte inválido: {definicion.codigo!r}")
    if definicion.codigo in _REGISTRO:
        raise ValueError(f"El reporte {definicion.codigo!r} ya está registrado.")
    tiene_sql = bool(definicion.sql.strip())
    tiene_fuente = definicion.fuente is not None
    if tiene_sql == tiene_fuente:
        raise ValueError(
            "El reporte debe definir exactamente una fuente: sql o fuente."
        )
    if tiene_sql:
        _validar_sql(definicion.sql)
    if not definicion.columnas:
        raise ValueError("El reporte debe declarar al menos una columna.")
    claves_columnas: set[str] = set()
    for col in definicion.columnas:
        _validar_identificador(col.clave, "columna")
        if col.clave in claves_columnas:
            raise ValueError(f"Columna duplicada: {col.clave!r}")
        claves_columnas.add(col.clave)
    nombres_filtros: set[str] = set()
    for filtro in definicion.filtros:
        _validar_identificador(filtro.nombre, "filtro")
        if filtro.nombre in nombres_filtros:
            raise ValueError(f"Filtro duplicado: {filtro.nombre!r}")
        nombres_filtros.add(filtro.nombre)
    if not definicion.orden:
        raise ValueError("El reporte debe declarar un orden con desempate único.")
    for clave_orden in definicion.orden:
        _validar_identificador(clave_orden, "orden")
        if clave_orden not in claves_columnas:
            raise ValueError(
                f"La columna de orden {clave_orden!r} no está en columnas."
            )
    if definicion.columna_agencia is not None:
        _validar_identificador(definicion.columna_agencia, "columna_agencia")
    if (
        definicion.filtro_desde is not None
        and definicion.filtro_desde not in nombres_filtros
    ):
        raise ValueError(
            f"filtro_desde {definicion.filtro_desde!r} no está declarado en filtros."
        )
    if (
        definicion.filtro_hasta is not None
        and definicion.filtro_hasta not in nombres_filtros
    ):
        raise ValueError(
            f"filtro_hasta {definicion.filtro_hasta!r} no está declarado en filtros."
        )
    _REGISTRO[definicion.codigo] = definicion
    return definicion


def obtener(codigo: str) -> Definicion | None:
    """Devuelve la definición registrada o None si no existe."""
    return _REGISTRO.get(codigo)


def todas() -> tuple[Definicion, ...]:
    """Todas las definiciones registradas."""
    return tuple(_REGISTRO.values())
