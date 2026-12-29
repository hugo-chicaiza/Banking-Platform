"""Verificación de la copia PDF emitida y simulación local de entrega."""

from hashlib import sha256
from hmac import compare_digest
from typing import Annotated, Literal

from pydantic import ConfigDict, StringConstraints
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.security.auth import Usuario
from app.core.security.operador import (
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.parametros.campos_adicionales import entidad_sesion
from app.modules.transacciones.service import transaccion_no_encontrada


class VerificarComprobante(CamelModel):
    model_config = ConfigDict(extra="forbid")

    codigo: Annotated[
        str,
        StringConstraints(pattern=r"^[0-9A-Fa-f]{32}$", min_length=32, max_length=32),
    ]
    sha256: Annotated[
        str,
        StringConstraints(pattern=r"^[0-9A-Fa-f]{64}$", min_length=64, max_length=64),
    ]


class Verificacion(CamelModel):
    valido: bool


class EnvioSimulado(CamelModel):
    estado: Literal["SIMULADO"] = "SIMULADO"


_DISPONIBLE = text("""
    SELECT CASE WHEN COL_LENGTH(N'Transacciones.ComprobanteImpresion', N'CodigoVerificacion')
                          = 32
                      AND COL_LENGTH(N'Transacciones.ComprobanteImpresion', N'HashVerificacion')
                          = 32
                THEN 1 ELSE 0 END
""")
_REGISTRAR = text("""
    INSERT Transacciones.ComprobanteImpresion
        (IdEntidad, IdTransaccion, Tipo, ImpresoPor, CodigoVerificacion, HashVerificacion)
    VALUES (:entidad, :id, :tipo, :actor, :codigo, :huella)
""")
_HUELLA = text("""
    SELECT i.HashVerificacion
    FROM Transacciones.ComprobanteImpresion AS i
    JOIN Transacciones.Transaccion AS t
      ON t.IdTransaccion = i.IdTransaccion AND t.IdEntidad = i.IdEntidad
    WHERE i.IdEntidad = :entidad AND t.IdAgencia = :agencia
      AND i.CodigoVerificacion = :codigo
""")
_COPIA_EMITIDA = text("""
    SELECT TOP (1) i.IdImpresion
    FROM Transacciones.ComprobanteImpresion AS i
    JOIN Transacciones.Transaccion AS t
      ON t.IdTransaccion = i.IdTransaccion AND t.IdEntidad = i.IdEntidad
    JOIN Caja.JornadasCaja AS j ON j.IdJornadaCaja = t.IdJornadaCaja
    WHERE i.IdEntidad = :entidad AND t.IdAgencia = :agencia
      AND j.IdAgencia = :agencia AND j.IdUsuario = :actor
      AND i.IdTransaccion = :id AND i.ImpresoPor = :actor
      AND i.CodigoVerificacion IS NOT NULL
    ORDER BY i.IdImpresion DESC
""")


def disponible(conn: Connection) -> bool:
    return conn.execute(_DISPONIBLE).scalar() == 1


def _exigir_instalacion(conn: Connection) -> None:
    if not disponible(conn):
        raise problema(
            503,
            "COMPROBANTE_VERIFICACION_NO_DISPONIBLE",
            "La verificación de comprobantes no está habilitada.",
        )


def registrar_impresion(
    conn: Connection,
    valores: dict[str, int | str],
    codigo: str,
    contenido: bytes,
) -> None:
    conn.execute(
        _REGISTRAR,
        {
            **valores,
            "entidad": entidad_sesion(),
            "codigo": codigo,
            "huella": sha256(contenido).digest(),
        },
    )


def verificar(
    conn: Connection, usuario: Usuario, datos: VerificarComprobante
) -> Verificacion:
    exigir_id_interno(usuario.interno())
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    entidad = entidad_sesion()
    _exigir_instalacion(conn)
    huella = conn.execute(
        _HUELLA,
        {"entidad": entidad, "agencia": agencia, "codigo": datos.codigo.upper()},
    ).scalar_one_or_none()
    # El código desconocido o de otra agencia/entidad comparte la misma respuesta.
    valida = huella is not None and compare_digest(
        bytes(huella), bytes.fromhex(datos.sha256)
    )
    return Verificacion(valido=valida)


def simular_envio(
    conn: Connection, usuario: Usuario, id_transaccion: int, ip: str
) -> EnvioSimulado:
    actor = exigir_id_interno(usuario.interno())
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    entidad = entidad_sesion()
    with conn.begin():
        _exigir_instalacion(conn)
        id_impresion = conn.execute(
            _COPIA_EMITIDA,
            {
                "entidad": entidad,
                "agencia": agencia,
                "actor": actor,
                "id": id_transaccion,
            },
        ).scalar_one_or_none()
        if id_impresion is None:
            raise transaccion_no_encontrada()
        with auditar(
            "TRX_COMPROBANTE_ENVIO_SIMULADO",
            "Transacciones.ComprobanteImpresion",
            usuario,
            ip,
            "Entrega digital simulada",
            str(id_impresion),
        ) as evento:
            evento.confirmar(
                conn, cambios={"idTransaccion": id_transaccion, "estado": "SIMULADO"}
            )
    return EnvioSimulado()
