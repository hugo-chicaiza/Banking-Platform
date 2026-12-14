"""Contratos de orden saliente e intención de débito."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.api.schemas import CamelModel
from app.modules.clientes.schemas import ConsultaDocumentoBody

Texto = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)
]
EstadoOrden = Literal[
    "Creada", "Aprobada", "Enviada", "Confirmada", "Rechazada", "Cancelada"
]


class AltaOrden(CamelModel):
    model_config = ConfigDict(extra="forbid")
    id_cuenta_origen: Annotated[int, Field(gt=0, le=2147483647)]
    id_institucion: Annotated[int, Field(gt=0, le=2147483647)]
    cuenta_destino: Annotated[str, Field(pattern=r"^[0-9]{5,20}$")]
    tipo_cuenta_destino: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,20}$")]
    documento_beneficiario: ConsultaDocumentoBody
    nombre_beneficiario: Texto
    concepto: Texto
    monto: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2)]


class Institucion(CamelModel):
    id_institucion: int
    codigo: str
    nombre: str


class AltaAceptada(CamelModel):
    id_intencion: UUID
    id_orden: int | None = None
    id_solicitud: int | None = None
    estado: Literal["AutorizacionMonetaria", "OrdenCreada"]
    estado_trabajo: str | None = None
    estado_decision: str | None = None


class OrdenResumen(CamelModel):
    id_orden: int
    estado: EstadoOrden
    id_agencia: str
    id_institucion: int
    principal: Decimal
    fecha_utc: datetime
    id_transaccion: int


class Evento(CamelModel):
    evento: str
    estado_anterior: str | None = None
    estado_nuevo: str | None = None
    fecha_utc: datetime
    codigo_motivo: str | None = None


class OrdenDetalle(OrdenResumen):
    id_lote: int | None = None
    estado_resultado: str | None = None
    id_solicitud: int | None = None
    estado_recuperacion: str | None = None
    estado_cancelacion: str | None = None
    estado_reintegro: str | None = None
    historial: list[Evento]


class CancelacionAceptada(CamelModel):
    id_orden: int
    id_trabajo: int


class CorteLote(CamelModel):
    model_config = ConfigDict(extra="forbid")
    corte: AwareDatetime


class Lote(CamelModel):
    id_lote: int
    id_agencia: str
    corte: AwareDatetime
    version_formato: str
    cantidad: int
    monto_total: Decimal
    sha256: str


class MotivoRechazo(CamelModel):
    codigo: str
    descripcion: str


class ResultadoOrden(CamelModel):
    model_config = ConfigDict(extra="forbid")
    resultado: Literal["Confirmada", "Rechazada"]
    referencia: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:/-]{1,80}$")] | None = None
    motivo: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,30}$")] | None = None

    @model_validator(mode="after")
    def datos_del_resultado(self) -> "ResultadoOrden":
        if self.resultado == "Confirmada" and self.referencia and self.motivo is None:
            return self
        if self.resultado == "Rechazada" and self.motivo and self.referencia is None:
            return self
        raise ValueError(
            "La confirmación requiere referencia y el rechazo requiere motivo."
        )


class ResultadoAceptado(CamelModel):
    id_orden: int
    estado: Literal["Pendiente", "Revision", "Hecho"]
