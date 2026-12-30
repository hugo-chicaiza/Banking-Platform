"""Contratos E0-08; el actor, los roles y la agencia se resuelven en el servidor."""

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, field_validator

from app.core.api.schemas import CamelModel

IdSolicitud = Annotated[int, Field(gt=0, le=9223372036854775807)]


class EstadoSolicitud(StrEnum):
    PENDIENTE = "Pendiente"
    APROBADA = "Aprobada"
    EJECUTADA = "Ejecutada"
    RECHAZADA = "Rechazada"
    CANCELADA = "Cancelada"
    FALLIDA = "Fallida"


class Rechazo(CamelModel):
    model_config = ConfigDict(extra="forbid")
    comentario: str = Field(min_length=1, max_length=300)

    @field_validator("comentario")
    @classmethod
    def obligatorio(cls, valor: str) -> str:
        valor = valor.strip()
        if not valor:
            raise ValueError("El comentario es obligatorio.")
        return valor


class Cancelacion(CamelModel):
    model_config = ConfigDict(extra="forbid")
    comentario: str | None = Field(default=None, max_length=300)


class Aprobacion(Cancelacion):
    hash_plan: str | None = Field(
        default=None,
        pattern=r"^[0-9a-fA-F]{64}$",
        description="Obligatorio solo para CON-CORTE-E201. SHA-256 del manifiesto revisado.",
    )


class SolicitudAceptada(CamelModel):
    id_solicitud: IdSolicitud
    estado: Literal["Pendiente"] = "Pendiente"
    requiere_aprobacion: Literal[True] = True


class Responsable(CamelModel):
    sujeto: str
    nombre: str | None = None
    id_interno: int | None = None


class PersonaSolicitada(CamelModel):
    """A quién se daría de alta; solo para quien puede decidirlo."""

    nombre: str
    username: str
    email: str
    identificacion: str


class SolicitudResumen(CamelModel):
    id_solicitud: IdSolicitud
    codigo_transaccion: str
    tipo_objetivo: str
    id_objetivo: str
    id_agencia: str | None
    estado: EstadoSolicitud
    fecha_solicitud: datetime
    solicitante: Responsable
    resolutor: Responsable | None = None
    fecha_resolucion: datetime | None = None
    comentario: str | None = None
    codigo_error: str | None = None
    puede_aprobar: bool = False
    puede_rechazar: bool = False
    puede_cancelar: bool = False
    # Se decidió por reemplazo temporal (PAR-I06)
    id_encargo: int | None = None
    persona: PersonaSolicitada | None = None


class EventoSolicitud(CamelModel):
    estado_anterior: EstadoSolicitud | None
    estado_nuevo: EstadoSolicitud
    responsable: Responsable | None
    comentario: str | None
    fecha_evento: datetime


class SolicitudDetalle(SolicitudResumen):
    antes: dict[str, Any]
    despues: dict[str, Any]
    eventos: list[EventoSolicitud]
    delegante: Responsable | None = None


class Bandeja(CamelModel):
    items: list[SolicitudResumen]
    total: int
    page: int
    page_size: int
    pendientes_para_mi: int
    dias_resaltar: int


def _validar_agencia(valor: str | None) -> str | None:
    if valor == "000":
        raise ValueError("La agencia 000 no es valida.")
    return valor


class FiltrosHistorial(CamelModel):
    """Filtros en cuerpo POST para historial de aprobaciones (E8-07)."""

    model_config = ConfigDict(extra="forbid")

    estado: EstadoSolicitud | None = None
    operacion: str | None = Field(
        default=None, min_length=1, max_length=20, pattern=r"^[A-Z0-9-]+$"
    )
    agencia: str | None = Field(default=None, pattern=r"^[0-9]{3}$")
    solicitante: Annotated[int, Field(ge=1)] | None = None
    aprobador: Annotated[int, Field(ge=1)] | None = None
    desde: date | None = None
    hasta: date | None = None
    page: Annotated[int, Field(ge=1)] = 1
    page_size: Annotated[int, Field(ge=1, le=100)] = 20

    _agencia_valida = field_validator("agencia")(_validar_agencia)


class HistorialItem(CamelModel):
    """Registro de historial de aprobaciones con antigüedad y resultado."""

    id_solicitud: IdSolicitud
    codigo_transaccion: str
    tipo_objetivo: str
    id_objetivo: str
    id_agencia: str | None
    estado: EstadoSolicitud
    solicitante: Responsable
    aprobador: Responsable | None = None
    fecha_solicitud: datetime
    fecha_resolucion: datetime | None = None
    antiguedad_dias: int
    vencida: bool
    resultado_ejecucion: str | None = None
    comentario: str | None = None
    codigo_error: str | None = None


class HistorialAprobaciones(CamelModel):
    """Página del historial de aprobaciones."""

    items: list[HistorialItem]
    total: int
    page: int
    page_size: int
    dias_alerta: int


class IndicadoresEntrada(CamelModel):
    """Filtros en cuerpo POST para indicadores mensuales (E8-07)."""

    model_config = ConfigDict(extra="forbid")

    anio: Annotated[int, Field(ge=2020, le=2100)]
    mes: Annotated[int, Field(ge=1, le=12)]
    agencia: str | None = Field(default=None, pattern=r"^[0-9]{3}$")

    _agencia_valida = field_validator("agencia")(_validar_agencia)


class IndicadorOperacion(CamelModel):
    """Conteo mensual por tipo de operación."""

    codigo_transaccion: str
    total: int
    aprobadas: int
    rechazadas: int
    pendientes: int
    canceladas: int


class IndicadoresAprobacion(CamelModel):
    """Indicadores mensuales de aprobaciones (E8-07)."""

    anio: int
    mes: int
    agencia: str | None = None
    total: int
    por_operacion: list[IndicadorOperacion]
    porcentaje_aprobadas: float
    porcentaje_rechazadas: float
    mediana_resolucion_horas: float | None = None
    resueltas_por_relevo: int
