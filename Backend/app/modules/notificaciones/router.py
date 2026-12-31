"""Historial de avisos enviados y sus intentos (NOT-I01). Solo lectura."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa
from app.core.security import audit
from app.core.security.auth import Usuario, require_auth, require_roles
from app.modules.auth.agencias import exigir_matriz
from app.modules.notificaciones import ritmo, service
from app.modules.notificaciones.modelos import Canal, EstadoEnvio
from app.modules.notificaciones.schemas import EnvioDetalle, FiltrosEnvios, PageEnvios

_LECTURA = ("ADMIN", "SUPERVISOR", "AUDITOR")


def _sin_cache(response: Response) -> None:
    """ASVS 14.3.2: el historial no queda en cachés del navegador ni intermedias."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/notificaciones",
    tags=["notificaciones"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        trazar("NOT", "Notificaciones.Envio"),
        # El historial reúne a los socios de todas las agencias
        Depends(exigir_matriz),
        Depends(_sin_cache),
    ],
)

Coop = Annotated[Connection, Depends(cooperativa)]
Actual = Annotated[Usuario, Depends(require_auth)]


@router.get(
    "/envios",
    operation_id="NOTEnviosListar",
    response_model=PageEnvios,
    dependencies=[
        Depends(require_roles(*_LECTURA)),
        Depends(ritmo.consultas),
        Depends(
            solo_parametros(
                "desde",
                "hasta",
                "idCliente",
                "evento",
                "canal",
                "estado",
                "page",
                "pageSize",
            )
        ),
    ],
    openapi_extra={"x-roles": list(_LECTURA)},
)
def listar_envios(
    _usuario: Actual,
    conn: Coop,
    desde: Annotated[date, Query()],
    hasta: Annotated[date, Query()],
    id_cliente: Annotated[
        int | None, Query(alias="idCliente", ge=1, le=2_147_483_647)
    ] = None,
    evento: Annotated[str | None, Query(pattern=r"^[A-Z0-9_]{1,40}$")] = None,
    canal: Annotated[Canal | None, Query()] = None,
    estado: Annotated[EstadoEnvio | None, Query()] = None,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> PageEnvios:
    """Avisos de la entidad creados entre dos fechas (hora de Ecuador), recientes primero."""
    filtros = FiltrosEnvios(desde, hasta, id_cliente, evento, canal, estado)
    return service.listar(conn, filtros, page, page_size)


@router.get(
    "/envios/{idEnvio}",
    operation_id="NOTEnvioObtener",
    response_model=EnvioDetalle,
    dependencies=[Depends(require_roles(*_LECTURA)), Depends(ritmo.consultas)],
    openapi_extra={"x-roles": list(_LECTURA)},
)
def obtener_envio(
    id_envio: Annotated[int, Path(alias="idEnvio", ge=1, le=2**53 - 1)],
    request: Request,
    usuario: Actual,
    conn: Coop,
) -> EnvioDetalle:
    """El texto exacto que se envió y cada intento, con el destino enmascarado."""
    envio = service.obtener(conn, id_envio)
    audit.registrar(
        audit.EventoAuditoria(
            accion="NOT_ENVIO_CONSULTADO",
            tabla="Notificaciones.Envio",
            id_registro=str(id_envio),
            resultado="Exitoso",
            usuario=usuario.interno(),
            ip=ip_cliente(request.scope),
            descripcion="consulta del contenido de un aviso",
            roles=usuario.roles_texto(),
            agencia=usuario.agencia(),
            sesion=usuario.id_sesion,
        )
    )
    return envio
