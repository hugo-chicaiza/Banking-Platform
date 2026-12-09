"""Cotización de refinanciación o reestructuración con alcance de agencia."""

from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import ConfigDict, Field, StringConstraints
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.core.security.operador import (
    encolar_evento,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.aprobaciones import identidad
from app.modules.auth import politica_roles
from app.modules.creditos import (
    configuracion,
    refinanciacion,
    refinanciacion_decision,
    resolucion,
)
from app.modules.creditos.schemas import Simulacion

router = APIRouter(
    prefix="/creditos",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
)


class EntradaCotizacion(CamelModel):
    model_config = ConfigDict(extra="forbid")
    tipo: refinanciacion.TipoRevision
    plazo_meses: int = Field(gt=0, le=600)
    capitalizar_interes: bool = False


class CotizacionRefinanciacion(CamelModel):
    id_situacion: int
    saldo_capital: Decimal
    interes_capitalizado: Decimal
    plan: Simulacion
    version_plan_vigente: int
    plan_vigente: Simulacion


@router.post(
    "/{idCredito}/refinanciaciones/cotizacion",
    operation_id="CRECotizarRefinanciacion",
    dependencies=[Depends(require_permiso("cre-refinanciar"))],
)
def cotizacion(
    idCredito: Annotated[int, Path(gt=0, le=9223372036854775807)],
    payload: EntradaCotizacion,
    conn: Annotated[Connection, Depends(cooperativa)],
    usuario: UsuarioActual,
) -> CotizacionRefinanciacion:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    with conn.begin():
        propuesta = refinanciacion.cotizar(
            conn,
            credito=idCredito,
            agencia=agencia,
            fecha=configuracion.fecha_contable(conn),
            tipo=payload.tipo,
            plazo=payload.plazo_meses,
            capitalizar_interes=payload.capitalizar_interes,
        )
        version, anterior = refinanciacion.consultar_plan_vigente(
            conn, idCredito, agencia
        )
    return CotizacionRefinanciacion(
        id_situacion=propuesta.situacion,
        saldo_capital=propuesta.saldo_capital,
        interes_capitalizado=propuesta.interes_capitalizado,
        plan=propuesta.plan,
        version_plan_vigente=version,
        plan_vigente=anterior,
    )


class EntradaSolicitud(EntradaCotizacion):
    referencia: UUID
    motivo: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)
    ]


@router.post(
    "/{idCredito}/refinanciaciones",
    status_code=202,
    operation_id="CRESolicitarRefinanciacion",
    dependencies=[Depends(require_permiso("cre-refinanciar"))],
)
def solicitar(
    idCredito: Annotated[int, Path(gt=0, le=9223372036854775807)],
    payload: EntradaSolicitud,
    conn: Annotated[Connection, Depends(cooperativa)],
    usuario: UsuarioActual,
    request: Request,
) -> refinanciacion.RecepcionRevision:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    actor = exigir_id_interno(usuario.interno())
    with conn.begin():
        solicitud, creada = refinanciacion.solicitar(
            conn,
            credito=idCredito,
            agencia=agencia,
            actor=actor,
            fecha=configuracion.fecha_contable(conn),
            datos=refinanciacion.SolicitudCambio(
                payload.referencia,
                payload.motivo,
                payload.tipo,
                payload.plazo_meses,
                payload.capitalizar_interes,
            ),
        )
        if creada:
            encolar_evento(
                conn,
                codigo="CRE_REFINANCIACION_SOLICITADA",
                sujeto=usuario.id_usuario,
                organizacion=usuario.id_organizacion,
                roles=list(usuario.roles),
                agencia=agencia,
                sesion=usuario.id_sesion,
                origen=ip_cliente(request.scope),
                canal="API",
                tabla="Credito.CreditoRevisionSolicitud",
                id_objetivo=str(solicitud.id_revision),
                descripcion="Solicitud de revisión de condiciones de crédito.",
                cambios={
                    "tipo": payload.tipo.value,
                    "nivelRequerido": solicitud.nivel_requerido,
                    "idCredito": idCredito,
                    "idUsuarioInterno": actor,
                },
            )
    return solicitud


@router.post(
    "/{idCredito}/refinanciaciones/{idRevision}/decision",
    operation_id="CREDecidirRefinanciacion",
    dependencies=[
        Depends(require_roles("APROBADOR_CREDITO")),
        Depends(require_permiso(resolucion.PERMISO)),
    ],
)
def decidir(
    idCredito: Annotated[int, Path(gt=0, le=9223372036854775807)],
    idRevision: Annotated[int, Path(gt=0, le=9223372036854775807)],
    payload: refinanciacion_decision.DecisionRevision,
    conn: Annotated[Connection, Depends(cooperativa)],
    usuario: UsuarioActual,
    request: Request,
    response: Response,
) -> refinanciacion_decision.ResultadoDecision:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    if usuario.id_organizacion is None:
        raise problema(
            403, "ORGANIZACION_NO_AUTORIZADA", "Se requiere una organización activa."
        )
    vigente = identidad.vigente(usuario.id_usuario, usuario.id_organizacion)
    vigente.alcance(agencia)
    if (
        "APROBADOR_CREDITO" not in vigente.roles
        or resolucion.PERMISO not in vigente.permisos
    ):
        raise problema(
            403, "SIN_PERMISO", "La identidad ya no puede decidir sobre créditos."
        )
    nivel = politica_roles.vigente().niveles.get("APROBADOR_CREDITO", 0)
    with conn.begin():
        resultado = refinanciacion_decision.decidir(
            conn,
            credito=idCredito,
            revision=idRevision,
            agencia=agencia,
            actor=vigente.id_interno,
            nivel=nivel,
            fecha=configuracion.fecha_contable(conn),
            datos=payload,
        )
        encolar_evento(
            conn,
            codigo="CRE_REFINANCIACION_DECISION",
            sujeto=vigente.sujeto,
            organizacion=vigente.organizacion,
            roles=list(vigente.roles),
            agencia=agencia,
            sesion=usuario.id_sesion,
            origen=ip_cliente(request.scope),
            canal="API",
            tabla="Credito.CreditoRevisionSolicitud",
            id_objetivo=str(idRevision),
            descripcion="Decisión sobre la revisión de condiciones de crédito.",
            cambios={
                "estado": resultado.estado,
                "idCredito": idCredito,
                "decision": payload.decision,
                "nivel": nivel,
                "idUsuarioInterno": vigente.id_interno,
            },
        )
    response.headers["Cache-Control"] = "no-store"
    return resultado
