"""Decisión de refinanciación separada de su eventual aplicación financiera."""

import logging
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import ConfigDict, Field, StringConstraints
from sqlalchemy import Connection, Row, text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.security.auth import Usuario
from app.modules.aprobaciones import reemplazo
from app.modules.aprobaciones.servicio import Delegacion
from app.modules.creditos import niveles, refinanciacion, resolucion
from app.modules.creditos.configuracion_schemas import Organo


class DecisionRevision(CamelModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["APROBAR", "RECHAZAR"]
    observacion: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]


class ResultadoDecision(refinanciacion.RecepcionRevision):
    aprobaciones: int
    ponderacion: int = 0
    ponderacion_requerida: int = 1
    organos_requeridos: list[Organo] = Field(default_factory=list)
    motivos: list[niveles.Motivo] = Field(default_factory=list)


logger = logging.getLogger(__name__)
_VOTOS_REVISION = text("""
    SELECT UsuarioID,IdDelegante FROM Credito.CreditoRevisionVoto
    WHERE IdRevision=:revision
""")


def exigencia_vigente(
    conn: Connection,
    *,
    solicitud: int,
    monto: Decimal,
    tipo: str,
    nivel: int,
    votos: int,
    fecha: date,
    agencia: str,
) -> niveles.Exigencia:
    """La de hoy, sin bajar de la que se fijó al pedir la revisión."""
    exigencia = niveles.exigir(
        conn, solicitud, monto, fecha, agencia, refinanciacion.operacion(tipo)
    )
    return replace(
        exigencia,
        nivel=max(nivel, exigencia.nivel),
        votos=max(votos, exigencia.votos),
    )


def con_votos(
    exigencia: niveles.Exigencia, votos: Sequence[Row]
) -> tuple[niveles.Exigencia, list[int]]:
    """La ponderación ya pedida a un voto no baja; y lo que suman los que aún valen."""
    exigencia = replace(
        exigencia,
        ponderacion_minima=max(
            exigencia.ponderacion_minima, *(v.PonderacionRequerida or 1 for v in votos)
        )
        if votos
        else exigencia.ponderacion_minima,
    )
    return exigencia, [
        int(v.Ponderacion)
        for v in votos
        if v.Decision == "APROBAR" and exigencia.cumple(v.NivelJerarquia, v.Organo)
    ]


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
        monto = fila["capital"] + fila["interes_capitalizado"]
        exigencia = exigencia_vigente(
            conn,
            solicitud=fila["IdSolicitud"],
            monto=monto,
            tipo=fila["tipo"],
            nivel=fila["NivelRequerido"],
            votos=1,
            fecha=fecha,
            agencia=agencia,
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
            exigencia,
            monto,
            fecha,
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
        SELECT r.IdRevision,r.Tipo,r.Estado,r.CreadoPor,r.IdSolicitud,r.Capital,r.InteresCapitalizado,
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
    monto = fila["Capital"] + fila["InteresCapitalizado"]
    exigencia = exigencia_vigente(
        conn,
        solicitud=fila["IdSolicitud"],
        monto=monto,
        tipo=fila["Tipo"],
        nivel=fila["NivelRequerido"],
        votos=fila["AprobacionesRequeridas"],
        fecha=fecha,
        agencia=agencia,
    )

    votos = conn.execute(
        text("""
        SELECT UsuarioID,Decision,NivelJerarquia,IdDelegante,Organo,
               COALESCE(Ponderacion,1) AS Ponderacion,
               CONVERT(int,JSON_VALUE(Motivos,'$.ponderacion')) AS PonderacionRequerida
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

    quien = niveles.por_quien_decide(conn, actor, delegante, nivel, fecha)
    niveles.comprobar(exigencia, quien, monto)
    exigencia, firmas = con_votos(exigencia, votos)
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
        firmas.append(quien.ponderacion)

    conn.execute(
        text("""
        INSERT Credito.CreditoRevisionVoto
            (IdRevision,UsuarioID,NivelJerarquia,Decision,Observacion,IdDelegante,Organo,
             Ponderacion,Motivos)
        VALUES(:revision,:actor,:nivel,:decision,:observacion,:delegante,:organo,
               :ponderacion,:motivos)
        """),
        {
            "revision": revision,
            "actor": actor,
            "nivel": quien.nivel,
            "decision": datos.decision,
            "observacion": datos.observacion,
            "delegante": delegante,
            "organo": quien.organo,
            "ponderacion": quien.ponderacion,
            "motivos": exigencia.constancia(),
        },
    )
    estado = "PENDIENTE"
    if datos.decision == "RECHAZAR":
        estado = "RECHAZADA"
    elif exigencia.completa(firmas):
        estado = "PENDIENTE_APLICACION"
    conn.execute(
        text("""
        UPDATE Credito.CreditoRevisionSolicitud
        SET Estado=:estado,NivelRequerido=:nivel,AprobacionesRequeridas=:requeridas
        WHERE IdRevision=:revision AND Estado='PENDIENTE'
        """),
        {
            "estado": estado,
            "nivel": exigencia.nivel,
            "requeridas": exigencia.votos,
            "revision": revision,
        },
    )
    return ResultadoDecision(
        id_revision=revision,
        estado=estado,
        nivel_requerido=exigencia.nivel,
        aprobaciones_requeridas=exigencia.votos,
        aprobaciones=len(firmas),
        ponderacion=sum(firmas),
        ponderacion_requerida=exigencia.ponderacion,
        organos_requeridos=list(exigencia.organos),
        motivos=list(exigencia.motivos),
    )
