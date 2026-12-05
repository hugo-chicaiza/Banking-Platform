"""Trace ID de seguimiento: una sola fuente para logs, auditoría y respuestas.

Cada petición HTTP recibe su traceId en TraceIdMiddleware (el mismo de la cabecera
X-Request-Id y del campo traceId de los errores). Los módulos no generan el suyo: lo leen
con `trace_id()`. Cada línea de log ya lleva `trace=<id>` (logs._AgregarTraceId) y cada
evento de auditoría lo guarda como correlación.

Fuera de una petición (tareas programadas, scripts) se abre una traza con `en_traza()`
para que todo lo que se haga dentro comparta el mismo id.

Uso:
    from app.core.trazabilidad import log_evento, trace_id

    logger = logging.getLogger(__name__)
    log_evento(logger, "CON_MAPEO_CONSULTADO", tipo=3, usuario=usuario.id_usuario)
    respuesta = {"traceId": trace_id()}
"""

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from app.core.config.logs import trace_id_actual

SIN_TRAZA = "-"


def nuevo_trace_id() -> str:
    return str(uuid.uuid4())


def trace_id() -> str:
    """El traceId vigente. Sin petición ni `en_traza()`, abre uno y lo deja vigente en el
    contexto actual, para que las llamadas siguientes devuelvan el mismo."""
    actual = trace_id_actual.get()
    if actual and actual != SIN_TRAZA:
        return actual
    nuevo = nuevo_trace_id()
    trace_id_actual.set(nuevo)
    return nuevo


@contextmanager
def en_traza(id_traza: str | None = None) -> Iterator[str]:
    """Traza propia para trabajo fuera de una petición; al salir se restaura la anterior."""
    token = trace_id_actual.set(id_traza or nuevo_trace_id())
    try:
        yield trace_id_actual.get()
    finally:
        trace_id_actual.reset(token)


@contextmanager
def en_traza_vigente() -> Iterator[str]:
    """Para trabajo que corre dentro o fuera de una petición: conserva el traceId de la
    petición y, si no hay (tarea programada), abre uno propio para esa ejecución."""
    actual = trace_id_actual.get()
    with en_traza(None if actual == SIN_TRAZA else actual) as id_traza:
        yield id_traza


def _valor(valor: object) -> str:
    # Sin espacios ni saltos: cada campo queda como un solo clave=valor legible
    return str(valor).replace("\n", " ").replace("\r", " ").replace(" ", "_")


def log_evento(
    logger: logging.Logger, evento: str, *, nivel: int = logging.INFO, **campos: object
) -> None:
    """Una línea `evento=<CODIGO> clave=valor ...`; el formateador le agrega `trace=`.

    Solo ids, códigos y estados: nunca datos personales (el formateador además enmascara
    tokens y números de tarjeta). Los campos en None se omiten.
    """
    detalle = " ".join(
        f"{clave}={_valor(valor)}"
        for clave, valor in campos.items()
        if valor is not None
    )
    logger.log(nivel, "evento=%s %s", evento, detalle)
