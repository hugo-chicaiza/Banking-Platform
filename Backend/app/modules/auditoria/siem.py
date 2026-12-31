"""Emisor desacoplado. El receptor local usa (entidad, evento) como clave idempotente."""

import sqlite3
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import Connection, text

from app.core.database.entidad import id_actual


def receptor(archivo: Path, entidad: int, evento: int, resultado: str) -> None:
    db = sqlite3.connect(archivo)
    try:
        with db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS recepcion(entidad INTEGER, evento INTEGER, resultado TEXT, PRIMARY KEY(entidad,evento))"
            )
            db.execute(
                "INSERT INTO recepcion VALUES(?,?,?) ON CONFLICT(entidad,evento) DO NOTHING",
                (entidad, evento, resultado),
            )
    finally:
        db.close()


def enviar(conn: Connection, destino: Callable[[int, int, str], None]) -> int:
    """Una transacción por lote. El reenvío tras caída no duplica la recepción."""
    e = id_actual()
    param = {"e": e}
    conn.execute(
        text("""
    INSERT Seguridad.EntregaSiem(IdEntidad,Evento)
    SELECT TOP (500) :e,a.AuditoriaID FROM Auditoria.vw_Bitacora a
    WHERE NOT EXISTS(SELECT 1 FROM Seguridad.EntregaSiem q WITH(UPDLOCK,HOLDLOCK)
      WHERE q.IdEntidad=:e AND q.Evento=a.AuditoriaID)
    ORDER BY a.AuditoriaID"""),
        param,
    )
    filas = conn.execute(
        text("""SELECT TOP (500) q.Evento,a.Resultado
       FROM Seguridad.EntregaSiem q WITH(UPDLOCK,HOLDLOCK)
       JOIN Auditoria.vw_Bitacora a ON a.AuditoriaID=q.Evento
       WHERE q.IdEntidad=:e AND q.EnviadoUTC IS NULL ORDER BY q.Evento"""),
        param,
    ).all()
    enviados = 0
    for evento, resultado in filas:
        ok = 1
        try:
            destino(e, evento, "Exitoso" if resultado == "Exitoso" else "Fallido")
        except (OSError, sqlite3.Error):
            ok = 0
        conn.execute(
            text("""UPDATE Seguridad.EntregaSiem SET Intentos=Intentos+1,
            EnviadoUTC=CASE WHEN :ok=1 THEN SYSUTCDATETIME() END
            WHERE IdEntidad=:e AND Evento=:evento"""),
            {"e": e, "evento": evento, "ok": ok},
        )
        if not ok:
            break
        enviados += 1
    if conn.scalar(
        text(
            "SELECT COUNT_BIG(*) FROM Seguridad.EntregaSiem WHERE IdEntidad=:e AND EnviadoUTC IS NULL"
        ),
        param,
    ):
        import logging

        logging.getLogger(__name__).warning("SIEM pendiente para entidad %s", e)
    return enviados
