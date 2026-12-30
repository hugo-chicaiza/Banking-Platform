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


# OpenAPI 3.1. Solo describe el detalle PAR-EDITAR del personal; no transforma
# ni vuelve a validar el contenido histórico ya congelado por E0-08.
_FECHA = {"type": "string", "format": "date"}
_VALOR = {"type": "string", "description": "Valor del parámetro como cadena."}
_CLAVE = {"type": "string", "description": "Misma clave que idObjetivo."}
_COMPARACION_PERSONAL = {
    "if": {
        "required": ["codigoTransaccion", "tipoObjetivo", "idObjetivo"],
        "properties": {
            "codigoTransaccion": {"const": "PAR-EDITAR"},
            "tipoObjetivo": {"const": "Parametro"},
            "idObjetivo": {
                "enum": [
                    "SEG_INTENTOS_MAX",
                    "SEG_BLOQUEO_MIN",
                    "SEG_DESUSO_DIAS",
                    "SES_INACTIVIDAD_MIN",
                ]
            },
        },
    },
    "then": {
        "properties": {
            "antes": {
                "type": "object",
                "description": "Historial congelado del mismo ámbito. Comparar con el intervalo que cubría despues.vigenciaDesde, extremos incluidos. Una lista vacía o un hueco indican que no había valor aplicable.",
                "required": ["clave", "valores"],
                "properties": {
                    "clave": _CLAVE,
                    "valores": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["valor", "vigenciaDesde", "vigenciaHasta"],
                            "properties": {
                                "valor": _VALOR,
                                "vigenciaDesde": _FECHA,
                                "vigenciaHasta": {
                                    "anyOf": [_FECHA, {"type": "null"}],
                                    "description": "Último día incluido. null indica vigencia abierta.",
                                },
                            },
                        },
                    },
                },
                "examples": [
                    {
                        "clave": "SEG_INTENTOS_MAX",
                        "valores": [
                            {
                                "valor": "3",
                                "vigenciaDesde": "2026-12-01",
                                "vigenciaHasta": "2026-12-31",
                            },
                            {
                                "valor": "2",
                                "vigenciaDesde": "2026-11-01",
                                "vigenciaHasta": "2026-11-30",
                            },
                        ],
                    }
                ],
            },
            "despues": {
                "type": "object",
                "description": "Propuesta de vigencia abierta. Se omite vigenciaHasta. No enviar fecha final ni duplicar la propuesta en valores.",
                "required": ["clave", "valor", "vigenciaDesde"],
                "properties": {
                    "clave": _CLAVE,
                    "valor": _VALOR,
                    "vigenciaDesde": _FECHA,
                },
                "examples": [
                    {
                        "clave": "SEG_INTENTOS_MAX",
                        "valor": "2",
                        "vigenciaDesde": "2026-12-30",
                    }
                ],
            },
        },
    },
}

_INSTANTE = {"anyOf": [{"type": "string", "format": "date-time"}, {"type": "null"}]}
_ACCESO = {
    "roles": {"type": "array", "items": {"type": "string"}},
    "estado": {"type": "string"},
    "agencia": {"anyOf": [{"type": "string"}, {"type": "null"}]},
    "desde": _INSTANTE,
    "hasta": _INSTANTE,
    "soporte": {"type": "boolean"},
}
_COMPARACION_DIRECTORIO = {
    "if": {
        "required": ["codigoTransaccion", "puedeAprobar"],
        "properties": {
            "codigoTransaccion": {"const": "SEG-DIRECTORIO"},
            "puedeAprobar": {"const": True},
        },
    },
    "then": {
        "description": "Comparación congelada. Las solicitudes históricas incompletas se conservan con puedeAprobar=false.",
        "required": ["antes", "despues"],
        "properties": {
            "antes": {
                "oneOf": [
                    {
                        "type": "object",
                        "required": ["existe"],
                        "properties": {"existe": {"const": False}},
                    },
                    {
                        "type": "object",
                        "required": list(_ACCESO),
                        "properties": _ACCESO,
                    },
                ]
            },
            "despues": {
                "type": "object",
                "required": ["accion", *_ACCESO],
                "properties": {
                    **_ACCESO,
                    "accion": {"enum": ["Alta", "Cambio", "Baja"]},
                    "agencias": {"type": "array", "items": {"type": "string"}},
                    "existe": {"type": "boolean"},
                    "finInmediato": {"type": "boolean"},
                    "revocarAgencias": {"type": "boolean"},
                },
                "oneOf": [
                    {
                        "properties": {
                            "accion": {"const": "Alta"},
                            "existe": {"const": True},
                        },
                        "required": ["agencias", "existe"],
                    },
                    {"properties": {"accion": {"const": "Cambio"}}},
                    {
                        "properties": {
                            "accion": {"const": "Baja"},
                            "finInmediato": {"const": True},
                            "revocarAgencias": {"const": True},
                            "roles": {"maxItems": 0},
                            "hasta": {"type": "null"},
                        },
                        "required": ["finInmediato", "revocarAgencias"],
                    },
                ],
            },
        },
    },
}

DETALLE_OPENAPI = {
    "responses": {
        "200": {
            "headers": {
                "X-Request-Id": {
                    "description": "Código de soporte de la consulta.",
                    "schema": {"type": "string"},
                }
            },
            "content": {
                "application/json": {
                    "schema": {
                        "allOf": [_COMPARACION_PERSONAL, _COMPARACION_DIRECTORIO]
                    }
                }
            },
        }
    }
}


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
