"""Filtros de la consulta de asientos (CON-04) como parámetros de la URL. Los comparten
la consulta y la exportación del libro diario (#455), para que no se separen."""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import Query

from app.core.api.schemas import ValidarDecimal
from app.modules.contabilidad.schemas import INT32_MAX, INT64_MAX

NOMBRES = (
    "fecha",
    "fechaDesde",
    "fechaHasta",
    "origen",
    "idAgencia",
    "estado",
    "idCuentaContable",
    "numeroAsiento",
    "idTransaccion",
    "montoMin",
    "montoMax",
    "idUsuario",
)

FechaDesde = Annotated[
    date | None,
    Query(alias="fechaDesde", description="Desde este día, incluido (YYYY-MM-DD)"),
]
FechaHasta = Annotated[
    date | None,
    Query(alias="fechaHasta", description="Hasta este día, incluido (YYYY-MM-DD)"),
]
Fecha = Annotated[
    str | None,
    Query(
        max_length=10,
        description="Un solo día, YYYY-MM-DD: atajo de fechaDesde = fechaHasta",
    ),
]
Origen = Annotated[str | None, Query(min_length=1, max_length=20)]
IdAgencia = Annotated[str | None, Query(alias="idAgencia", min_length=3, max_length=3)]
Estado = Annotated[str | None, Query(min_length=1, max_length=20)]
IdCuentaContable = Annotated[
    int | None,
    Query(
        alias="idCuentaContable",
        ge=1,
        le=INT32_MAX,
        description="Asientos con al menos una línea en esta cuenta",
    ),
]
NumeroAsiento = Annotated[
    str | None, Query(alias="numeroAsiento", min_length=1, max_length=30)
]
IdTransaccion = Annotated[int | None, Query(alias="idTransaccion", ge=1, le=INT64_MAX)]
MontoMin = Annotated[
    Annotated[Decimal, ValidarDecimal] | None,
    Query(
        alias="montoMin",
        ge=0,
        max_digits=18,
        decimal_places=2,
        description="Sobre totalDebito",
    ),
]
MontoMax = Annotated[
    Annotated[Decimal, ValidarDecimal] | None,
    Query(
        alias="montoMax",
        ge=0,
        max_digits=18,
        decimal_places=2,
        description="Sobre totalDebito",
    ),
]
IdUsuario = Annotated[
    int | None,
    Query(
        alias="idUsuario",
        ge=1,
        le=INT32_MAX,
        description="Usuario que registró el asiento",
    ),
]
