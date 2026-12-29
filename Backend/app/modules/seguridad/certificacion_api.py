from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.config.settings import get_settings
from app.core.database.db import cooperativa, seguridad
from app.core.security.auth import (
    Usuario,
    UsuarioActual,
    UsuarioAuditoria,
    require_roles,
)
from app.modules.seguridad import certificacion

router = APIRouter(prefix="/certificaciones", route_class=ProblemDetailsRoute)
Admin = Annotated[Usuario, Depends(require_roles("ADMIN"))]
Db = Annotated[Connection, Depends(seguridad)]
Coop = Annotated[Connection, Depends(cooperativa)]
Identificador = Annotated[int, Path(gt=0, le=2147483647)]


def _habilitada() -> None:
    if not get_settings().certificacion_accesos_activa:
        raise problema(
            503,
            "CERTIFICACION_NO_DISPONIBLE",
            "La certificación aún no está habilitada.",
        )


Habilitada = Annotated[None, Depends(_habilitada)]


@router.post(
    "/campanas",
    response_model=certificacion.CampanaCreada,
    status_code=201,
    operation_id="SEG15",
    openapi_extra={"x-roles": ["ADMIN"]},
)
def crear(
    datos: certificacion.CampanaEntrada,
    request: Request,
    admin: Admin,
    actor: UsuarioAuditoria,
    _: Habilitada,
    conn: Db,
) -> certificacion.CampanaCreada:
    return certificacion.crear(conn, datos, admin, actor, ip_cliente(request.scope))


@router.get(
    "/campanas",
    response_model=list[certificacion.CampanaAsignada],
    operation_id="SEG18",
)
def listar(
    actor: UsuarioAuditoria, _: Habilitada, conn: Db, response: Response
) -> list[certificacion.CampanaAsignada]:
    response.headers["Cache-Control"] = "no-store"
    return certificacion.listar(conn, actor)


@router.get(
    "/campanas/{id_campana}/accesos",
    response_model=certificacion.EquipoCampana,
    operation_id="SEG16",
)
def consultar(
    id_campana: Identificador,
    actor: UsuarioAuditoria,
    _: Habilitada,
    conn: Db,
    response: Response,
) -> certificacion.EquipoCampana:
    response.headers["Cache-Control"] = "no-store"
    return certificacion.consultar(conn, id_campana, actor)


@router.put(
    "/campanas/{id_campana}/accesos/{id_acceso}/confirmacion",
    response_model=certificacion.Confirmacion,
    operation_id="SEG17",
)
def confirmar(
    id_campana: Identificador,
    id_acceso: Identificador,
    datos: certificacion.ConfirmacionEntrada,
    request: Request,
    usuario: UsuarioActual,
    actor: UsuarioAuditoria,
    _: Habilitada,
    conn: Db,
) -> certificacion.Confirmacion:
    return certificacion.confirmar(
        conn, id_campana, id_acceso, datos, usuario, actor, ip_cliente(request.scope)
    )


@router.put(
    "/campanas/{id_campana}/accesos/{id_acceso}/retiro",
    response_model=certificacion.Confirmacion,
    operation_id="SEG19",
)
def retirar(
    id_campana: Identificador,
    id_acceso: Identificador,
    datos: certificacion.ConfirmacionEntrada,
    request: Request,
    usuario: UsuarioActual,
    actor: UsuarioAuditoria,
    _: Habilitada,
    conn: Db,
    coop: Coop,
) -> certificacion.Confirmacion:
    return certificacion.retirar(
        conn,
        coop,
        id_campana,
        id_acceso,
        datos,
        usuario,
        actor,
        ip_cliente(request.scope),
    )
