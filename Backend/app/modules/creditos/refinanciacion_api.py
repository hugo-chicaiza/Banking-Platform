"""Cotización de refinanciación o reestructuración con alcance de agencia."""

from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request
from pydantic import ConfigDict, Field, StringConstraints
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_permiso
from app.core.security.operador import (
    encolar_evento,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.creditos import configuracion, refinanciacion
from app.modules.creditos.schemas import Simulacion

router = APIRouter(
    prefix="/creditos",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_permiso("cre-refinanciar"))],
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
    "/{idCredito}/refinanciaciones/cotizacion", operation_id="CRECotizarRefinanciacion"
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
