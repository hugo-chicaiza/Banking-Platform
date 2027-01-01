"""Contratos de la absorción (PAR-I09.2)."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, StringConstraints

from app.core.api.schemas import CamelModel

Anexo = Literal["CLIENTES", "CUENTAS", "BALANCE"]
Catalogo = Literal["SUBPRODUCTO", "CUENTA_CONTABLE"]
Codigo = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
]


class AbsorcionEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")
    codigo_origen: Annotated[str, StringConstraints(pattern=r"^[A-Z0-9_]{1,20}$")]
    nombre_origen: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)
    ]
    fecha_corte: date


class Absorcion(AbsorcionEntrada):
    id_absorcion: int
    estado: str
    anexos: list[str]


class Equivalencia(CamelModel):
    model_config = ConfigDict(extra="forbid")
    catalogo: Catalogo
    codigo_origen: Codigo
    codigo_destino: Codigo


class Equivalencias(CamelModel):
    model_config = ConfigDict(extra="forbid")
    equivalencias: list[Equivalencia] = Field(max_length=500)


class AnexoCargado(CamelModel):
    anexo: Anexo
    filas: int


class Hallazgo(CamelModel):
    anexo: Anexo
    numero_fila: int
    motivo: str


class SinEquivalencia(CamelModel):
    catalogo: Catalogo
    codigo: str


class Cuadre(CamelModel):
    """Por cuenta contable de la entidad: lo declarado contra lo que suman las cuentas."""

    codigo_cuenta: str
    saldo_balance: Decimal
    saldo_anexo: Decimal | None
    diferencia: Decimal


class Repetido(CamelModel):
    """Fila de clientes que se une a una persona que ya está."""

    numero_fila: int
    numero_anterior: str


class Simulacion(CamelModel):
    clientes: int
    nuevos: int
    unidos: int
    cuentas: int
    total_cuentas: Decimal
    total_deudor: Decimal
    total_acreedor: Decimal
    cuadre: list[Cuadre]
    sin_equivalencia: list[SinEquivalencia]
    hallazgos: list[Hallazgo]
    repetidos: list[Repetido]
    puede_confirmar: bool


class Preparacion(CamelModel):
    """Lo creado en esta llamada y lo que aún falta."""

    clientes: int
    cuentas: int
    pendientes: int


class CorteSolicitado(CamelModel):
    id_solicitud: int


Filas = list[dict[str, Any]]
