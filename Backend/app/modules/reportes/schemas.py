"""Esquemas Pydantic del motor de reportes (E8-03)."""

from datetime import datetime
from typing import Annotated, Any

from pydantic import ConfigDict, Field

from app.core.api.schemas import CamelModel, Money
from app.modules.reportes.definicion import TipoColumna, TipoFiltro


class _EntradaModel(CamelModel):
    model_config = ConfigDict(extra="forbid")


class FiltroCatalogo(CamelModel):
    nombre: str
    etiqueta: str
    tipo: TipoFiltro
    obligatorio: bool
    opciones: list[str]


class ColumnaCatalogo(CamelModel):
    clave: str
    titulo: str
    tipo: TipoColumna
    total: bool


class ReporteCatalogo(CamelModel):
    codigo: str
    nombre: str
    modulo: str
    filtros: list[FiltroCatalogo]
    columnas: list[ColumnaCatalogo]
    formatos: list[str]
    rango_maximo_dias: int


class EntradaVista(_EntradaModel):
    filtros: dict[str, Any] = Field(default_factory=dict)
    page: Annotated[int, Field(ge=1)] = 1
    page_size: Annotated[int, Field(ge=1, le=100)] = 25


class VistaReporte(CamelModel):
    items: list[dict[str, Any]]
    totales: dict[str, Money]
    total: int
    page: int
    page_size: int


class EntradaExportacion(_EntradaModel):
    filtros: dict[str, Any] = Field(default_factory=dict)


class EjecucionItem(CamelModel):
    id_ejecucion: int
    codigo: str
    usuario_id: int
    id_agencia: str | None = None
    fecha_utc: datetime
    filtros: str
    filas: int
    formato: str
    duracion_ms: int
    resultado: str
    id_correlacion: str | None = None


class PageEjecuciones(CamelModel):
    items: list[EjecucionItem]
    total: int
    page: int
    page_size: int
