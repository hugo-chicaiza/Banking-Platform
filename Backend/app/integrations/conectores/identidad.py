"""Consulta de identidad de una persona por su cédula."""

from datetime import date
from typing import Annotated, Self

from pydantic import Base64Bytes, Field, model_validator

from app.integrations.conectores.proveedor import Mensaje, Operacion

Cedula = Annotated[str, Field(pattern=r"^[0-9]{10}$", repr=False)]


class ConsultaIdentidad(Mensaje):
    cedula: Cedula


class Identidad(Mensaje):
    cedula: Cedula
    nombres: Annotated[str, Field(min_length=1, max_length=200, repr=False)]
    fecha_nacimiento: Annotated[date, Field(repr=False)]
    fecha_defuncion: Annotated[date | None, Field(repr=False)] = None
    foto: Annotated[Base64Bytes | None, Field(repr=False)] = None

    @model_validator(mode="after")
    def _fechas_coherentes(self) -> Self:
        if self.fecha_defuncion and self.fecha_defuncion < self.fecha_nacimiento:
            raise ValueError("La defunción no puede ser anterior al nacimiento.")
        return self


IDENTIDAD: Operacion[ConsultaIdentidad, Identidad] = Operacion(
    codigo="IDENTIDAD",
    codificar=lambda solicitud: {"cedula": solicitud.cedula},
    respuesta=Identidad,
    corresponde=lambda solicitud, datos: solicitud.cedula == datos.cedula,
)
