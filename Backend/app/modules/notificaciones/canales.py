"""Conectores de cada canal. Hoy son simulados; un proveedor real implementa `Conector`."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, get_args

from app.core.config.settings import get_settings
from app.modules.notificaciones.modelos import Canal

logger = logging.getLogger(__name__)

CANALES: tuple[Canal, ...] = get_args(Canal)


@dataclass(frozen=True)
class Adjunto:
    """Un PDF ya descifrado, solo en memoria."""

    nombre: str
    contenido: bytes


@dataclass(frozen=True)
class Mensaje:
    # La misma en cada reintento del canal: el proveedor descarta el duplicado
    clave: str
    destino: str
    remitente: str
    asunto: str
    texto: str
    adjuntos: tuple[Adjunto, ...] = ()


@dataclass(frozen=True)
class Respuesta:
    entregado: bool
    detalle: str | None = None


class Conector(Protocol):
    @property
    def proveedor(self) -> str: ...

    def enviar(self, mensaje: Mensaje) -> Respuesta: ...


@dataclass(frozen=True)
class Simulador:
    """No sale nada del sistema. `disponible` lo apaga para probar el canal alterno."""

    canal: Canal
    disponible: Callable[[], bool]

    @property
    def proveedor(self) -> str:
        return f"SIMULADOR_{self.canal}"

    def enviar(self, mensaje: Mensaje) -> Respuesta:
        # Un simulador nunca puede dar por entregado un aviso real
        if get_settings().app_env == "production":
            return Respuesta(False, "SIN_PROVEEDOR")
        if not self.disponible():
            return Respuesta(False, "CANAL_NO_DISPONIBLE")
        return Respuesta(True)


def enviar(conector: Conector, mensaje: Mensaje) -> Respuesta:
    """Un fallo del conector es un intento fallido, nunca una excepción del despacho."""
    try:
        return conector.enviar(mensaje)
    except Exception as exc:  # noqa: BLE001 - el proveedor puede fallar de cualquier forma
        # Solo el tipo: el mensaje puede traer el destino o el texto
        logger.warning(
            "notificaciones: fallo del conector proveedor=%s tipo=%s",
            conector.proveedor,
            type(exc).__name__,
        )
        return Respuesta(False, "ERROR_CONECTOR")
