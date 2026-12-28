"""Administrador de plataforma: quien registra y administra las entidades.

Vive en SeguridadDB (`Seguridad.AdministradorPlataforma`) y se concede solo por script:
no es un rol de WorkOS ni un permiso, así que ni el ADMIN de una cooperativa ni el
editor de funciones lo otorgan. Se consulta en cada petición: retirarlo surte efecto ya.
"""

import logging

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.security.auth import Usuario, UsuarioActual

logger = logging.getLogger(__name__)

# SQLSTATE de tabla inexistente: la migración aún no está aplicada
_SIN_TABLA = "42S02"
_CONSULTA = text(
    "SELECT 1 FROM Seguridad.AdministradorPlataforma WHERE UsuarioID = :id"
)


def _consultar(id_usuario: int) -> bool:
    try:
        with get_engine("seguridad").connect() as conn:
            return conn.scalar(_CONSULTA, {"id": id_usuario}) == 1
    except SQLAlchemyError as exc:
        argumentos = getattr(getattr(exc, "orig", None), "args", ())
        if argumentos and argumentos[0] == _SIN_TABLA:
            return False
        raise


def _no_disponible() -> HTTPException:
    return problema(
        503,
        "AUTORIZACION_NO_DISPONIBLE",
        "No se pudo comprobar el permiso. Intente de nuevo.",
    )


def es_administrador(usuario: Usuario) -> bool:
    """Para /auth/me: si no se puede leer, no lo es (solo decide qué muestra el front)."""
    return es_administrador_id(usuario.interno())


def es_administrador_id(id_interno: int | None) -> bool:
    """Para decidir qué se ofrece; para autorizar, `exigir_administrador_plataforma`."""
    if id_interno is None:
        return False
    try:
        return _consultar(id_interno)
    except SQLAlchemyError as exc:
        logger.warning("plataforma: sin leer la concesión tipo=%s", type(exc).__name__)
        return False


def impedir_cambio_de_administrador(id_destino: int, id_actor: int) -> None:
    """La concesión va con el UsuarioID: quien cambie el correo o el estado de su titular
    podría quedarse con ella. Solo el propio titular puede; 503 si no se puede comprobar."""
    if id_destino == id_actor:
        return
    try:
        concedido = _consultar(id_destino)
    except SQLAlchemyError as exc:
        logger.warning("plataforma: sin leer la concesión tipo=%s", type(exc).__name__)
        raise _no_disponible() from None
    if concedido:
        raise problema(
            403,
            "ADMINISTRADOR_PLATAFORMA_PROTEGIDO",
            "No puede cambiar el correo ni el estado de un administrador de plataforma.",
        )


def exigir_administrador_plataforma(id_interno: int | None) -> None:
    """403 sin la concesión; 503 si no se puede comprobar."""
    try:
        concedido = id_interno is not None and _consultar(id_interno)
    except SQLAlchemyError as exc:
        logger.warning("plataforma: sin leer la concesión tipo=%s", type(exc).__name__)
        raise _no_disponible() from None
    if not concedido:
        raise problema(403, "SIN_PERMISO", "No tiene permiso para esta operación.")


def require_administrador_plataforma(usuario: UsuarioActual) -> Usuario:
    """403 sin la concesión; 503 si no se puede comprobar."""
    exigir_administrador_plataforma(usuario.interno())
    return usuario
