"""Autorización de un comprobante electrónico ya firmado ante el SRI."""

from base64 import b64encode
from typing import Annotated

from pydantic import AwareDatetime, Field

from app.integrations.conectores.proveedor import Mensaje, Operacion

ClaveAcceso = Annotated[str, Field(pattern=r"^[0-9]{49}$")]


class ComprobanteFirmado(Mensaje):
    clave_acceso: ClaveAcceso
    xml: Annotated[bytes, Field(min_length=1, max_length=512_000, repr=False)]


class Autorizacion(Mensaje):
    clave_acceso: ClaveAcceso
    numero: Annotated[str, Field(pattern=r"^[0-9]{1,49}$")]
    fecha: AwareDatetime


SRI: Operacion[ComprobanteFirmado, Autorizacion] = Operacion(
    codigo="SRI",
    codificar=lambda solicitud: {
        "clave_acceso": solicitud.clave_acceso,
        "xml": b64encode(solicitud.xml).decode(),
    },
    respuesta=Autorizacion,
    corresponde=lambda solicitud, datos: solicitud.clave_acceso == datos.clave_acceso,
)
