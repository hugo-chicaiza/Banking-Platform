"""Lectura y escritura del XML que se intercambia con los terceros."""

from html import escape

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as XmlSeguro

from app.integrations.conectores.contrato import RespuestaMalFormada


def escribir(raiz: str, campos: dict[str, str]) -> bytes:
    cuerpo = "".join(
        f"<{nombre}>{escape(valor)}</{nombre}>" for nombre, valor in campos.items()
    )
    return f"<{raiz}>{cuerpo}</{raiz}>".encode()


def leer(raiz: str, contenido: bytes) -> dict[str, str]:
    """Un solo nivel de campos de texto; todo lo demás se rechaza.

    Sin DTD no hay entidades propias, ni externas ni de expansión.
    """
    try:
        documento = XmlSeguro.fromstring(contenido, forbid_dtd=True)
    except (XmlSeguro.ParseError, DefusedXmlException, ValueError, LookupError):
        # Sin la causa: puede citar el contenido recibido
        raise RespuestaMalFormada from None
    campos: dict[str, str] = {}
    if documento.tag != raiz or documento.attrib:
        raise RespuestaMalFormada
    for hijo in documento:
        if len(hijo) or hijo.attrib or hijo.tag in campos:
            raise RespuestaMalFormada
        campos[hijo.tag] = hijo.text or ""
    return campos
