"""Minimización de números de cuenta en las salidas del servidor."""

from typing import Annotated

from pydantic import PlainSerializer


def enmascarar_cuenta(numero: str) -> str:
    valor = numero.strip()
    if len(valor) <= 4 or not valor[-4:].isascii() or not valor[-4:].isdigit():
        return "*" * max(4, len(valor))
    return "*" * (len(valor) - 4) + valor[-4:]


NumeroProtegido = Annotated[str, PlainSerializer(enmascarar_cuenta, when_used="json")]
