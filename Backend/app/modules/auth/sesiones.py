"""Límites locales de una sesión autenticada por el proveedor."""

from datetime import datetime, timedelta
from hashlib import sha256
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.modules.auth import repository
from app.modules.parametros.general import valor

MotivoLimite = Literal["Inactividad", "Maximo"]


def motivo_limite(
    inicio: datetime, actividad: datetime, ahora: datetime, minutos: int, horas: int
) -> MotivoLimite | None:
    if ahora - inicio >= timedelta(hours=horas):
        return "Maximo"
    if ahora - actividad >= timedelta(minutes=minutos):
        return "Inactividad"
    return None


def limites_sesion() -> tuple[int, int]:
    fecha = datetime.now(ZoneInfo("America/Guayaquil")).date()
    with get_engine("cooperativa").connect() as coop:
        minutos = valor(coop, "SES_INACTIVIDAD_MIN", fecha)
        horas = valor(coop, "SES_DURACION_MAX_H", fecha)
    if type(minutos) is not int or type(horas) is not int or minutos <= 0 or horas <= 0:
        raise problema(
            503, "PARAMETRO_INVALIDO", "No se pudo comprobar el límite de sesión."
        )
    return min(minutos, 15), min(horas, 12)


def comprobar_actividad(sid: str) -> MotivoLimite | None:
    minutos, horas = limites_sesion()
    huella = sha256(sid.encode()).digest()
    params = {"huella": huella}
    with get_engine("seguridad").begin() as conn:
        actividad = conn.execute(
            text("""
                SELECT InicioUTC, UltimaActividadUTC, MotivoVencimiento
                FROM Seguridad.SesionActividad
                WITH (UPDLOCK, HOLDLOCK) WHERE HuellaSesion=:huella
            """),
            params,
        ).one_or_none()
        ahora = conn.execute(text("SELECT SYSUTCDATETIME()")).scalar_one()
        if actividad is None:
            conn.execute(
                text("""
                    INSERT Seguridad.SesionActividad (HuellaSesion, InicioUTC, UltimaActividadUTC)
                    VALUES (:huella, :ahora, :ahora)
                """),
                {**params, "ahora": ahora},
            )
            return None
        if actividad.MotivoVencimiento is not None:
            return actividad.MotivoVencimiento
        limite = motivo_limite(
            actividad.InicioUTC, actividad.UltimaActividadUTC, ahora, minutos, horas
        )
        if limite is not None:
            conn.execute(
                text("""
                    UPDATE Seguridad.SesionActividad SET MotivoVencimiento=:motivo
                    WHERE HuellaSesion=:huella
                """),
                {**params, "motivo": limite},
            )
            repository.invalidar_sesion(conn, huella, limite)
            return limite
        conn.execute(
            text("""
                UPDATE Seguridad.SesionActividad SET UltimaActividadUTC=:ahora
                WHERE HuellaSesion=:huella AND UltimaActividadUTC<:ahora
            """),
            {**params, "ahora": ahora},
        )
        return None
