"""Esquemas del historial de avisos (NOT-I01)."""

from dataclasses import dataclass
from datetime import date, datetime

from app.core.api.schemas import CamelModel, Money
from app.modules.notificaciones.modelos import (
    Canal,
    Categoria,
    EstadoEnvio,
    ResultadoIntento,
)


@dataclass(frozen=True)
class FiltrosEnvios:
    desde: date
    hasta: date
    id_cliente: int | None = None
    evento: str | None = None
    canal: Canal | None = None
    estado: EstadoEnvio | None = None


class EnvioItem(CamelModel):
    id_envio: int
    evento: str
    categoria: Categoria
    estado: EstadoEnvio
    motivo_no_envio: str | None
    id_cliente: int | None
    cliente: str | None
    id_usuario: int | None
    creado_utc: datetime
    fin_utc: datetime | None


class PageEnvios(CamelModel):
    items: list[EnvioItem]
    page: int
    page_size: int
    total: int


class IntentoItem(CamelModel):
    canal: Canal
    proveedor: str
    numero: int
    destino: str  # siempre enmascarado
    resultado: ResultadoIntento
    detalle: str | None
    inicio_utc: datetime
    fin_utc: datetime | None


class AplazamientoItem(CamelModel):
    """Por qué el aviso no salió en su momento y hasta cuándo esperó."""

    motivo: str
    registrado_utc: datetime
    hasta_utc: datetime


class ContenidoCanal(CamelModel):
    """Lo que salió por un canal y la versión de la plantilla que lo produjo."""

    canal: Canal
    asunto: str
    texto: str
    version: int


class EnvioDetalle(EnvioItem):
    remitente: str
    asunto: str
    texto: str
    version_plantilla: str | None
    vias_minimas: int
    proximo_utc: datetime | None
    monto: Money | None
    # Por qué algún canal usó el texto del sistema y no una plantilla
    motivo_sin_plantilla: str | None
    # Los canales que no aparecen aquí usan `asunto` y `texto`
    contenidos: list[ContenidoCanal]
    intentos: list[IntentoItem]
    aplazamientos: list[AplazamientoItem]
