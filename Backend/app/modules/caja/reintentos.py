"""Ventanilla sobre el almacén común de idempotencia (`transacciones.idempotencia`).

Aquí queda lo propio del canal: la huella del cuerpo de ventanilla, el comprobante y los
rechazos de cuentas inexistentes, que no tienen fila en Transaccion.
"""

import json
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.aprobaciones.congelacion import congelar
from app.modules.caja.schemas import Comprobante, OperacionVentanilla, peticion_estable
from app.modules.transacciones import idempotencia


def huella_peticion(datos: OperacionVentanilla) -> bytes:
    contenido = peticion_estable(datos)
    del contenido["registro_unico"]
    return congelar(contenido).huella


def recuperar(
    conn: Connection, id_transaccion: int, huella: bytes
) -> Comprobante | None:
    contenido = idempotencia.recuperar(conn, id_transaccion, huella)
    return None if contenido is None else Comprobante.model_validate_json(contenido)


def guardar(conn: Connection, resultado: Comprobante, huella: bytes) -> None:
    idempotencia.guardar(
        conn,
        resultado.id_transaccion,
        huella,
        resultado.model_dump_json(round_trip=True),
    )


def guardar_rechazo(
    conn: Connection, id_transaccion: int, huella: bytes, error: HTTPException
) -> None:
    idempotencia.guardar_rechazo(conn, id_transaccion, huella, error)


def recuperar_sin_cuenta(
    conn: Connection,
    clave: str,
    huella: bytes,
    agencia: str,
    jornada: int,
    cajero: int,
    tipo: str,
) -> None:
    fila = (
        conn.execute(
            text("""
            SELECT Huella,IdAgencia,IdJornada,IdCajero,TipoTransaccion,Resultado
            FROM Transacciones.RechazoVentanillaSinCuenta
            WHERE ClaveIdempotencia=:clave
            """),
            {"clave": clave},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        return
    if (
        bytes(fila["Huella"]) != huella
        or fila["IdAgencia"].strip() != agencia
        or fila["IdJornada"] != jornada
        or fila["IdCajero"] != cajero
        or fila["TipoTransaccion"] != tipo
    ):
        raise problema(
            409, "REGISTRO_UNICO_REUTILIZADO", "La clave ya se uso en otra operacion."
        )
    resultado = json.loads(fila["Resultado"])
    raise HTTPException(resultado["estado"], resultado["detalle"])


def guardar_sin_cuenta(
    conn: Connection,
    datos: OperacionVentanilla,
    huella: bytes,
    agencia: str,
    jornada: int,
    cajero: int,
    tipo: str,
    fecha: datetime,
    error: HTTPException,
) -> int:
    return int(
        conn.execute(
            text("""
            INSERT Transacciones.RechazoVentanillaSinCuenta (
                ClaveIdempotencia,Huella,CuentaSolicitada,TipoTransaccion,IdAgencia,
                IdJornada,IdCajero,Monto,CodigoRespuesta,FechaHora,Resultado
            )
            OUTPUT inserted.IdRechazo
            VALUES (:clave,:huella,:cuenta,:tipo,:agencia,:jornada,:cajero,:monto,'14',:fecha,:resultado)
            """),
            {
                "clave": datos.registro_unico,
                "huella": huella,
                "cuenta": datos.id_cuenta,
                "tipo": tipo,
                "agencia": agencia,
                "jornada": jornada,
                "cajero": cajero,
                "monto": datos.monto,
                "fecha": fecha,
                "resultado": json.dumps(
                    {"estado": error.status_code, "detalle": error.detail}
                ),
            },
        ).scalar_one()
    )
