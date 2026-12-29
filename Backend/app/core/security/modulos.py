"""Módulos contratados por entidad: catálogo único y bloqueo de las rutas.

Los base van siempre incluidos. Los demás se guardan por entidad en
`Organizacion.EntidadModulo` (registro sin RLS: el administrador de plataforma escribe
la de otra entidad). El código de cada módulo es su carpeta en `app/modules`.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.security.auth import UsuarioActual

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Modulo:
    codigo: str
    nombre: str
    base: bool = False
    dependencias: tuple[str, ...] = ()


CATALOGO: tuple[Modulo, ...] = (
    Modulo("organizacion", "Organización", base=True),
    Modulo("seguridad", "Seguridad y usuarios", base=True),
    Modulo("aprobaciones", "Aprobaciones", base=True),
    Modulo("auditoria", "Auditoría", base=True),
    Modulo("catalogos", "Catálogos", base=True),
    Modulo("parametros", "Parámetros", base=True),
    Modulo("sistema", "Sistema y tareas", base=True),
    Modulo("notificaciones", "Notificaciones", base=True),
    Modulo("clientes", "Clientes"),
    Modulo("contabilidad", "Contabilidad"),
    Modulo("productos", "Productos", dependencias=("contabilidad",)),
    Modulo(
        "cuentas", "Cuentas", dependencias=("clientes", "productos", "contabilidad")
    ),
    Modulo("transacciones", "Transacciones", dependencias=("cuentas",)),
    Modulo("boveda", "Bóveda", dependencias=("contabilidad",)),
    Modulo("caja", "Caja", dependencias=("cuentas", "transacciones", "boveda")),
    Modulo(
        "creditos",
        "Créditos",
        dependencias=("clientes", "cuentas", "productos", "contabilidad"),
    ),
    Modulo("tarjetas", "Tarjetas", dependencias=("clientes", "cuentas")),
    Modulo(
        "atm",
        "Cajeros automáticos",
        dependencias=("cuentas", "tarjetas", "contabilidad", "boveda"),
    ),
    Modulo("interbancarias", "Interbancarias", dependencias=("cuentas",)),
    Modulo("reportes", "Reportes"),
)
POR_CODIGO = {m.codigo: m for m in CATALOGO}

# Cuánto tarda otro proceso en ver un cambio
_TTL = 60.0
# SQLSTATE de tabla inexistente: la migración aún no está aplicada
_SIN_TABLA = "42S02"
_LEER = text("SELECT Modulo FROM Organizacion.EntidadModulo WHERE IdEntidad = :id")
_cache: dict[int, tuple[float, frozenset[str]]] = {}


def reiniciar() -> None:
    _cache.clear()


def _leer(id_entidad: int) -> set[str] | None:
    """None si la tabla aún no existe."""
    try:
        with get_engine("seguridad").connect() as conn:
            return set(conn.execute(_LEER, {"id": id_entidad}).scalars())
    except SQLAlchemyError as exc:
        argumentos = getattr(getattr(exc, "orig", None), "args", ())
        if argumentos and argumentos[0] == _SIN_TABLA:
            return None
        raise


def _no_disponible() -> HTTPException:
    return problema(
        503,
        "MODULOS_NO_DISPONIBLES",
        "No se pudo comprobar los módulos. Intente de nuevo.",
    )


def de_entidad(id_entidad: int) -> tuple[str, ...]:
    """Base más contratados, en el orden del catálogo. Sin migrar, la entidad 1 los
    conserva todos. Si falla la relectura se usa la copia anterior; sin copia, 503."""
    guardado = _cache.get(id_entidad)
    ahora = time.monotonic()
    if guardado is None or ahora >= guardado[0]:
        try:
            leidos = _leer(id_entidad)
        except SQLAlchemyError as exc:
            logger.warning("modulos: sin leer tipo=%s", type(exc).__name__)
            if guardado is None:
                raise _no_disponible() from None
        else:
            if leidos is None:
                leidos = set(POR_CODIGO) if id_entidad == 1 else set()
            guardado = _cache[id_entidad] = (ahora + _TTL, frozenset(leidos))
    return tuple(m.codigo for m in CATALOGO if m.base or m.codigo in guardado[1])


def contratados() -> tuple[str, ...]:
    """Los de la entidad en curso. Sin sesión (terminales) vale la única activa."""
    actual = entidad.actual()
    if actual is None:
        try:
            activas = entidad.entidades_activas()
        except entidad.RegistroNoDisponible:
            raise _no_disponible() from None
        if len(activas) != 1:
            return tuple(m.codigo for m in CATALOGO if m.base)
        actual = activas[0]
    return de_entidad(actual.id)


def exigir(codigo: str) -> None:
    if codigo not in contratados():
        raise problema(
            403,
            "MODULO_NO_CONTRATADO",
            "La entidad no tiene contratado este módulo.",
        )


def require_modulo(codigo: str) -> Callable[..., None]:
    """Para `include_router`: resuelve primero la sesión, así ya hay entidad."""
    if codigo not in POR_CODIGO:
        raise ValueError(f"Módulo no válido: {codigo}")

    def verificar(_usuario: UsuarioActual) -> None:
        exigir(codigo)

    verificar.modulo = codigo  # type: ignore[attr-defined]
    return verificar
