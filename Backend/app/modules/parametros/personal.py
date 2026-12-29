"""Límites institucionales de SEG-011/012. Las vigencias las resuelve E0-09."""

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.api.errors import problema

INTENTOS = "SEG_INTENTOS_MAX"
BLOQUEO = "SEG_BLOQUEO_MIN"
DESUSO = "SEG_DESUSO_DIAS"
INACTIVIDAD = "SES_INACTIVIDAD_MIN"
LIMITES = {
    INTENTOS: (1, 6, 5),
    BLOQUEO: (30, 32767, 30),
    DESUSO: (1, 90, 90),
    INACTIVIDAD: (5, 15, 15),
}


def validar(clave: str, dato: object) -> int:
    minimo, maximo, _ = LIMITES[clave]
    if type(dato) is not int or not minimo <= dato <= maximo:
        raise problema(
            422,
            "POLITICA_PERSONAL_INVALIDA",
            f"Se requiere un entero entre {minimo} y {maximo}.",
        )
    return dato


def vigente(conn: Connection, clave: str) -> int | None:
    from app.modules.parametros.general import valor_vigente

    hoy = datetime.now(ZoneInfo("America/Guayaquil")).date()
    try:
        _, dato = valor_vigente(conn, clave, hoy)
    except HTTPException as exc:
        if (
            clave != INACTIVIDAD
            and exc.status_code == 404
            and isinstance(exc.detail, dict)
            and exc.detail.get("code") == "VALOR_NO_DISPONIBLE"
        ):
            # Hasta la primera aprobación rigen los valores ya aplicados por 1002.
            return None
        raise
    if clave == INACTIVIDAD and type(dato) is int:
        # Compatibilidad con el límite histórico 60. Ninguna sesión puede superar 15.
        dato = min(dato, 15)
    return validar(clave, dato)


def leer(*claves: str) -> tuple[int | None, ...]:
    from app.core.database.db import get_engine

    with get_engine("cooperativa").connect() as conn:
        return tuple(vigente(conn, clave) for clave in claves)
