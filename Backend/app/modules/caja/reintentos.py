"""Resultado inmutable de una operación de ventanilla registrada."""

import json

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.aprobaciones.congelacion import congelar
from app.modules.caja.schemas import Comprobante, OperacionVentanilla


def huella_peticion(datos: OperacionVentanilla) -> bytes:
    contenido = datos.model_dump(mode="json", exclude={"registro_unico", "monto"})
    contenido["monto"] = f"{datos.monto:.2f}"
    return congelar(contenido).huella


def recuperar(
    conn: Connection, id_transaccion: int, huella: bytes
) -> Comprobante | None:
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
        raise problema(
            409,
            "REGISTRO_UNICO_REUTILIZADO",
            "El registroUnico ya se usó con datos diferentes.",
        )
    resultado = json.loads(fila["Comprobante"])
    if "rechazo" in resultado:
        rechazo = resultado["rechazo"]
        raise HTTPException(rechazo["estado"], rechazo["detalle"])
    return Comprobante.model_validate(resultado)


def guardar(conn: Connection, resultado: Comprobante, huella: bytes) -> None:
    _guardar(
        conn,
        resultado.id_transaccion,
        huella,
        resultado.model_dump_json(round_trip=True),
    )


def guardar_rechazo(
    conn: Connection, id_transaccion: int, huella: bytes, error: HTTPException
) -> None:
    resultado = json.dumps(
        {"rechazo": {"estado": error.status_code, "detalle": error.detail}}
    )
    _guardar(conn, id_transaccion, huella, resultado)


def _guardar(
    conn: Connection, id_transaccion: int, huella: bytes, resultado: str
) -> None:
    conn.execute(
        text("""
            INSERT Transacciones.ReintentoVentanilla (IdTransaccion,Huella,Comprobante)
            VALUES (:id,:huella,:comprobante)
        """),
        {
            "id": id_transaccion,
            "huella": huella,
            "comprobante": resultado,
        },
    )
