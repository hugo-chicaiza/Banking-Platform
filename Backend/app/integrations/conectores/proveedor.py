"""Conector completo: arma el mensaje, lo envía por un transporte y valida la respuesta."""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.database import entidad
from app.core.trazabilidad import en_traza_vigente, log_evento
from app.integrations.conectores import mensajes
from app.integrations.conectores.contrato import (
    Aceptada,
    ErrorConector,
    Rechazada,
    RespuestaMalFormada,
)

logger = logging.getLogger(__name__)


class Mensaje(BaseModel):
    """Los errores de Pydantic no repiten el valor recibido: puede ser un dato personal."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class _Rechazo(Mensaje):
    codigo: Annotated[str, Field(pattern=r"^[A-Z0-9_]{1,40}$")]
    motivo: Annotated[str, Field(min_length=1, max_length=300)]


class Transporte(Protocol):
    """Lo único que cambia entre el simulador y el tercero real."""

    @property
    def simulado(self) -> bool: ...

    def enviar(self, cuerpo: bytes) -> bytes: ...


@dataclass(frozen=True)
class Operacion[S, R: BaseModel]:
    """Qué se envía a un tercero y qué se acepta como respuesta."""

    codigo: str
    codificar: Callable[[S], dict[str, str]]
    respuesta: type[R]
    # La respuesta debe ser de lo que se pidió, no de otra persona o comprobante
    corresponde: Callable[[S, R], bool]


@dataclass(frozen=True)
class ConectorProveedor[S, R: BaseModel]:
    operacion: Operacion[S, R]
    transporte: Transporte = field(repr=False)

    @property
    def codigo(self) -> str:
        return self.operacion.codigo

    def ejecutar(self, solicitud: S) -> Aceptada[R] | Rechazada:
        # Conserva el traceId de la petición; en una tarea sin petición abre uno
        with en_traza_vigente():
            inicio = time.monotonic()
            resultado = "ERROR_INTERNO"
            try:
                respuesta = self._consultar(solicitud, inicio)
                resultado = (
                    "RECHAZADA" if isinstance(respuesta, Rechazada) else "ACEPTADA"
                )
                return respuesta
            except ErrorConector as exc:
                resultado = exc.codigo
                raise
            finally:
                actual = entidad.actual()
                respondio = resultado in ("ACEPTADA", "RECHAZADA")
                # Sin solicitud, respuesta ni motivo: pueden traer datos personales
                log_evento(
                    logger,
                    "INT_CONECTOR_LLAMADA",
                    nivel=logging.INFO if respondio else logging.WARNING,
                    conector=self.codigo,
                    entidad=actual.id if actual else None,
                    simulado=self.transporte.simulado,
                    resultado=resultado,
                    ms=_ms(inicio),
                )

    def _consultar(self, solicitud: S, inicio: float) -> Aceptada[R] | Rechazada:
        cuerpo = mensajes.escribir("solicitud", self.operacion.codificar(solicitud))
        campos = mensajes.leer("respuesta", self.transporte.enviar(cuerpo))
        return self._interpretar(solicitud, campos, inicio)

    def _interpretar(
        self, solicitud: S, campos: dict[str, Any], inicio: float
    ) -> Aceptada[R] | Rechazada:
        estado = campos.pop("estado", None)
        simulado = self.transporte.simulado
        try:
            if estado == "RECHAZADA":
                rechazo = _Rechazo.model_validate(campos)
                return Rechazada(rechazo.codigo, rechazo.motivo, simulado, _ms(inicio))
            if estado == "ACEPTADA":
                datos = self.operacion.respuesta.model_validate(campos)
                if self.operacion.corresponde(solicitud, datos):
                    return Aceptada(datos, simulado, _ms(inicio))
        except ValidationError:
            raise RespuestaMalFormada from None
        raise RespuestaMalFormada


def _ms(inicio: float) -> int:
    return int((time.monotonic() - inicio) * 1000)
