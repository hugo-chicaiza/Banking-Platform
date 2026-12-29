"""Decisión de refinanciación separada de su eventual aplicación financiera."""

import logging
from datetime import date
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import ConfigDict, StringConstraints
from sqlalchemy import Connection, text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.security.auth import Usuario
from app.modules.aprobaciones import reemplazo
from app.modules.aprobaciones.servicio import Delegacion
from app.modules.creditos import refinanciacion, resolucion


class DecisionRevision(CamelModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["APROBAR", "RECHAZAR"]
    observacion: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]


class ResultadoDecision(refinanciacion.RecepcionRevision):
    aprobaciones: int


logger = logging.getLogger(__name__)
_VOTOS_REVISION = text("""
    SELECT UsuarioID,IdDelegante FROM Credito.CreditoRevisionVoto
    WHERE IdRevision=:revision
""")


def puede_decidir(
    conn: Connection,
    fila: RowMapping,
    *,
    agencia: str,
    usuario: Usuario,
    delegaciones: list[Delegacion] | None,
    nivel: int,
    fecha: date,
) -> bool:
    """PAR-I06: lo que respondería `decidir` a este usuario sobre esta revisión."""
    if delegaciones is None or fila["estado"] != "PENDIENTE":
        return False
    try:
        minimo, _ = resolucion.regla(
            conn, fila["capital"] + fila["interes_capitalizado"], fecha, agencia
        )
        votos = conn.execute(_VOTOS_REVISION, {"revision": fila["id_revision"]}).all()
        ocupados = {v.UsuarioID for v in votos} | {
            v.IdDelegante for v in votos if v.IdDelegante is not None
        }
        resolucion.admite_voto(
            conn,
            fila,
            usuario,
            delegaciones,
            nivel,
            max(fila["NivelRequerido"], minimo),
            ocupados,
        )
    except HTTPException:
        return False
    except SQLAlchemyError:
        logger.warning("credito: no se pudo comprobar puedeDecidir", exc_info=True)
        return False
    return True


def decidir(
    conn: Connection,
    *,
    credito: int,
    revision: int,
    agencia: str,
    actor: int,
    nivel: int,
    fecha: date,
    datos: DecisionRevision,
    usuario: Usuario | None = None,
) -> ResultadoDecision:
    # El orden de bloqueo coincide con la solicitud y con los pagos del crédito.
    refinanciacion._bloquear_credito(conn, credito, agencia)
    fila = (
        conn.execute(
            text("""
        SELECT r.IdRevision,r.Estado,r.CreadoPor,r.IdSolicitud,r.Capital,r.InteresCapitalizado,
               r.VersionPlanOrigen,r.FechaContable,r.NivelRequerido,r.AprobacionesRequeridas,
               s.IdGarante,cl.Identificacion,c.CapitalPendiente
        FROM Credito.CreditoRevisionSolicitud r WITH (UPDLOCK,HOLDLOCK)
        JOIN Credito.Credito c ON c.IdCredito=r.IdCredito
        JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=r.IdSolicitud
        JOIN Clientes.Cliente cl WITH (HOLDLOCK) ON cl.IdCliente=c.IdCliente
        WHERE r.IdCredito=:credito AND r.IdRevision=:revision AND c.IdAgencia=:agencia
        """),
            {"credito": credito, "revision": revision, "agencia": agencia},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "REVISION_NO_ENCONTRADA", "La revisión no existe.")
    if fila["Estado"] != "PENDIENTE":
        raise problema(409, "REVISION_NO_PENDIENTE", "La revisión ya fue decidida.")

    if fila["FechaContable"] != fecha:
        raise problema(
            409,
            "REVISION_FECHA_DESACTUALIZADA",
            "La propuesta corresponde a otra fecha contable. Solicite una nueva revisi?n.",
        )

    resolucion._excluir_participantes(conn, fila, actor, usuario)
    minimo_vigente, votos_vigentes = resolucion.regla(
        conn, fila["Capital"] + fila["InteresCapitalizado"], fecha, agencia
    )
    requerido = max(fila["NivelRequerido"], minimo_vigente)
    requeridas = max(fila["AprobacionesRequeridas"], votos_vigentes)
    if nivel < requerido:
        raise problema(
            403, "NIVEL_INSUFICIENTE", "El nivel no permite decidir esta revisión."
        )

    votos = conn.execute(
        text("""
        SELECT UsuarioID,Decision,NivelJerarquia,IdDelegante
        FROM Credito.CreditoRevisionVoto WITH (UPDLOCK,HOLDLOCK)
        WHERE IdRevision=:revision
        """),
        {"revision": revision},
    ).all()
    ocupados = {v.UsuarioID for v in votos} | {
        v.IdDelegante for v in votos if v.IdDelegante is not None
    }
    delegante = None
    if usuario is not None:
        delegante = reemplazo.puesto_libre(usuario, actor, ocupados)
    elif actor in ocupados:
        raise problema(
            409, "DECISION_DUPLICADA", "El aprobador ya emitió una decisión."
        )

    aprobaciones = sum(
        v.Decision == "APROBAR" and v.NivelJerarquia >= requerido for v in votos
    )
    if datos.decision == "APROBAR":
        documento = refinanciacion._documento_vigente(conn, fila["IdSolicitud"])
        if (
            documento.VersionPlan != fila["VersionPlanOrigen"]
            or fila["CapitalPendiente"] != fila["Capital"]
        ):
            raise problema(
                409,
                "PLAN_REVISION_DESACTUALIZADO",
                "El plan o el saldo cambió. Rechace la revisión y registre una propuesta actualizada.",
            )
        aprobaciones += 1

    conn.execute(
        text("""
        INSERT Credito.CreditoRevisionVoto
            (IdRevision,UsuarioID,NivelJerarquia,Decision,Observacion,IdDelegante)
        VALUES(:revision,:actor,:nivel,:decision,:observacion,:delegante)
        """),
        {
            "revision": revision,
            "actor": actor,
            "nivel": nivel,
            "decision": datos.decision,
            "observacion": datos.observacion,
            "delegante": delegante,
        },
    )
    estado = "PENDIENTE"
    if datos.decision == "RECHAZAR":
        estado = "RECHAZADA"
    elif aprobaciones >= requeridas:
        estado = "PENDIENTE_APLICACION"
    conn.execute(
        text("""
        UPDATE Credito.CreditoRevisionSolicitud
        SET Estado=:estado,NivelRequerido=:nivel,AprobacionesRequeridas=:requeridas
        WHERE IdRevision=:revision AND Estado='PENDIENTE'
        """),
        {
            "estado": estado,
            "nivel": requerido,
            "requeridas": requeridas,
            "revision": revision,
        },
    )
    return ResultadoDecision(
        id_revision=revision,
        estado=estado,
        nivel_requerido=requerido,
        aprobaciones_requeridas=requeridas,
        aprobaciones=aprobaciones,
    )
