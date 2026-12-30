"""PAR-I08.2 · Definiciones de archivo, carga de lotes y reproceso."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import Connection
from starlette.concurrency import run_in_threadpool

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa
from app.core.security.auth import (
    Usuario,
    UsuarioAuditoria,
    require_auth,
    require_roles,
)
from app.modules.sistema.lotes import formatos, service
from app.modules.sistema.lotes.schemas import (
    Definicion,
    DefinicionEntrada,
    Lote,
    LoteDetalle,
    Programacion,
    ProgramacionEntrada,
    Reproceso,
)

router = APIRouter(
    prefix="/sistema/lotes",  # módulo base "sistema"
    tags=["lotes"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth), trazar("LOT", "Sistema.Lote")],
)

_ADMIN = {"x-roles": ["ADMIN"]}
_OPERAN = {"x-roles": ["ASESOR", "ADMIN"]}
Db = Annotated[Connection, Depends(cooperativa)]
Operador = Annotated[Usuario, Depends(require_roles("ASESOR", "ADMIN"))]
Administrador = Annotated[Usuario, Depends(require_roles("ADMIN"))]
IdLote = Annotated[int, Path(ge=1, le=2**62)]


def contexto(
    request: Request, usuario: Operador, actor: UsuarioAuditoria
) -> service.Contexto:
    return service.Contexto(usuario, actor, ip_cliente(request.scope))


Ctx = Annotated[service.Contexto, Depends(contexto)]


@router.get("/definiciones", operation_id="LOTDefiniciones", openapi_extra=_OPERAN)
def listar_definiciones(conn: Db, _usuario: Operador) -> list[Definicion]:
    return service.listar_definiciones(conn)


@router.post(
    "/definiciones",
    operation_id="LOTCrearDefinicion",
    status_code=201,
    openapi_extra=_ADMIN,
)
def crear_definicion(
    entrada: DefinicionEntrada,
    conn: Db,
    _usuario: Administrador,
    actor: UsuarioAuditoria,
) -> Definicion:
    return service.crear_definicion(conn, entrada, actor)


@router.get("/programaciones", operation_id="LOTProgramaciones", openapi_extra=_ADMIN)
def listar_programaciones(conn: Db, _usuario: Administrador) -> list[Programacion]:
    return service.listar_programaciones(conn)


@router.post(
    "/programaciones",
    operation_id="LOTProgramar",
    status_code=201,
    openapi_extra=_ADMIN,
)
def programar(
    entrada: ProgramacionEntrada,
    conn: Db,
    _usuario: Administrador,
    actor: UsuarioAuditoria,
) -> Programacion:
    return service.crear_programacion(conn, entrada, actor)


@router.post(
    "",
    operation_id="LOTCargar",
    status_code=201,
    openapi_extra={
        **_OPERAN,
        "requestBody": {
            "required": True,
            "content": {"application/octet-stream": {"schema": {"type": "string"}}},
        },
    },
)
async def cargar(
    request: Request,
    conn: Db,
    ctx: Ctx,
    definicion: Annotated[int, Query(ge=1, le=2147483647)],
    archivo: Annotated[str, Query(min_length=1, max_length=200)],
    total_filas: Annotated[int, Query(alias="totalFilas", ge=1)],
    control: Annotated[list[str], Query(max_length=10)] = [],  # noqa: B006
) -> LoteDetalle:
    """El cuerpo es el archivo. `control=columna:suma` por cada total de la definición."""
    contenido = bytearray()
    async for fragmento in request.stream():
        if len(contenido) + len(fragmento) > formatos.MAX_BYTES:
            raise problema(413, "ARCHIVO_MUY_GRANDE", "El archivo supera 2 MB.")
        contenido.extend(fragmento)
    return await run_in_threadpool(
        service.cargar,
        conn,
        definicion,
        archivo,
        bytes(contenido),
        total_filas,
        control,
        ctx,
    )


@router.get("", operation_id="LOTListar", openapi_extra=_OPERAN)
def listar(conn: Db, ctx: Ctx) -> list[Lote]:
    return service.listar(conn, ctx)


@router.get("/{idLote}", operation_id="LOTDetalle", openapi_extra=_OPERAN)
def detalle(idLote: IdLote, conn: Db, ctx: Ctx) -> LoteDetalle:
    return service.detalle(conn, idLote, ctx)


@router.post("/{idLote}/reproceso", operation_id="LOTReprocesar", openapi_extra=_OPERAN)
def reprocesar(idLote: IdLote, cuerpo: Reproceso, conn: Db, ctx: Ctx) -> LoteDetalle:
    return service.reprocesar(conn, idLote, cuerpo.filas, ctx)
