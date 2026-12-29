"""Trabajo que se entrega a otro hilo cuando la conexión vuelve al pool, ya terminada su
transacción.

SQLAlchemy emite `checkin` después de su `reset` (rollback) y `registro.info` es el mismo
diccionario que `Connection.info`. Si la transacción se revirtió, lo programado corre igual:
debe tolerar que lo que iba a procesar no exista.

El trabajo conserva el traceId de quien lo programó: un hilo del ejecutor no lo hereda.
"""

import logging
from collections.abc import Callable, Hashable
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from threading import Lock
from typing import Any

from sqlalchemy import Connection, Engine, event
from sqlalchemy.pool import Pool

from app.core.config.logs import trace_id_actual
from app.core.trazabilidad import SIN_TRAZA, en_traza

logger = logging.getLogger(__name__)

_CLAVE = "tras_confirmar"
# Trabajos entregados que aún no empiezan
_en_cola: set[Hashable] = set()
_candado = Lock()


def programar(conn: Connection, clave: Hashable, funcion: Callable[[], object]) -> None:
    """Una sola vez por `clave` en esta conexión, aunque se pida varias."""
    conn.info.setdefault(_CLAVE, {})[clave] = (funcion, trace_id_actual.get())


def instalar(destino: Engine | Pool) -> None:
    event.listen(destino, "checkin", _al_devolver)


@lru_cache
def _ejecutor() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=2, thread_name_prefix=_CLAVE)


def entregar(
    clave: Hashable, funcion: Callable[[], object], traza: str | None = None
) -> None:
    """Si ya hay uno igual sin empezar no se repite: ese verá también lo nuevo, y la cola
    no crece con el número de operaciones. Nunca lanza."""
    with _candado:
        if clave in _en_cola:
            return
        _en_cola.add(clave)
    try:
        _ejecutor().submit(_ejecutar, clave, funcion, traza or trace_id_actual.get())
    except Exception as exc:  # noqa: BLE001 - devolver la conexión nunca falla por esto
        with _candado:
            _en_cola.discard(clave)
        logger.error("tras_confirmar: sin programar tipo=%s", type(exc).__name__)


def _al_devolver(_dbapi_conn: Any, registro: Any) -> None:
    # Se retira siempre, también de una conexión invalidada: no pasa al siguiente préstamo
    for clave, (funcion, traza) in (registro.info.pop(_CLAVE, None) or {}).items():
        entregar(clave, funcion, traza)


def _ejecutar(clave: Hashable, funcion: Callable[[], object], traza: str) -> None:
    # Antes de empezar: lo que se confirme desde aquí necesita otro trabajo
    with _candado:
        _en_cola.discard(clave)
    with en_traza(None if traza == SIN_TRAZA else traza):
        try:
            funcion()
        except Exception as exc:  # noqa: BLE001 - los demás siguen
            logger.error("tras_confirmar: fallo tipo=%s", type(exc).__name__)
