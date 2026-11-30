from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, UsuarioAuditoria, require_roles
from app.core.security.operador import agencia_de_consulta, auditar
from app.modules.creditos import buro
from app.modules.parametros.service import hoy

_ROLES = ("ASESOR", "ADMIN")
router = APIRouter(
    prefix="/creditos",
    route_class=ProblemDetailsRoute,
    dependencies=[Depends(require_roles(*_ROLES))],
    responses=RESPUESTAS_ERROR,
)
Db = Annotated[Connection, Depends(cooperativa)]
IdCliente = Annotated[int, Path(gt=0, le=buro.ID_MAXIMO)]


@router.post(
    "/buro/consultas",
    operation_id="CRE05",
    status_code=201,
    response_model=buro.ReporteBuro,
    responses={
        200: {"model": buro.ReporteBuro, "description": "Reporte vigente reutilizado"},
    },
    openapi_extra={"x-roles": _ROLES},
)
def consultar(
    solicitud: buro.ConsultaBuro,
    request: Request,
    response: Response,
    conn: Db,
    usuario: UsuarioActual,
    actor: UsuarioAuditoria,
) -> buro.ReporteBuro:
    """Guarda un reporte del proveedor o reutiliza el reporte vigente del cliente."""
    agencia = agencia_de_consulta(usuario, None)
    with (
        auditar(
            buro.EVENTO,
            buro.TABLA,
            usuario,
            ip_cliente(request.scope),
            "consulta de buró",
        ) as evento,
        conn.begin(),
    ):
        reporte, creado = buro.consultar(conn, solicitud, agencia, actor, hoy())
        evento.confirmar(
            conn,
            id_objetivo=str(reporte.id_reporte),
            cambios={"reutilizado": not creado},
        )
    response.status_code = 201 if creado else 200
    response.headers["Cache-Control"] = "no-store"
    return reporte


@router.get(
    "/clientes/{idCliente}/buro/vigente",
    operation_id="creditoBuroVigente",
    response_model=buro.ReporteBuro,
    openapi_extra={"x-roles": _ROLES},
)
def vigente(
    idCliente: IdCliente,
    request: Request,
    response: Response,
    conn: Db,
    usuario: UsuarioActual,
) -> buro.ReporteBuro:
    """Lee el reporte vigente del cliente y deja constancia del acceso."""
    agencia = agencia_de_consulta(usuario, None)
    with conn.begin():
        reporte = buro.exigir_reporte_vigente(conn, idCliente, agencia, hoy())
        with auditar(
            buro.EVENTO,
            buro.TABLA,
            usuario,
            ip_cliente(request.scope),
            "lectura de buró",
        ) as evento:
            evento.confirmar(conn, id_objetivo=str(reporte.id_reporte))
    response.headers["Cache-Control"] = "no-store"
    return reporte
