"""Activar o desactivar una caja física (ventanilla). Solo ADMIN; auditado antes/después."""

from collections.abc import Callable
from typing import Annotated

from pydantic import ConfigDict, StringConstraints
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.core.api.schemas import CamelModel
from app.modules.aprobaciones.auditoria import ContextoAuditoria, encolar
from app.modules.aprobaciones.identidad import Actor

EVENTO = "CAJ_CAJA_ESTADO"
TABLA = "Caja.CajaFisica"

Motivo = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=5,
        max_length=300,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]


class CajaEstadoEntrada(CamelModel):
    """Motivo obligatorio solo al desactivar (se valida en el servicio)."""

    model_config = ConfigDict(extra="forbid", validate_by_name=False)

    activa: bool
    motivo: Motivo | None = None


class CajaEstadoResultado(CamelModel):
    id_caja_fisica: int
    id_agencia: str
    codigo_caja: str
    activa: bool
    activa_anterior: bool


def cambiar(
    conn: Connection,
    id_caja: int,
    datos: CajaEstadoEntrada,
    actor: Actor,
    contexto: ContextoAuditoria,
    agencia_permitida: Callable[[str], object],
) -> CajaEstadoResultado:
    if not datos.activa and not datos.motivo:
        raise problema(
            422, "MOTIVO_REQUERIDO", "Indique el motivo para desactivar la caja."
        )
    try:
        with conn.begin():
            caja = (
                conn.execute(
                    text("""
                    SELECT IdCajaFisica, IdAgencia, CodigoCaja, Estado
                    FROM Caja.CajaFisica WITH (UPDLOCK, HOLDLOCK)
                    WHERE IdCajaFisica = :id
                    """),
                    {"id": id_caja},
                )
                .mappings()
                .first()
            )
            if caja is None:
                raise problema(404, "CAJA_FISICA_NO_ENCONTRADA", "La caja no existe.")
            agencia = caja["IdAgencia"].strip()
            agencia_permitida(agencia)
            anterior = bool(caja["Estado"])
            resultado = CajaEstadoResultado(
                id_caja_fisica=id_caja,
                id_agencia=agencia,
                codigo_caja=caja["CodigoCaja"].strip(),
                activa=datos.activa,
                activa_anterior=anterior,
            )
            if anterior == datos.activa:
                return resultado
            if datos.activa:
                _validar_activacion(conn, agencia)
            else:
                _validar_baja(conn, id_caja)
            conn.execute(
                text("""
                    UPDATE Caja.CajaFisica
                    SET Estado = :estado, DescripcionEstado = :descripcion
                    WHERE IdCajaFisica = :id
                """),
                {
                    "estado": datos.activa,
                    "descripcion": datos.motivo[:150]
                    if not datos.activa and datos.motivo
                    else None,
                    "id": id_caja,
                },
            )
            encolar(
                conn,
                EVENTO,
                actor,
                None,
                agencia,
                contexto,
                cambios={
                    "antes": {"activa": anterior},
                    "despues": {"activa": datos.activa},
                    "codigoCaja": resultado.codigo_caja,
                    "motivo": datos.motivo,
                },
                tabla=TABLA,
                objetivo=str(id_caja),
            )
    except DBAPIError as exc:
        raise traducir_error_bd(exc) from None
    return resultado


def _validar_activacion(conn: Connection, agencia: str) -> None:
    estado = conn.execute(
        text(
            "SELECT Estado FROM Organizacion.Agencia WITH (UPDLOCK, HOLDLOCK) "
            "WHERE IdAgencia = :a"
        ),
        {"a": agencia},
    ).scalar_one_or_none()
    if estado != "A":
        raise problema(
            409,
            "AGENCIA_INACTIVA",
            "Active primero la agencia para reactivar sus cajas.",
        )


def _validar_baja(conn: Connection, id_caja: int) -> None:
    if conn.execute(
        text(
            "SELECT 1 FROM Caja.JornadasCaja "
            "WHERE IdCajaFisica = :id AND Estado = 'ABIERTA'"
        ),
        {"id": id_caja},
    ).first():
        raise problema(
            409,
            "CAJA_CON_JORNADA",
            "La caja tiene una jornada abierta: ciérrela antes de desactivarla.",
        )
    if conn.execute(
        text("""
            SELECT 1 FROM Caja.SolicitudDotacion AS s
            JOIN Caja.JornadasCaja AS j ON j.IdJornadaCaja = s.IdJornada
            WHERE j.IdCajaFisica = :id AND s.Estado = 'PENDIENTE'
        """),
        {"id": id_caja},
    ).first():
        raise problema(
            409,
            "CAJA_CON_EFECTIVO",
            "La caja tiene una dotación de efectivo pendiente: resuélvala antes de desactivarla.",
        )
