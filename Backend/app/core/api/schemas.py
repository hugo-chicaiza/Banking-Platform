import re
from decimal import Decimal
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    GetJsonSchemaHandler,
    GetPydanticSchema,
    PlainSerializer,
)
from pydantic.alias_generators import to_camel
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, PydanticCustomError, core_schema


class CamelModel(BaseModel):
    """Base de las respuestas: snake_case en Python, camelCase en el JSON (contrato OpenAPI)."""

    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True)


# Decimal en el backend (nunca float para dinero); número en el JSON hacia el FE
Money = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]


class DecimalJSON(float):
    """Número JSON con su representación original para los campos decimales."""

    texto: str

    def __new__(cls, texto: str) -> Self:
        numero = super().__new__(cls, texto)
        numero.texto = texto
        return numero


_DECIMAL_CANONICO = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")


def _decimal_entrada(valor: object) -> Decimal:
    """Importe o tasa en notación decimal, con punto y sin separadores."""
    if isinstance(valor, DecimalJSON):
        valor = valor.texto
    if isinstance(valor, str):
        if len(valor) > 100 or not _DECIMAL_CANONICO.fullmatch(valor):
            raise ValueError("Use un número decimal con punto y sin separadores.")
    elif isinstance(valor, bool) or not isinstance(valor, (int, float, Decimal)):
        raise PydanticCustomError("decimal_type", "Se requiere un número decimal.")
    numero = Decimal(str(valor))
    if not numero.is_finite():
        raise ValueError("Se requiere un número finito.")
    return numero


def _esquema_decimal(
    schema: CoreSchema, handler: GetJsonSchemaHandler
) -> JsonSchemaValue:
    esquema = handler(schema)
    for alternativa in esquema.get("anyOf", [esquema]):
        if alternativa.get("type") == "string":
            alternativa.update(pattern=f"^{_DECIMAL_CANONICO.pattern}$", maxLength=100)
    return esquema


ValidarDecimal = GetPydanticSchema(
    get_pydantic_core_schema=lambda tipo, handler: (
        core_schema.no_info_before_validator_function(_decimal_entrada, handler(tipo))
    ),
    get_pydantic_json_schema=_esquema_decimal,
)
