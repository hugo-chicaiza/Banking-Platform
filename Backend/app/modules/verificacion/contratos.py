"""Contrato común de la verificación pública de documentos."""

from datetime import date

from pydantic import ConfigDict, Field

from app.core.api.schemas import CamelModel


class Campo(CamelModel):
    codigo: str
    etiqueta: str
    valor: str


class Contenido(CamelModel):
    """Lo que publica cada tipo de documento. El tipo decide sus `campos`: solo los
    necesarios para validarlo, con los datos personales ya enmascarados."""

    nombre: str
    fecha: date
    estado: str
    valido: bool
    campos: list[Campo]


class DocumentoVerificado(Contenido):
    tipo: str
    entidad: str


class VerificarDocumento(CamelModel):
    model_config = ConfigDict(extra="forbid")
    codigo: str = Field(max_length=200)
