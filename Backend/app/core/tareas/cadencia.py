"""Cadencia de una tarea programada y regla para decidir si toca ejecutarla."""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

ECUADOR = ZoneInfo("America/Guayaquil")
# El ciclo del planificador es de 60 s: sin holgura, una tarea de 60 s saltaria ciclos.
HOLGURA = timedelta(seconds=5)


@dataclass(frozen=True)
class Cadencia:
    """`segundos`: cada N segundos. `hora`: diaria 'HH:MM' de Ecuador; con `mes` y `dia`, anual."""

    segundos: int | None = None
    hora: str | None = None
    mes: int | None = None
    dia: int | None = None

    def __post_init__(self) -> None:
        if (self.segundos is None) == (self.hora is None):
            raise ValueError("Cadencia: use segundos o hora, no ambos")
        if self.hora is not None:
            time.fromisoformat(self.hora)


def cada(segundos: int) -> Cadencia:
    return Cadencia(segundos=segundos)


def diaria(hora: str) -> Cadencia:
    return Cadencia(hora=hora)


def anual(mes: int, dia: int, hora: str) -> Cadencia:
    return Cadencia(hora=hora, mes=mes, dia=dia)


def _utc(local: datetime) -> datetime:
    return local.astimezone(UTC).replace(tzinfo=None)


def vencida(
    cadencia: Cadencia, ahora_utc: datetime, ultima_utc: datetime | None
) -> bool:
    """`ahora_utc` y `ultima_utc` son UTC sin zona (como los guarda SQL). Una tarea toca
    una vez por ventana: la ultima ejecucion decide, no la memoria del proceso."""
    if ultima_utc is None:
        return True
    if cadencia.segundos is not None:
        return ahora_utc - ultima_utc >= timedelta(seconds=cadencia.segundos) - HOLGURA
    local = ahora_utc.replace(tzinfo=UTC).astimezone(ECUADOR)
    hora = time.fromisoformat(cadencia.hora or "00:00")
    mes = cadencia.mes or local.month
    dia = cadencia.dia or local.day
    ventana = datetime.combine(local.date().replace(month=mes, day=dia), hora, ECUADOR)
    if cadencia.mes is not None and ventana > local:
        ventana = ventana.replace(year=ventana.year - 1)
    return local >= ventana and ultima_utc < _utc(ventana)
