"""E10-03: abastecimiento y descarga de gavetas con doble custodia (ATM-14, ampliado)."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints, model_validator

from app.core.api.schemas import CamelModel, Money

INT32_MAX = 2147483647
TipoEfectivo = Literal["Abastecimiento", "Descarga"]
EstadoSolicitud = Literal["Pendiente", "Confirmada", "Rechazada"]


class _Entrada(CamelModel):
    model_config = ConfigDict(extra="forbid", validate_by_name=False)


class PiezasGaveta(_Entrada):
    numero_gaveta: int = Field(strict=True, ge=1, le=16)
    cantidad: int = Field(strict=True, gt=0, le=100000)


class SolicitudEfectivoCreate(_Entrada):
    """No lleva `autorizadoPor`: la segunda persona confirma con su propia sesión."""

    id_boveda: int = Field(gt=0, le=INT32_MAX)
    gavetas: Annotated[list[PiezasGaveta], Field(min_length=1, max_length=16)]
    observaciones: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None
    ) = None

    @model_validator(mode="after")
    def _sin_gavetas_repetidas(self):
        numeros = [g.numero_gaveta for g in self.gavetas]
        if len(numeros) != len(set(numeros)):
            raise ValueError("Gaveta repetida")
        return self


class RechazoSolicitud(_Entrada):
    motivo: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]


class SolicitudEfectivo(CamelModel):
    id_solicitud: int
    id_atm: int = Field(alias="idATM")
    id_boveda: int
    tipo: TipoEfectivo
    estado: EstadoSolicitud
    monto: Money
    gavetas: list[PiezasGaveta]
    observaciones: str | None = None
    solicitado_por: int
    solicitado_por_nombre: str | None = None
    fecha_solicitud: datetime
    resuelto_por: int | None = None
    resuelto_por_nombre: str | None = None
    fecha_resolucion: datetime | None = None
    motivo_rechazo: str | None = None
    id_asiento_contable: int | None = None
