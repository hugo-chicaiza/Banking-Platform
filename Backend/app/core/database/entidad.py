"""Entidad (cooperativa) de cada petición o tarea, para `SESSION_CONTEXT('IdEntidad')`.

La entidad sale de la organización de la sesión y del registro `Organizacion.Entidad`
de SeguridadDB, nunca de datos del cliente; una organización sin entidad activa no entra. Cada préstamo de una conexión del pool la
fija y cada devolución la limpia (sin `@read_only`).

Sin registro (tabla o columna aún sin migrar) hay una sola entidad: la 1. Con una sola
activa, también la usa lo que no tiene sesión; con varias, queda sin valor.

El SQL que numera o bloquea por entidad usa `ENTIDAD_SQL` y `declarar_recurso`: sin
contexto vale 1, igual que el DEFAULT de la fase 1.
"""

import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any

from sqlalchemy import URL, Connection, Engine, create_engine, event, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.pool import NullPool, Pool

from app.core.config.settings import get_settings

logger = logging.getLogger(__name__)

# Cuánto tarda el proceso en ver un cambio del registro, y en reintentar tras un fallo
TTL_REGISTRO = 60.0
_ESPERA_TRAS_FALLO = 5.0
# SQLSTATE de tabla o columna inexistente: la migración aún no está aplicada
_SIN_MIGRAR = {"42S02", "42S22"}

ENTIDAD_SQL = "ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1)"

_LEER = text("SELECT IdEntidad, IdOrganizacionWorkOS, Estado FROM Organizacion.Entidad")
_FIJAR = (
    "DECLARE @e smallint = ?; "
    "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = @e"
)
# Literal: un NULL como parámetro obliga al driver a deducir su tipo
_LIMPIAR = "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = NULL"


@dataclass(frozen=True)
class Entidad:
    id: int
    organizacion: str | None = None
    activa: bool = True


_UNICA = Entidad(1)


class OrganizacionNoRegistrada(Exception):
    """La organización no corresponde a ninguna entidad activa."""


class RegistroNoDisponible(Exception):
    """No se pudo leer el registro de entidades."""


class EntidadNoResuelta(Exception):
    """No hay entidad en curso y no existe una única entidad activa."""


class _Actual:
    """Caja mutable por petición: las dependencias síncronas corren en hilos con una
    copia del contexto, y un `ContextVar.set` hecho allí no llegaría al endpoint."""

    def __init__(self, entidad: Entidad | None = None) -> None:
        self.entidad = entidad


_actual: ContextVar[_Actual | None] = ContextVar("entidad_actual", default=None)


def abrir_contexto(entidad: Entidad | None = None) -> Token[_Actual | None]:
    return _actual.set(_Actual(entidad))


def cerrar_contexto(token: Token[_Actual | None]) -> None:
    _actual.reset(token)


def fijar(entidad: Entidad) -> None:
    """Fija la entidad de la petición en curso (o del proceso, fuera de una)."""
    actual = _actual.get()
    if actual is None:
        abrir_contexto(entidad)
    else:
        actual.entidad = entidad


def actual() -> Entidad | None:
    """La entidad fijada en la petición o tarea en curso."""
    caja = _actual.get()
    return caja.entidad if caja else None


@contextmanager
def en_entidad(entidad: Entidad) -> Iterator[None]:
    """Las conexiones abiertas dentro del bloque quedan en esta entidad. Las que ya
    estaban abiertas conservan la suya."""
    token = abrir_contexto(entidad)
    try:
        yield
    finally:
        cerrar_contexto(token)


# --- Registro ----------------------------------------------------------------------

_cache: tuple[float, list[Entidad]] | None = None
_reintento = 0.0


def reiniciar_registro() -> None:
    global _cache, _reintento
    _cache, _reintento = None, 0.0


def _leer_registro() -> list[Entidad]:
    # Motor propio sin pool ni eventos: se llama mientras se presta otra conexión
    url = URL.create(
        "mssql+pyodbc",
        query={"odbc_connect": get_settings().odbc_connection_string("seguridad")},
    )
    motor = create_engine(url, poolclass=NullPool, hide_parameters=True)
    try:
        with motor.connect() as conn:
            return [
                Entidad(int(id_), organizacion, estado == "A")
                for id_, organizacion, estado in conn.execute(_LEER)
            ]
    except DBAPIError as exc:
        argumentos = getattr(exc.orig, "args", ())
        if argumentos and argumentos[0] in _SIN_MIGRAR:
            return []
        raise


def registro() -> list[Entidad]:
    """El registro, en caché. Vacío si aún no está migrado. Si falla la relectura se
    usa la copia anterior; sin copia, RegistroNoDisponible."""
    global _cache, _reintento
    ahora = time.monotonic()
    if _cache is not None and ahora < _cache[0]:
        return _cache[1]
    if ahora >= _reintento:
        try:
            _cache = (ahora + TTL_REGISTRO, _leer_registro())
            return _cache[1]
        except Exception as exc:  # noqa: BLE001 - cualquier fallo es "no disponible"
            _reintento = ahora + _ESPERA_TRAS_FALLO
            logger.warning("entidad: sin leer el registro tipo=%s", type(exc).__name__)
    if _cache is not None:
        return _cache[1]
    raise RegistroNoDisponible


