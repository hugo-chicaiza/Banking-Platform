"""Salida transaccional para NOT #836, #837 y #844. Solo referencias locales."""

import logging
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database.db import get_engine
from app.core.database.entidad import actual, id_actual
from app.core.trazabilidad import log_evento
from app.modules.notificaciones import eventos
from app.modules.notificaciones.modelos import DESFASE

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AvisoPersonal:
    entidad: int
    evento: str
    usuario: int
    tipo: str
    ocurrido_utc: datetime


def pendientes(conn: Connection, evento: str | None = None) -> list[AvisoPersonal]:
    """Leer sin mantener bloqueos durante llamadas a Cooperativa."""
    return [
        AvisoPersonal(*fila)
        for fila in conn.execute(
            text("""
        SELECT TOP (100) IdEntidad,Evento,UsuarioID,Tipo,COALESCE(OrigenUTC,CreadoUTC)
        FROM Seguridad.EventoPersonal
        WHERE IdEntidad=:e AND Avisado=0 AND (:evento IS NULL OR Evento=:evento) ORDER BY CreadoUTC,Evento
    """),
            {"e": id_actual(), "evento": evento},
        )
    ]


def confirmar_encolado(conn: Connection, aviso: AvisoPersonal) -> bool:
    """Solo tras insertar en la cola durable NOT. La entrega la acredita NOT."""
    if aviso.entidad != id_actual():
        raise ValueError("Aviso de otra entidad")
    return (
        conn.execute(
            text("""
        UPDATE Seguridad.EventoPersonal SET Avisado=1 WHERE IdEntidad=:e AND Evento=:evento
        AND UsuarioID=:u AND Avisado=0"""),
            {"e": aviso.entidad, "evento": aviso.evento, "u": aviso.usuario},
        ).rowcount
        == 1
    )


_MENSAJES = {
    "Bloqueo": "Su cuenta se bloqueó temporalmente por intentos fallidos.",
    "Intento": "Se detectó un intento fallido de acceso a su cuenta.",
    "SegundoFactor": (
        "Alguien superó el primer paso del acceso a su cuenta, pero falló la "
        "verificación en dos pasos."
    ),
    "AccesoInusual": "Se detectó un acceso inusual a su cuenta.",
    "Factor": "Se registró un cambio en su verificación en dos pasos.",
    "FactorAgregado": "Se agregó un método de verificación en dos pasos a su cuenta.",
    "FactorRetirado": "Se quitó un método de verificación en dos pasos de su cuenta.",
    "ClaveCambiada": "Se cambió la clave de su cuenta.",
    "Baja": "Se desactivó su acceso.",
    "InactividadOVencimiento": "Su acceso caducó o se desactivó por inactividad.",
}


def _hecho(aviso: AvisoPersonal) -> str:
    mensaje = _MENSAJES.get(aviso.tipo, "Se actualizaron los datos de su cuenta.")
    return f"{mensaje} Fecha: {aviso.ocurrido_utc - DESFASE:%d/%m/%Y a las %H:%M}."


def enviar_pendientes(evento: str | None = None) -> int:
    """Guarda en la cola de avisos lo pendiente, que sale al confirmar. Devuelve cuántos
    fallaron: siguen pendientes y la próxima corrida los recupera con la misma clave."""
    destino = actual()
    if destino is None:
        return 0
    with get_engine("seguridad").connect() as conn:
        lote = pendientes(conn, evento)
    errores = 0
    for aviso in lote:
        if aviso.entidad != destino.id:
            raise ValueError("Aviso de otra entidad")
        clave = sha256(aviso.evento.encode()).hexdigest()
        try:
            with get_engine("cooperativa").begin() as coop:
                eventos.acceso_personal(
                    coop, f"SEG:{aviso.entidad}:{clave}", _hecho(aviso), aviso.usuario
                )
            with get_engine("seguridad").begin() as seg:
                confirmar_encolado(seg, aviso)
        except (SQLAlchemyError, HTTPException) as exc:
            errores += 1
            log_evento(
                logger,
                "SEG_AVISO_SIN_GUARDAR",
                nivel=logging.ERROR,
                usuario=aviso.usuario,
                tipo=type(exc).__name__,
            )
    return errores
