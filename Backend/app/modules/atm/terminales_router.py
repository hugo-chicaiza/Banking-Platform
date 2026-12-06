"""Rutas de personal para terminales y gavetas (ATM-10 a ATM-13, E10-02)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_auth, require_roles
from app.modules.atm import terminales_service as service
from app.modules.atm.terminales_schemas import (
    INT32_MAX,
    ATMTerminal,
    ATMTerminalCreate,
    ATMTerminalEstadoUpdate,
    ATMTerminalUpdate,
    EstadoTerminal,
    Gaveta,
    GavetaConfig,
    PageATMTerminal,
)


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"


router = APIRouter(
    prefix="/atm",
    tags=["ATM terminales"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth), Depends(_sin_cache)],
)
Conexion = Annotated[Connection, Depends(cooperativa)]
IdATM = Annotated[int, Path(alias="idATM", gt=0, le=INT32_MAX)]
NumeroGaveta = Annotated[int, Path(alias="numeroGaveta", ge=1, le=16)]


@router.get("/terminales", response_model=PageATMTerminal, operation_id="ATM10")
def listar_terminales(
    usuario: Annotated[Usuario, Depends(require_roles("SUPERVISOR", "ADMIN"))],
    conn: Conexion,
    _: Annotated[
        None,
        Depends(solo_parametros("idAgencia", "estado", "page", "pageSize", "sort")),
    ],
    id_agencia: Annotated[
        str | None, Query(alias="idAgencia", pattern=r"^\d{3}$")
    ] = None,
    estado: EstadoTerminal | None = None,
    page: Annotated[int, Query(ge=1, le=INT32_MAX)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    sort: Annotated[
        str, Query(pattern=r"^(idATM|codigoATM|estado|fechaInstalacion)(,(asc|desc))?$")
    ] = "idATM,asc",
) -> PageATMTerminal:
    return service.listar_terminales(
        conn, usuario, id_agencia, estado, page, page_size, sort
    )


@router.post(
    "/terminales", response_model=ATMTerminal, status_code=201, operation_id="ATM11"
)
def crear_terminal(
    datos: ATMTerminalCreate,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("ADMIN"))],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> ATMTerminal:
    return service.crear_terminal(conn, usuario, datos, ip_cliente(request.scope))


@router.get(
    "/terminales/{idATM}", response_model=ATMTerminal, operation_id="ATM10Detalle"
)
def obtener_terminal(
    id_atm: IdATM,
    usuario: Annotated[Usuario, Depends(require_roles("SUPERVISOR", "ADMIN"))],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> ATMTerminal:
    return service.obtener_terminal(conn, usuario, id_atm)


@router.patch(
    "/terminales/{idATM}", response_model=ATMTerminal, operation_id="ATM11Editar"
)
def editar_terminal(
    id_atm: IdATM,
    datos: ATMTerminalUpdate,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("ADMIN"))],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> ATMTerminal:
    return service.editar_terminal(
        conn, usuario, id_atm, datos, ip_cliente(request.scope)
    )


@router.patch(
    "/terminales/{idATM}/estado", response_model=ATMTerminal, operation_id="ATM12"
)
def cambiar_estado(
    id_atm: IdATM,
    datos: ATMTerminalEstadoUpdate,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("SUPERVISOR", "ADMIN"))],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> ATMTerminal:
    return service.cambiar_estado(
        conn, usuario, id_atm, datos, ip_cliente(request.scope)
    )


@router.get(
    "/terminales/{idATM}/gavetas", response_model=list[Gaveta], operation_id="ATM13"
)
def listar_gavetas(
    id_atm: IdATM,
    usuario: Annotated[
        Usuario, Depends(require_roles("SUPERVISOR", "CAJERO", "ADMIN"))
    ],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> list[Gaveta]:
    return service.listar_gavetas(conn, usuario, id_atm)


@router.put(
    "/terminales/{idATM}/gavetas/{numeroGaveta}",
    response_model=list[Gaveta],
    operation_id="ATM13Configurar",
)
def configurar_gaveta(
    id_atm: IdATM,
    numero: NumeroGaveta,
    datos: GavetaConfig,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("ADMIN"))],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> list[Gaveta]:
    return service.configurar_gaveta(
        conn, usuario, id_atm, numero, datos, ip_cliente(request.scope)
    )
