"""Salida transaccional para NOT #836, #837 y #844. Solo referencias locales."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, text

from app.core.database.entidad import id_actual


@dataclass(frozen=True)
class AvisoPersonal:
    entidad: int
    evento: str
    usuario: int
    tipo: str
    ocurrido_utc: datetime


def pendientes(conn: Connection) -> list[AvisoPersonal]:
    """NOT debe deduplicar por (entidad, evento) y confirmar en la misma transacción."""
    return [
        AvisoPersonal(*fila)
        for fila in conn.execute(
            text("""
        SELECT TOP (100) IdEntidad,Evento,UsuarioID,Tipo,COALESCE(OrigenUTC,CreadoUTC)
        FROM Seguridad.EventoPersonal WITH (UPDLOCK)
        WHERE IdEntidad=:e AND Avisado=0 ORDER BY CreadoUTC,Evento
    """),
            {"e": id_actual()},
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
