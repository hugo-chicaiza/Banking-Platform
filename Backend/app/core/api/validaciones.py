"""Forma de los nombres y correos que se ingresan o cambian (mismas reglas que el frontend).

Los datos guardados no se validan con esto: al releer contenido congelado se pasa
`context=ALMACENADO`, y en las ediciones se revisa solo lo que cambia.
"""

import re
import unicodedata
from collections.abc import Callable, Mapping
from typing import Any, LiteralString

from pydantic import AfterValidator, ValidationInfo
from pydantic_core import PydanticCustomError

from app.core.api.errors import problema

ALMACENADO = {"almacenado": True}

MENSAJE_CORREO = "Escribe un correo válido, por ejemplo nombre@example.com."
MENSAJE_NOMBRE = (
    "Escribe al menos 2 letras; solo letras, espacios, apóstrofo, guion y punto."
)
MENSAJE_RAZON_SOCIAL = "Escribe al menos 2 letras o números."

# Lo que puede separar o acompañar a las letras de un nombre
_PUNTUACION = " '’‘ʼ´.-\u00a0"
_LOCAL = r"""[^\s@.()<>\[\]\\,;:"*]+"""
_CORREO = re.compile(
    rf"(?=[^@]{{2}}){_LOCAL}(?:\.{_LOCAL})*"
    r"@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}"
)


def _invisible(valor: str) -> bool:
    """Caracteres de control o de formato: no se ven y no van en un nombre ni en un correo."""
    return any(unicodedata.category(c) in ("Cc", "Cf") for c in valor)


def es_correo(valor: str) -> bool:
    return not _invisible(valor) and _CORREO.fullmatch(valor) is not None


def es_nombre(valor: str) -> bool:
    """Letras de cualquier alfabeto (con sus marcas), espacios, apóstrofos, guion y punto."""
    valor = unicodedata.normalize("NFC", valor)
    categorias = [unicodedata.category(c)[0] for c in valor if c not in _PUNTUACION]
    return set(categorias) <= {"L", "M"} and categorias.count("L") >= 2


def es_representante(valor: str) -> bool:
    """Como un nombre, pero admite la coma de «apellidos, nombres» o de un título."""
    return es_nombre(valor.replace(",", " "))


def es_razon_social(valor: str) -> bool:
    return not _invisible(valor) and sum(c.isalnum() for c in valor) >= 2


def _regla(
    cumple: Callable[[str], bool], tipo: LiteralString, mensaje: LiteralString
) -> AfterValidator:
    def validar(valor: str, info: ValidationInfo) -> str:
        if not (info.context or {}).get("almacenado") and not cumple(valor):
            raise PydanticCustomError(tipo, mensaje)
        return valor

    return AfterValidator(validar)


CORREO = _regla(es_correo, "correo_invalido", MENSAJE_CORREO)
NOMBRE = _regla(es_nombre, "nombre_invalido", MENSAJE_NOMBRE)
RAZON_SOCIAL = _regla(es_razon_social, "razon_social_invalida", MENSAJE_RAZON_SOCIAL)
REPRESENTANTE = _regla(es_representante, "nombre_invalido", MENSAJE_NOMBRE)
# El correo y el nombre comercial de la entidad pueden quedar vacíos
CORREO_OPCIONAL = _regla(
    lambda v: not v or es_correo(v), "correo_invalido", MENSAJE_CORREO
)
RAZON_SOCIAL_OPCIONAL = _regla(
    lambda v: not v or es_razon_social(v),
    "razon_social_invalida",
    MENSAJE_RAZON_SOCIAL,
)

_ETIQUETAS = {
    "nombres": "Nombres",
    "apellidos": "Apellidos",
    "razon_social": "Razón social",
    "nombre_comercial": "Nombre comercial",
    "nombre": "Nombre",
    "representante_legal": "Representante legal",
    "email": "Correo",
}

DE_CORREO = (es_correo, MENSAJE_CORREO)
DE_NOMBRE = (es_nombre, MENSAJE_NOMBRE)
DE_RAZON_SOCIAL = (es_razon_social, MENSAJE_RAZON_SOCIAL)
DE_REPRESENTANTE = (es_representante, MENSAJE_NOMBRE)


def exigir(
    cambios: Mapping[str, Any], **reglas: tuple[Callable[[str], bool], str]
) -> None:
    """Para las ediciones: recibe solo lo que cambia. Vaciar un campo no es su asunto."""
    for campo, (cumple, mensaje) in reglas.items():
        valor = cambios.get(campo)
        if valor and not cumple(valor):
            raise problema(
                422, "DATOS_INVALIDOS", f"{_ETIQUETAS.get(campo, campo)}: {mensaje}"
            )
