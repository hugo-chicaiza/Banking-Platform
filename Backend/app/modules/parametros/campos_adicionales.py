"""Validación y proyección de valores para campos configurados por entidad."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import StrictBool, StrictInt, StrictStr

from app.core.api.errors import problema
from app.core.database.entidad import actual

Tipo = Literal["TEXTO", "ENTERO", "DECIMAL", "FECHA", "BOOLEANO"]
Entrada = StrictStr | StrictInt | StrictBool | None
_NUMERO = re.compile(r"-?(?:0|[1-9][0-9]{0,13})(?:\.[0-9]{1,4})?")
_FECHA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def entidad_sesion() -> int:
    entidad = actual()
    if entidad is None:
        raise problema(
            403, "ENTIDAD_NO_RESUELTA", "La sesión no tiene una entidad válida."
        )
    return entidad.id


@dataclass(frozen=True, slots=True)
class Campo:
    clave: str
    tipo: Tipo
    obligatorio: bool
    roles_lectura: frozenset[str]
    roles_escritura: frozenset[str]
    longitud_maxima: int | None = None
    minimo: Decimal | None = None
    maximo: Decimal | None = None

    def visible(self, roles: frozenset[str]) -> bool:
        return not self.roles_lectura.isdisjoint(roles)

    def editable(self, roles: frozenset[str]) -> bool:
        return self.visible(roles) and not self.roles_escritura.isdisjoint(roles)

    def canonico(self, valor: Entrada) -> str | None:
        if valor is None:
            return None
        if self.tipo == "TEXTO":
            if not isinstance(valor, str):
                raise ValueError("tipo")
            texto = valor.strip()
            if len(texto.encode("utf-16-le")) // 2 > (self.longitud_maxima or 1000):
                raise ValueError("longitud")
            if any(ord(c) < 32 or 127 <= ord(c) < 160 for c in texto):
                raise ValueError("control")
            return texto or None
        if self.tipo == "BOOLEANO":
            if type(valor) is not bool:
                raise ValueError("tipo")
            return "true" if valor else "false"
        if self.tipo == "FECHA":
            if not isinstance(valor, str) or _FECHA.fullmatch(valor) is None:
                raise ValueError("fecha")
            return date.fromisoformat(valor).isoformat()
        if type(valor) not in (int, str) or _NUMERO.fullmatch(str(valor)) is None:
            raise ValueError("número")
        numero = Decimal(str(valor))
        if self.tipo == "ENTERO" and ("." in str(valor)):
            raise ValueError("entero")
        if (self.minimo is not None and numero < self.minimo) or (
            self.maximo is not None and numero > self.maximo
        ):
            raise ValueError("límites")
        return format(numero.normalize() if numero else Decimal(0), "f")


def valores_visibles(
    campos: Iterable[Campo], roles: frozenset[str], actuales: Mapping[str, str]
) -> dict[str, str]:
    return {
        campo.clave: actuales[campo.clave]
        for campo in campos
        if campo.visible(roles) and campo.clave in actuales
    }


def validar_guardado(
    campos: Iterable[Campo],
    roles: frozenset[str],
    nuevos: Mapping[str, Entrada],
    actuales: Mapping[str, str],
) -> dict[str, str | None]:
    """Devuelve un delta de claves editables. None elimina un valor opcional."""
    editables = {campo.clave: campo for campo in campos if campo.editable(roles)}
    if nuevos.keys() - editables.keys():
        raise problema(
            422, "CAMPO_NO_HABILITADO", "Hay campos adicionales no permitidos."
        )
    resultado: dict[str, str | None] = {}
    for clave, campo in editables.items():
        try:
            if clave in nuevos:
                resultado[clave] = campo.canonico(nuevos[clave])
        except ValueError:
            raise problema(
                422,
                "VALOR_ADICIONAL_INVALIDO",
                f"El campo {clave} no cumple sus reglas.",
            ) from None
        if campo.obligatorio and not resultado.get(clave, actuales.get(clave)):
            raise problema(
                422, "CAMPO_ADICIONAL_REQUERIDO", f"Completa el campo {clave}."
            )
    return resultado
