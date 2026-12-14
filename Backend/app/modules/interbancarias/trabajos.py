"""Cola durable en CooperativaDB. La toma nunca abarca una llamada a otra base."""

import json
from dataclasses import dataclass
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.interbancarias.modelos import Intencion, TipoTrabajo


@dataclass(frozen=True)
class Trabajo:
    id: int
    tipo: TipoTrabajo
    intencion: Intencion
    token: str
    intentos: int
    huella: bytes


def encolar(conn: Connection, intencion: Intencion, tipo: TipoTrabajo) -> int:
    params = intencion.parametros() | {"tipo": tipo}
    previo = (
        conn.execute(
            text("""
                SELECT IdTrabajo,Huella FROM Transacciones.InterbancariaTrabajo WITH (UPDLOCK,HOLDLOCK)
                WHERE IdOrganizacion=:org AND Correlacion=:correlacion AND Tipo=:tipo
            """),
            params,
        )
        .mappings()
        .one_or_none()
    )
    if previo is not None:
        if bytes(previo["Huella"]) != params["huella"]:
            raise problema(
                409, "CORRELACION_INCOMPATIBLE", "El trabajo tiene otro contenido."
            )
        return int(previo["IdTrabajo"])
    return int(
        conn.execute(
            text("""
                INSERT Transacciones.InterbancariaTrabajo
                    (IdOrganizacion,IdAgencia,Correlacion,Tipo,Operacion,TipoObjetivo,IdObjetivo,Actor,FechaNegocio,
                     Contenido,Huella,Obligacion)
                OUTPUT inserted.IdTrabajo
                VALUES (:org,:agencia,:correlacion,:tipo,:operacion,:tipo_objetivo,:objetivo,:actor,:fecha,
                        :contenido,:huella,:obligacion)
            """),
            params,
        ).scalar_one()
    )


def tomar(conn: Connection, organizacion: str, segundos: int) -> Trabajo | None:
    if segundos <= 0:
        raise ValueError("La toma debe tener un plazo positivo.")
    token = str(uuid4())
    fila = (
        conn.execute(
            text("""
                ;WITH proximo AS (
                    SELECT TOP(1) * FROM Transacciones.InterbancariaTrabajo WITH (UPDLOCK,HOLDLOCK)
                    WHERE IdOrganizacion=:org
                      AND ((Estado='Pendiente' AND ProximaUtc<=SYSUTCDATETIME())
                           OR (Estado='EnCurso' AND VenceUtc<=SYSUTCDATETIME()))
                    ORDER BY ProximaUtc,IdTrabajo
                )
                UPDATE proximo SET Estado='EnCurso',Token=:token,VenceUtc=DATEADD(second,:segundos,SYSUTCDATETIME()),
                    FechaActualizacion=SYSUTCDATETIME()
                OUTPUT inserted.*
            """),
            {"org": organizacion, "token": token, "segundos": segundos},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        return None
    return Trabajo(
        int(fila["IdTrabajo"]),
        cast(TipoTrabajo, fila["Tipo"]),
        Intencion(
            fila["IdOrganizacion"],
            fila["IdAgencia"],
            UUID(str(fila["Correlacion"])),
            fila["Operacion"],
            fila["TipoObjetivo"],
            fila["IdObjetivo"],
            fila["Actor"],
            fila["FechaNegocio"],
            cast(dict[str, Any], json.loads(fila["Contenido"])),
            bool(fila["Obligacion"]),
        ),
        token,
        int(fila["Intentos"]),
        bytes(fila["Huella"]),
    )


def vigente(conn: Connection, trabajo: Trabajo) -> bool:
    return (
        conn.scalar(
            text("""
                SELECT IdTrabajo FROM Transacciones.InterbancariaTrabajo WITH (UPDLOCK,HOLDLOCK)
                WHERE IdOrganizacion=:org AND IdTrabajo=:id AND Estado='EnCurso' AND Token=:token
            """),
            {
                "org": trabajo.intencion.organizacion,
                "id": trabajo.id,
                "token": trabajo.token,
            },
        )
        is not None
    )


def resolver(
    conn: Connection,
    trabajo: Trabajo,
    *,
    estado: Literal["Pendiente", "Revision", "Hecho"],
    resultado: str | None = None,
    solicitud: int | None = None,
    codigo: str | None = None,
    demora: int = 0,
    fallo: bool = False,
) -> bool:
    cambio = conn.execute(
        text("""
            UPDATE Transacciones.InterbancariaTrabajo
               SET Estado=:estado, Resultado=:resultado, IdSolicitud=:solicitud, CodigoError=:codigo,
                   Intentos=Intentos+:fallo, ProximaUtc=DATEADD(second,:demora,SYSUTCDATETIME()),
                   Token=NULL,VenceUtc=NULL,FechaActualizacion=SYSUTCDATETIME()
             WHERE IdOrganizacion=:org AND IdTrabajo=:id AND Estado='EnCurso' AND Token=:token
        """),
        {
            "org": trabajo.intencion.organizacion,
            "id": trabajo.id,
            "token": trabajo.token,
            "estado": estado,
            "resultado": resultado,
            "solicitud": solicitud,
            "codigo": codigo,
            "demora": demora,
            "fallo": int(fallo),
        },
    ).rowcount
    return cambio == 1


def reactivar(
    conn: Connection, trabajo: int, org: str, agencia: str, actor: str, motivo: str
) -> bool:
    """Acción interna. El llamador autoriza al operador antes de abrir la transacción."""
    if not actor.strip() or not motivo.strip():
        raise ValueError("La reactivación requiere actor y motivo.")
    correlacion = conn.execute(
        text("""
            UPDATE Transacciones.InterbancariaTrabajo
              SET Estado='Pendiente',ProximaUtc=SYSUTCDATETIME(),FechaActualizacion=SYSUTCDATETIME()
            OUTPUT inserted.Correlacion
            WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND IdTrabajo=:id AND Estado='Revision'
        """),
        {"org": org, "agencia": agencia, "id": trabajo},
    ).scalar_one_or_none()
    if correlacion is None:
        return False
    conn.execute(
        text("""
            INSERT Transacciones.InterbancariaEvento
                (IdOrganizacion,IdAgencia,TipoObjetivo,IdObjetivo,Evento,EstadoAnterior,EstadoNuevo,Actor,Correlacion,CodigoMotivo)
            VALUES (:org,:agencia,'TRABAJO',:id,'REACTIVADO','Revision','Pendiente',:actor,:correlacion,:motivo)
        """),
        {
            "org": org,
            "agencia": agencia,
            "id": trabajo,
            "actor": actor,
            "correlacion": str(correlacion),
            "motivo": motivo,
        },
    )
    return True
