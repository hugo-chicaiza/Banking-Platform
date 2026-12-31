"""Esquemas de la bitácora de auditoría (E8-01)."""

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, StringConstraints

from app.core.api.schemas import CamelModel

Resultado = Literal["Exitoso", "Fallido"]
FormatoExportacion = Literal["csv", "pdf"]

# Texto corto seguro (sin controles)
_TextoCorto = Annotated[
    str, StringConstraints(max_length=100, pattern=r"^[^\x00-\x1f\x7f]*$")
]
_TextoMedio = Annotated[
    str, StringConstraints(max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")
]


class ConsultaUsuarios(CamelModel):
    """Texto libre (nombre, correo o documento) para elegir al usuario del filtro."""

    model_config = ConfigDict(extra="forbid")

    q: Annotated[
        str,
        StringConstraints(min_length=2, max_length=60, pattern=r"^[^\x00-\x1f\x7f]*$"),
    ]
    page: Annotated[int, Field(ge=1)] = 1
    page_size: Annotated[int, Field(ge=1, le=20)] = 10


class UsuarioOpcion(CamelModel):
    """Solo lo necesario para reconocer al usuario: sin correo ni documento."""

    id: int
    nombre: str
    rol: str
    agencia: str | None = None


class PageUsuarios(CamelModel):
    items: list[UsuarioOpcion]
    page: int
    page_size: int
    total: int


class FiltrosBusqueda(CamelModel):
    """Filtros de búsqueda de eventos de auditoría."""

    model_config = ConfigDict(extra="forbid")

    desde: date | None = None
    hasta: date | None = None
    cedula: str | None = Field(default=None, pattern=r"^[0-9]{6,20}$")
    numero_cuenta: str | None = Field(default=None, pattern=r"^[0-9-]{4,32}$")
    usuario: Annotated[int, Field(ge=1)] | None = None
    agencia: Annotated[str, Field(pattern=r"^\d{3}$")] | None = None
    modulo: _TextoCorto | None = None
    codigo_evento: _TextoCorto | None = None
    resultado: Resultado | None = None
    # Clave corta del tipo de objetivo (p. ej. «cliente»), no el nombre técnico
    tipo_objetivo: _TextoCorto | None = None
    id_objetivo: _TextoCorto | None = None
    origen: _TextoMedio | None = None
    canal: _TextoCorto | None = None
    correlacion: (
        Annotated[str, StringConstraints(max_length=64, pattern=r"^[^\x00-\x1f\x7f]*$")]
        | None
    ) = None
    id_solicitud: Annotated[int, Field(ge=1)] | None = None
    page: Annotated[int, Field(ge=1)] = 1
    page_size: Annotated[int, Field(ge=1, le=100)] = 25


class ConsultaOpciones(CamelModel):
    """Rango y selección actual para armar las listas de la bitácora."""

    model_config = ConfigDict(extra="forbid")

    desde: date | None = None
    hasta: date | None = None
    modulo: _TextoCorto | None = None
    codigo_evento: _TextoCorto | None = None
    # Clave corta (p. ej. «cliente»), no el nombre técnico de la tabla
    tipo_objetivo: _TextoCorto | None = None
    id_objetivo: _TextoCorto | None = None


class OpcionCatalogo(CamelModel):
    """Valor que se envía al filtrar (`codigo`) y texto que se muestra (`nombre`)."""

    codigo: str
    nombre: str


class OpcionesFiltros(CamelModel):
    """Listas encadenadas de la bitácora: módulo → tipo de evento → tipo de objetivo →
    ID del objetivo. Las agencias salen del catálogo según el alcance del usuario; el
    resto, de lo registrado en el rango. `idsObjetivo` solo llega con `tipoObjetivo`;
    ids y correlaciones traen como máximo los más recientes."""

    agencias: list[OpcionCatalogo]
    modulos: list[str]
    codigos_evento: list[str]
    tipos_objetivo: list[OpcionCatalogo]
    canales: list[str]
    ids_objetivo: list[str]
    correlaciones: list[str]
    limite: int


class FiltrosExportacion(FiltrosBusqueda):
    """Filtros de exportación (mismos + formato)."""

    formato: FormatoExportacion = "csv"


class EventoItem(CamelModel):
    """Evento de auditoría en listado."""

    id: int
    id_evento: str | None = None
    codigo_evento: str | None = None
    modulo: str | None = None
    severidad: str | None = None
    fecha_hora_utc: datetime | None = None
    fecha_hora_local: datetime | None = None
    usuario: int | None = None
    nombre_usuario: str | None = None
    agencia: str | None = None
    canal: str | None = None
    origen: str | None = None
    resultado: str | None = None
    tipo_objetivo: str | None = None
    id_objetivo: str | None = None
    correlacion: str | None = None
    descripcion: str | None = None
    formato_anterior: bool = False


class PageEventos(CamelModel):
    """Página de eventos."""

    items: list[EventoItem]
    total: int
    page: int
    page_size: int


class Persona(CamelModel):
    """Solicitante o aprobador."""

    nombre: str | None = None
    id_interno: int | None = None


class Aprobacion(CamelModel):
    """Datos de aprobación vinculada a un evento."""

    id_solicitud: int
    operacion: str | None = None
    estado: str | None = None
    solicitante: Persona | None = None
    fecha_solicitud: datetime | None = None
    aprobador: Persona | None = None
    fecha_resolucion: datetime | None = None


class EventoDetalle(EventoItem):
    """Detalle completo de un evento."""

    cambios: Any | None = None
    aprobacion: Aprobacion | None = None
    relacionados: list[EventoItem] = Field(default_factory=list)


class TipoEvento(CamelModel):
    """Tipo de evento del catálogo."""

    codigo: str
    modulo: str
    severidad: str


class RangoVerificacion(CamelModel):
    """E8-02: días de la institución a verificar; el rango va en el cuerpo y es obligatorio."""

    model_config = ConfigDict(extra="forbid")

    desde: date | None = None
    hasta: date | None = None


class Verificacion(CamelModel):
    id_verificacion: int
    secuencia_desde: int
    secuencia_hasta: int
    resultado: Literal["Integra", "Rota"]
    primera_rota: int | None = None
    ejecutada_por: int | None = None
    fecha_utc: datetime


class PageVerificaciones(CamelModel):
    items: list[Verificacion]
    total: int
    page: int
    page_size: int


EstadoAlerta = Literal["Nueva", "Revisada"]
AgrupacionAlerta = Literal["Usuario", "IP", "Agencia", "Ninguno"]


class ReglaAlertaItem(CamelModel):
    """Regla configurable de alertas de seguridad (E8-09)."""

    codigo: str
    nombre: str
    descripcion: str
    codigo_evento: str
    filtro_resultado: str | None = None
    filtro_texto: str | None = None
    cantidad_minima: int
    ventana_minutos: int
    agrupar_por: AgrupacionAlerta
    estado: Literal["A", "I"]
    fecha_actualizacion_utc: datetime


class ReglaAlertaEntrada(CamelModel):
    """Propuesta de actualizacion de una regla de alerta."""

    model_config = ConfigDict(extra="forbid")

    cantidad_minima: Annotated[int, Field(ge=1, le=100000)]
    ventana_minutos: Annotated[int, Field(ge=1, le=43200)]
    agrupar_por: AgrupacionAlerta
    estado: Literal["A", "I"]


class AlertaItem(CamelModel):
    """Alerta de seguridad generada a partir de eventos de auditoria."""

    id_alerta: int
    codigo_regla: str
    nombre_regla: str | None = None
    valor_grupo: str
    inicio_ventana_utc: datetime
    fin_ventana_utc: datetime
    primer_evento_id: int
    ultimo_evento_id: int
    cantidad_eventos: int
    estado: EstadoAlerta
    revisada_por: int | None = None
    nombre_revisor: str | None = None
    nota_revision: str | None = None
    fecha_creacion_utc: datetime
    fecha_revision_utc: datetime | None = None


class PageAlertas(CamelModel):
    """Listado paginado de alertas con conteo de nuevas."""

    items: list[AlertaItem]
    total: int
    nuevas: int
    page: int
    page_size: int


class AlertaDetalle(AlertaItem):
    """Detalle de alerta con los eventos que la dispararon."""

    eventos: list[EventoItem] = Field(default_factory=list)


class RevisionAlertaEntrada(CamelModel):
    """Nota obligatoria para marcar una alerta como revisada."""

    model_config = ConfigDict(extra="forbid")

    nota: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=500,
            pattern=r"^[^\x00-\x1f\x7f]+$",
        ),
    ]
