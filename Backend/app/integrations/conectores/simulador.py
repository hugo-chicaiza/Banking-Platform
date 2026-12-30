"""Simuladores de identidad y SRI, con datos ficticios y casos de error.

Reemplazan solo el transporte: la respuesta pasa por la misma validación que tendrá la del
tercero. El formato de los mensajes es propio del simulador; el de cada proveedor real se
define con su ficha técnica.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from app.core.config.settings import get_settings
from app.integrations.conectores import mensajes
from app.integrations.conectores.contrato import (
    Conector,
    ConectorNoDisponible,
    TiempoAgotado,
)
from app.integrations.conectores.identidad import (
    IDENTIDAD,
    ConsultaIdentidad,
    Identidad,
)
from app.integrations.conectores.proveedor import ConectorProveedor
from app.integrations.conectores.sri import SRI, Autorizacion, ComprobanteFirmado


class Caso(StrEnum):
    EXITO = "EXITO"
    RECHAZO = "RECHAZO"
    TIEMPO_AGOTADO = "TIEMPO_AGOTADO"
    MAL_FORMADA = "MAL_FORMADA"


# Una entidad externa que intenta leer un archivo del servidor: se debe rechazar
_MAL_FORMADA = (
    b'<!DOCTYPE respuesta [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
    b"<respuesta><estado>&x;</estado></respuesta>"
)
# PNG de 1x1: representa la foto sin usar la de una persona
_FOTO = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9"
    "awAAAABJRU5ErkJggg=="
)


def _siempre_exito() -> Caso:
    return Caso.EXITO


@dataclass(frozen=True)
class TransporteSimulado:
    """`caso` se consulta en cada llamada: así el panel (INT-I02.2) podrá cambiarlo."""

    exito: Callable[[dict[str, str]], dict[str, str]]
    rechazo: tuple[str, str]
    caso: Callable[[], Caso]
    simulado: bool = True

    def enviar(self, cuerpo: bytes) -> bytes:
        # Un simulador nunca responde por un tercero real
        if get_settings().app_env == "production":
            raise ConectorNoDisponible
        match self.caso():
            case Caso.EXITO:
                campos = self.exito(mensajes.leer("solicitud", cuerpo))
                return mensajes.escribir("respuesta", {"estado": "ACEPTADA", **campos})
            case Caso.RECHAZO:
                codigo, motivo = self.rechazo
                return mensajes.escribir(
                    "respuesta",
                    {"estado": "RECHAZADA", "codigo": codigo, "motivo": motivo},
                )
            case Caso.TIEMPO_AGOTADO:
                raise TiempoAgotado
            case Caso.MAL_FORMADA:
                return _MAL_FORMADA


def _persona(solicitud: dict[str, str]) -> dict[str, str]:
    return {
        "cedula": solicitud["cedula"],
        "nombres": "PERSONA DE PRUEBA",
        "fecha_nacimiento": "1990-01-15",
        "foto": _FOTO,
    }


def _autorizacion(solicitud: dict[str, str]) -> dict[str, str]:
    return {
        "clave_acceso": solicitud["clave_acceso"],
        "numero": solicitud["clave_acceso"],
        "fecha": datetime.now(UTC).isoformat(),
    }


def identidad_simulada(
    caso: Callable[[], Caso] = _siempre_exito,
) -> Conector[ConsultaIdentidad, Identidad]:
    rechazo = ("CEDULA_NO_ENCONTRADA", "La cédula no consta en el registro simulado.")
    return ConectorProveedor(IDENTIDAD, TransporteSimulado(_persona, rechazo, caso))


def sri_simulado(
    caso: Callable[[], Caso] = _siempre_exito,
) -> Conector[ComprobanteFirmado, Autorizacion]:
    rechazo = ("COMPROBANTE_RECHAZADO", "El SRI simulado rechazó el comprobante.")
    return ConectorProveedor(SRI, TransporteSimulado(_autorizacion, rechazo, caso))