def entidades_activas() -> list[Entidad]:
    filas = registro()
    return [e for e in filas if e.activa] if filas else [_UNICA]


def id_actual() -> int:
    """IdEntidad de la entidad en curso, o de la única activa si no hay."""
    entidad = actual()
    if entidad is not None:
        return entidad.id
    activas = entidades_activas()
    if len(activas) != 1:
        raise EntidadNoResuelta(
            "No hay entidad en curso y no existe una única entidad activa."
        )
    return activas[0].id


def resolver(organizacion: str | None) -> Entidad:
    """Entidad de la organización de una sesión: coincidencia exacta con una activa.
    Mientras el registro no tenga la de la entidad 1, vale WORKOS_ORGANIZATION_ID."""
    if not organizacion:
        raise OrganizacionNoRegistrada
    filas = registro()
    for entidad in filas:
        if entidad.organizacion == organizacion:
            if entidad.activa:
                return entidad
            raise OrganizacionNoRegistrada
    if organizacion == get_settings().workos_organization_id:
        if not filas:
            return Entidad(1, organizacion)
        if any(e.id == 1 and e.activa and e.organizacion is None for e in filas):
            return Entidad(1, organizacion)
    raise OrganizacionNoRegistrada


def recorrer_entidades[T](funcion: Callable[[Entidad], T]) -> list[T]:
    """Para tareas y scripts: corre `funcion` una vez dentro de cada entidad activa.
    Un fallo detiene el recorrido."""
    resultados: list[T] = []
    for entidad in entidades_activas():
        with en_entidad(entidad):
            resultados.append(funcion(entidad))
    return resultados


def recorrer_en_transaccion(
    conn: Connection, funcion: Callable[[Entidad], None]
) -> None:
    """Escribe un dato común en todas las entidades dentro de la transacción abierta de
    `conn`: queda en todas o en ninguna. Solo para lo que cambia un administrador de
    plataforma, y después de exigirlo.

    Pasa la conexión por cada entidad y al salir le devuelve la suya. El registro se lee en
    el momento, sin la caché: una entidad recién creada no se queda fuera. Van también las
    inactivas, que al volver necesitan sus datos completos. El orden es siempre el mismo,
    para que dos recorridos no se bloqueen entre sí.
    """
    if not conn.in_transaction():
        raise RuntimeError("el recorrido exige la transacción abierta de la operación")
    propia = id_actual()
    try:
        entidades = _leer_registro() or [_UNICA]
    except Exception as exc:  # noqa: BLE001 - cualquier fallo es "no disponible"
        logger.warning("entidad: sin leer el registro tipo=%s", type(exc).__name__)
        raise RegistroNoDisponible from None
    try:
        for entidad in sorted(entidades, key=lambda e: e.id):
            conn.exec_driver_sql(_FIJAR, (entidad.id,))
            with en_entidad(entidad):
                funcion(entidad)
    except BaseException:
        with suppress(SQLAlchemyError):
            _devolver_entidad(conn, propia)
        raise
    _devolver_entidad(conn, propia)


def _devolver_entidad(conn: Connection, id_entidad: int) -> None:
    try:
        conn.exec_driver_sql(_FIJAR, (id_entidad,))
    except SQLAlchemyError:
        # Nada más se ejecuta en esta conexión con la entidad de otra cooperativa
        conn.invalidate()
        raise


# --- Conexiones --------------------------------------------------------------------


def _id_para_conexion() -> int | None:
    actual = _actual.get()
    if actual is not None and actual.entidad is not None:
        return actual.entidad.id
    try:
        activas = entidades_activas()
    except RegistroNoDisponible:
        return None
    return activas[0].id if len(activas) == 1 else None


def _escribir(dbapi_conn: Any, id_entidad: int | None) -> None:
    cursor = dbapi_conn.cursor()
    try:
        if id_entidad is None:
            cursor.execute(_LIMPIAR)
        else:
            cursor.execute(_FIJAR, (id_entidad,))
    finally:
        cursor.close()
    dbapi_conn.commit()


def _al_prestar(dbapi_conn: Any, _registro: Any, _prestamo: Any) -> None:
    _escribir(dbapi_conn, _id_para_conexion())


def _al_devolver(dbapi_conn: Any, registro_pool: Any) -> None:
    if dbapi_conn is None:
        return
    try:
        _escribir(dbapi_conn, None)
    except Exception as exc:  # noqa: BLE001 - no vuelve al pool con la entidad puesta
        logger.warning("entidad: conexión descartada tipo=%s", type(exc).__name__)
        registro_pool.invalidate()


def instalar_contexto(destino: Engine | Pool) -> None:
    event.listen(destino, "checkout", _al_prestar)
    event.listen(destino, "checkin", _al_devolver)


def declarar_recurso(valor: str) -> str:
    """Declara @recurso, el nombre de un sp_getapplock. La entidad 1 conserva el nombre
    de siempre (hay SQL y despliegues que lo esperan); las demás llevan `:<entidad>`.

    `valor` es SQL del propio código (un parámetro enlazado o un literal), nunca un dato.
    """
    return (
        f"DECLARE @recurso nvarchar(255) = CONCAT({valor}, "
        f"CASE WHEN {ENTIDAD_SQL} <> 1 THEN CONCAT(N':', {ENTIDAD_SQL}) END);"
    )
