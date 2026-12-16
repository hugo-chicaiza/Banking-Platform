from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_auth, require_permiso
from app.modules.aprobaciones import router as apr
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.cuentas import pago_retencion
from app.modules.cuentas import retenciones as r
from app.modules.cuentas import retenciones_aprobacion as a
from app.modules.parametros.service import hoy

router = APIRouter(
    route_class=ProblemDetailsRoute,
    tags=["cuentas"],
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth)],
)
IdCuenta = Annotated[int, Path(gt=0, le=2147483647)]
IdRetencion = Annotated[int, Path(gt=0, le=9223372036854775807)]
Db = Annotated[Connection, Depends(cooperativa)]
Gestor = Annotated[Usuario, Depends(require_permiso(a.PERMISO))]


def alcance(usuario: Usuario) -> str:
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Seleccione una agencia activa.")
    return agencia


@router.get("/cuentas/{idCuenta}/retenciones", operation_id="CTAConsultarRetenciones")
def listar(idCuenta: IdCuenta, conn: Db, usuario: Gestor) -> list[r.Retencion]:
    return r.listar(conn, idCuenta, alcance(usuario))


@router.post(
    "/cuentas/{idCuenta}/retenciones",
    operation_id="CTASolicitarRetencion",
    status_code=202,
)
def solicitar(
    idCuenta: IdCuenta,
    datos: r.Alta,
    request: Request,
    usuario: Gestor,
    actor: apr.Actual,
    cola: apr.Cola,
) -> SolicitudAceptada:
    id_ = cola.solicitar(
        actor,
        a.ALTA,
        Objetivo("CuentaRetencion", str(idCuenta), alcance(usuario)),
        {"datos": datos.model_dump(mode="json"), "actor": actor.id_interno},
        hoy(),
        apr.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_)


@router.post(
    "/cuentas/{idCuenta}/retenciones/{idRet}/liberacion",
    operation_id="CTASolicitarLiberacion",
    description="Solicita liberar solo el remanente. Para OrdenJudicial se exige evidenciaSha256 de LEVANTAMIENTO_JUDICIAL (409 LEVANTAMIENTO_REQUERIDO). La fecha fin no libera automáticamente una orden judicial. Requiere aprobación independiente.",
    status_code=202,
)
def liberar(
    idCuenta: IdCuenta,
    idRet: IdRetencion,
    datos: r.Liberacion,
    request: Request,
    usuario: Gestor,
    actor: apr.Actual,
    cola: apr.Cola,
) -> SolicitudAceptada:
    id_ = cola.solicitar(
        actor,
        a.LIBERACION,
        Objetivo("Retencion", f"{idCuenta}:{idRet}", alcance(usuario)),
        {
            "motivo": datos.motivo,
            "evidenciaSha256": datos.evidencia_sha256,
            "actor": actor.id_interno,
        },
        hoy(),
        apr.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_)


@router.post(
    "/cuentas/{idCuenta}/retenciones/{idRet}/ejecucion",
    operation_id="CTASolicitarEjecucionRetencion",
    description="Solicita un pago interno por hasta el remanente retenido. Cada abono requiere una instrucción documental distinta. La respuesta 202 no mueve fondos. Tras la aprobación queda Activa si hay pendiente de orden y Ejecutada cuando se cubre el total.",
    status_code=202,
)
def ejecutar_pago_judicial(
    idCuenta: IdCuenta,
    idRet: IdRetencion,
    datos: pago_retencion.PagoJudicialInterno,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso(pago_retencion.PERMISO))],
    actor: apr.Actual,
    cola: apr.Cola,
) -> SolicitudAceptada:
    id_ = cola.solicitar(
        actor,
        pago_retencion.CODIGO,
        Objetivo("Retencion", f"{idCuenta}:{idRet}", alcance(usuario)),
        {
            "datos": datos.model_dump(mode="json", by_alias=True),
            "actor": actor.id_interno,
        },
        hoy(),
        apr.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_)
