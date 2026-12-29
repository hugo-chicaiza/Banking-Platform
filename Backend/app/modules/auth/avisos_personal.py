"""Salida transaccional para NOT #836, #837 y #844. Solo referencias locales."""

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from importlib import import_module
from importlib.util import find_spec

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database.db import get_engine
from app.core.database.entidad import actual, id_actual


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
    "Bloqueo": "Tu cuenta se ha bloqueado temporalmente por intentos fallidos.",
    "Intento": "Se detectó un intento fallido de acceso a tu cuenta.",
    "Factor": "Se registró un cambio en tus factores de autenticación.",
    "Baja": "Se desactivó tu acceso.",
    "InactividadOVencimiento": "Tu acceso ha caducado o se desactivó por inactividad.",
}


def enviar_pendientes(evento: str | None = None) -> int:
    """Conserva pendientes si NOT no está disponible. Devuelve fallos de encolado."""
    destino = actual()
    if destino is None or find_spec("app.modules.notificaciones") is None:
        return 0
    servicio = import_module("app.modules.notificaciones.service")
    modelo = import_module("app.modules.notificaciones.modelos")
    with get_engine("seguridad").connect() as conn:
        lote = pendientes(conn, evento)
    errores = 0
    for aviso in lote:
        if aviso.entidad != destino.id:
            raise ValueError("Aviso de otra entidad")
        clave = sha256(aviso.evento.encode()).hexdigest()
        mensaje = modelo.Aviso(
            clave=f"SEG:{aviso.entidad}:{clave}",
            evento="SEG_PERSONAL",
            categoria="SEGURIDAD",
            id_usuario=aviso.usuario,
            asunto="Seguridad de tu cuenta",
            texto=_MENSAJES.get(aviso.tipo, "Se actualizaron los datos de tu cuenta.")
            + " Si no lo reconoces, contacta con soporte.",
        )
        try:
            with get_engine("cooperativa").begin() as coop:
                envio = servicio.encolar(coop, mensaje)
            # Si falla esta segunda transacción, la misma clave recupera el envío.
            with get_engine("seguridad").begin() as seg:
                confirmado = confirmar_encolado(seg, aviso)
        except (SQLAlchemyError, HTTPException):
            errores += 1
            continue
        if confirmado:
            servicio.despachar(destino, envio)
    return errores
