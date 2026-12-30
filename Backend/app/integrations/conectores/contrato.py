"""Interfaz común de los conectores: quien los usa solo depende de este archivo.

Un rechazo del tercero es una respuesta válida (`Rechazada`). Si no hubo respuesta o no se
puede confiar en ella, se lanza un `ErrorConector`: nunca se devuelve una aceptación dudosa.
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Aceptada[R]:
    datos: R
    # Un dato ficticio no se puede guardar ni mostrar como oficial
    simulado: bool
    duracion_ms: int


@dataclass(frozen=True)
class Rechazada:
    codigo: str
    # Texto del tercero: puede traer datos personales, no va a los registros
    motivo: str
    simulado: bool
    duracion_ms: int


class ErrorConector(Exception):
    """Base de los fallos técnicos. El mensaje nunca lleva datos de la solicitud."""

    codigo = "ERROR_CONECTOR"


class DestinoNoPermitido(ErrorConector):
    """El destino no está en la lista permitida o es una red interna. No se conectó."""

    codigo = "DESTINO_NO_PERMITIDO"


class ConectorNoDisponible(ErrorConector):
    """El tercero no atiende o no hay proveedor configurado."""

    codigo = "CONECTOR_NO_DISPONIBLE"


class TiempoAgotado(ErrorConector):
    """Venció el plazo. El tercero pudo procesar la solicitud: no darla por rechazada."""

    codigo = "TIEMPO_AGOTADO"


class RespuestaMalFormada(ErrorConector):
    """La respuesta no se puede leer o no corresponde a lo que se pidió."""

    codigo = "RESPUESTA_MAL_FORMADA"


class Conector[S, R](Protocol):
    @property
    def codigo(self) -> str: ...

    def ejecutar(self, solicitud: S) -> Aceptada[R] | Rechazada: ...
