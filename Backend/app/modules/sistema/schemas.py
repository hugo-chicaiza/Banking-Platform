"""Esquemas Pydantic del monitor de tareas programadas (E8-08)."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import ConfigDict, StringConstraints
from pydantic.alias_generators import to_camel

from app.core.api.schemas import CamelModel


class EjecucionTarea(CamelModel):
    """Registro de una ejecución en Sistema.TareaEjecucion."""

    id_ejecucion: int
    codigo: str
    inicio_utc: datetime | None = None
    fin_utc: datetime | None = None
    resultado: str | None = None
    procesados: int = 0
    modificados: int = 0
    codigo_error: str | None = None
    ejecutada_por: str | None = None
    motivo: str | None = None
    duracion_ms: int | None = None


class TareaEstado(CamelModel):
    """Tarea programada con su última ejecución y si admite disparo manual."""

    codigo: str
    descripcion: str
    modulo: str
    programacion: str
    estado: str
    permite_manual: bool
    ventana_esperada_min: int | None = None
    en_curso: bool = False
    ultima_ejecucion: EjecucionTarea | None = None


class PageEjecucionesTarea(CamelModel):
    """Página del historial de ejecuciones de una tarea."""

    items: list[EjecucionTarea]
    total: int
    page: int
    page_size: int


class EjecucionManualEntrada(CamelModel):
    """Motivo obligatorio para disparar manualmente una tarea."""

    model_config = ConfigDict(
        extra="forbid", alias_generator=to_camel, validate_by_name=True
    )

    motivo: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=5,
            max_length=300,
            pattern=r"^[^\x00-\x1f\x7f]+$",
        ),
    ]


class EjecucionManualResultado(CamelModel):
    """Resultado de una ejecución manual síncrona."""

    codigo: str
    resultado: str
    procesados: int
    modificados: int
    errores: int
    ejecucion: EjecucionTarea | None = None


class CambioEstadoEntrada(CamelModel):
    """Cambio de estado (A/I) de una tarea: motivo obligatorio y confirmación crítica."""

    model_config = ConfigDict(
        extra="forbid", alias_generator=to_camel, validate_by_name=True
    )

    estado: Literal["A", "I"]
    motivo: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=5,
            max_length=300,
            pattern=r"^[^\x00-\x1f\x7f]+$",
        ),
    ]
    confirmar_critica: bool = False


class CambioEstadoResultado(CamelModel):
    """Estado resultante de la tarea tras el cambio."""

    codigo: str
    estado: Literal["A", "I"]
    estado_anterior: Literal["A", "I"]
    critica: bool
