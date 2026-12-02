"""Idempotencia de operaciones de dinero, común a todos los canales (E7-01).

- La clave la envía el canal (`registroUnico` en ventanilla) y es única por canal:
  `Transaccion.ClaveIdempotencia` con índice único (IdCanal, ClaveIdempotencia).
- La huella SHA-256 del contenido validado y el resultado inmutable se guardan juntos en
  `Transacciones.ReintentoVentanilla` (nombre histórico: la tabla ya está desplegada y no
  depende del canal; su llave es IdTransaccion). Huella y resultado nacen y se leen juntos,
  por eso la huella no se duplica en `Transaccion`.
- Misma clave y misma huella: se devuelve el primer resultado, también si fue un rechazo.
  Misma clave y otra huella: 409 `REGISTRO_UNICO_REUTILIZADO`.
"""

import json

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema


def reutilizada() -> HTTPException:
    return problema(
        409,
        "REGISTRO_UNICO_REUTILIZADO",
        "El registroUnico ya se usó con datos diferentes.",
    )


def recuperar(conn: Connection, id_transaccion: int, huella: bytes) -> str | None:
    """Resultado guardado (JSON) o None si la transacción no tiene huella.

    Lanza el rechazo original si la operación se rechazó, y 409 si la huella difiere.
    """
    fila = (
        conn.execute(
            text("""
            SELECT Huella, Comprobante FROM Transacciones.ReintentoVentanilla
            WHERE IdTransaccion=:id
        """),
            {"id": id_transaccion},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        return None
    if bytes(fila["Huella"]) != huella:
        raise reutilizada()
    contenido = str(fila["Comprobante"])
    resultado = json.loads(contenido)
    if isinstance(resultado, dict) and "rechazo" in resultado:
        rechazo = resultado["rechazo"]
        raise HTTPException(rechazo["estado"], rechazo["detalle"])
    return contenido


def guardar(
    conn: Connection, id_transaccion: int, huella: bytes, resultado: str
) -> None:
    conn.execute(
        text("""
            INSERT Transacciones.ReintentoVentanilla (IdTransaccion,Huella,Comprobante)
            VALUES (:id,:huella,:comprobante)
        """),
        {"id": id_transaccion, "huella": huella, "comprobante": resultado},
    )


def guardar_rechazo(
    conn: Connection, id_transaccion: int, huella: bytes, error: HTTPException
) -> None:
    guardar(
        conn,
        id_transaccion,
        huella,
        json.dumps({"rechazo": {"estado": error.status_code, "detalle": error.detail}}),
    )
