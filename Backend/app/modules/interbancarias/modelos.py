"""Identidad inmutable de una operación interbancaria y sus trabajos."""

from dataclasses import dataclass
from datetime import date
from typing import Any, Literal
from uuid import UUID

from app.modules.aprobaciones.congelacion import congelar
from app.modules.aprobaciones.registro import Objetivo

TipoTrabajo = Literal["Publicar", "Cancelar", "Observar", "Reintegrar"]


@dataclass(frozen=True)
class Intencion:
    organizacion: str
    agencia: str
    correlacion: UUID
    operacion: str
    tipo_objetivo: str
    id_objetivo: str
    actor: str
    fecha: date
    contenido: dict[str, Any]
    obligacion: bool

    @property
    def objetivo(self) -> Objetivo:
        return Objetivo(self.tipo_objetivo, self.id_objetivo, self.agencia)

    def parametros(self) -> dict[str, Any]:
        contenido = congelar(self.contenido)
        identidad = congelar(
            {
                "org": self.organizacion,
                "agencia": self.agencia,
                "operacion": self.operacion,
                "tipo_objetivo": self.tipo_objetivo,
                "objetivo": self.id_objetivo,
                "actor": self.actor,
                "fecha": self.fecha.isoformat(),
                "contenido": contenido.huella.hex(),
                "obligacion": self.obligacion,
            }
        )
        return {
            "org": self.organizacion,
            "agencia": self.agencia,
            "correlacion": str(self.correlacion),
            "operacion": self.operacion,
            "tipo_objetivo": self.tipo_objetivo,
            "objetivo": self.id_objetivo,
            "actor": self.actor,
            "fecha": self.fecha,
            "contenido": contenido.texto,
            "huella": identidad.huella,
            "obligacion": self.obligacion,
        }
