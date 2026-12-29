"""PAR-I03 (#865) · Datos comunes a todas las cooperativas: feriados nacionales e índices
oficiales. Los cambia un administrador de plataforma (docs/AIS-01-multientidad.md, §3)."""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.database import entidad
from app.core.database.db import get_engine
from app.modules.plataforma import repository as plataforma

logger = logging.getLogger(__name__)


class _ImpideOtra(Exception):
    """Una cooperativa distinta de la que está en curso no admite el cambio."""

    def __init__(self, id_entidad: int, motivo: HTTPException) -> None:
        self.id_entidad = id_entidad
        self.motivo = motivo


@contextmanager
def transaccion(conn: Connection) -> Iterator[None]:
    """`conn.begin()`; si otra cooperativa impide el cambio, revierte y responde el
    motivo con el nombre de ella. El código es otro: el motivo no está en la propia."""
    try:
        with conn.begin():
            yield
    except _ImpideOtra as exc:
        detalle: Any = exc.motivo.detail
        raise problema(
            exc.motivo.status_code,
            "OTRA_COOPERATIVA_LO_IMPIDE",
            f"{_nombre(exc.id_entidad)}: {detalle['message']}",
        ) from None


def en_cada_cooperativa(
    conn: Connection, llevar: Callable[[entidad.Entidad], None]
) -> None:
    """Corre `llevar` en cada cooperativa dentro de `transaccion`. Si varias lo impiden,
    primero se informa el motivo de la que está en curso."""
    propia = entidad.id_actual()
    impide: _ImpideOtra | None = None

    def una(actual: entidad.Entidad) -> None:
        nonlocal impide
        if impide is not None and actual.id != propia:
            return
        try:
            llevar(actual)
        except HTTPException as exc:
            if actual.id == propia:
                raise
            impide = _ImpideOtra(actual.id, exc)

    try:
        entidad.recorrer_en_transaccion(conn, una)
    except entidad.RegistroNoDisponible:
        raise problema(
            503,
            "COOPERATIVAS_NO_DISPONIBLES",
            "No se pudo leer el registro de cooperativas. Intente de nuevo.",
        ) from None
    if impide is not None:
        raise impide


def _nombre(id_entidad: int) -> str:
    try:
        with get_engine("seguridad").connect() as conn:
            fila = plataforma.obtener(conn, id_entidad)
    except SQLAlchemyError as exc:
        logger.warning("comunes: sin leer el nombre tipo=%s", type(exc).__name__)
        fila = None
    return fila["Nombre"] if fila else "Otra cooperativa"
