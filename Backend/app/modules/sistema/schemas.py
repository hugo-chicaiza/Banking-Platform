"""Esquemas Pydantic del monitor de tareas programadas (E8-08)."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints, model_validator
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
    # Horario vigente (hora de Ecuador): `tipo_horario` es None si no se puede editar.
    tipo_horario: Literal["intervalo", "diaria", "anual"] | None = None
    hora: str | None = None
    intervalo_segundos: int | None = None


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


class CambioHorarioEntrada(CamelModel):
    """Nuevo horario: `hora` (HH:MM, Ecuador) en tareas diarias o anuales, o
    `intervaloSegundos` en las periodicas; exactamente uno de los dos."""

    model_config = ConfigDict(
        extra="forbid", alias_generator=to_camel, validate_by_name=True
    )

    hora: (
        Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")] | None
    ) = None
    intervalo_segundos: Annotated[int, Field(ge=60, le=86400)] | None = None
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

    @model_validator(mode="after")
    def _uno_solo(self) -> "CambioHorarioEntrada":
        if (self.hora is None) == (self.intervalo_segundos is None):
            raise ValueError("indique hora o intervaloSegundos, no ambos")
        return self


class CambioHorarioResultado(CamelModel):
    """Horario vigente tras el cambio."""

    codigo: str
    programacion: str
    hora: str | None = None
    intervalo_segundos: int | None = None
    critica: bool
