"""Rutas de personal para terminales y gavetas (ATM-10 a ATM-13, E10-02)."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_auth, require_roles
from app.modules.aprobaciones.router import Actual
from app.modules.atm import cuadres
from app.modules.atm import efectivo_service as efectivo
from app.modules.atm import terminales_service as service
from app.modules.atm.cuadres import (
    CuadreATM,
    CuadreATMArqueo,
    CuadreATMCreate,
    EstadoCuadre,
    PageCuadreATM,
)
from app.modules.atm.efectivo_schemas import (
    EstadoSolicitud,
    RechazoSolicitud,
    SolicitudEfectivo,
    SolicitudEfectivoCreate,
)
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


@router.post(
    "/terminales/{idATM}/abastecimientos",
    response_model=SolicitudEfectivo,
    status_code=201,
    operation_id="ATM14",
)
def solicitar_abastecimiento(
    id_atm: IdATM,
    datos: SolicitudEfectivoCreate,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("SUPERVISOR", "ADMIN"))],
    actor: Actual,
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> SolicitudEfectivo:
    return efectivo.crear(
        conn,
        usuario,
        actor.id_interno,
        id_atm,
        "Abastecimiento",
        datos,
        ip_cliente(request.scope),
    )


@router.post(
    "/terminales/{idATM}/descargas",
    response_model=SolicitudEfectivo,
    status_code=201,
    operation_id="ATM14Descarga",
)
def solicitar_descarga(
    id_atm: IdATM,
    datos: SolicitudEfectivoCreate,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("SUPERVISOR", "ADMIN"))],
    actor: Actual,
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> SolicitudEfectivo:
    return efectivo.crear(
        conn,
        usuario,
        actor.id_interno,
        id_atm,
        "Descarga",
        datos,
        ip_cliente(request.scope),
    )


@router.get(
    "/solicitudes-efectivo",
    response_model=list[SolicitudEfectivo],
    operation_id="ATM14Listar",
)
def listar_solicitudes(
    usuario: Annotated[Usuario, Depends(require_roles("SUPERVISOR", "ADMIN"))],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros("idATM", "estado"))],
    id_atm: Annotated[int | None, Query(alias="idATM", gt=0, le=INT32_MAX)] = None,
    estado: EstadoSolicitud | None = None,
) -> list[SolicitudEfectivo]:
    return efectivo.listar(conn, usuario, id_atm, estado)


@router.post(
    "/solicitudes-efectivo/{idSolicitud}/confirmacion",
    response_model=SolicitudEfectivo,
    operation_id="ATM14Confirmar",
)
def confirmar_solicitud(
    id_solicitud: Annotated[int, Path(alias="idSolicitud", gt=0, le=INT32_MAX)],
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("SUPERVISOR", "ADMIN"))],
    actor: Actual,
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> SolicitudEfectivo:
    return efectivo.confirmar(
        conn, usuario, actor.id_interno, id_solicitud, ip_cliente(request.scope)
    )


@router.post(
    "/solicitudes-efectivo/{idSolicitud}/rechazo",
    response_model=SolicitudEfectivo,
    operation_id="ATM14Rechazar",
)
def rechazar_solicitud(
    id_solicitud: Annotated[int, Path(alias="idSolicitud", gt=0, le=INT32_MAX)],
    datos: RechazoSolicitud,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("SUPERVISOR", "ADMIN"))],
    actor: Actual,
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> SolicitudEfectivo:
    return efectivo.rechazar(
        conn, usuario, actor.id_interno, id_solicitud, datos, ip_cliente(request.scope)
    )


@router.post(
    "/terminales/{idATM}/cuadres",
    response_model=CuadreATM,
    status_code=201,
    operation_id="ATM15",
)
def abrir_cuadre(
    id_atm: IdATM,
    datos: CuadreATMCreate,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("SUPERVISOR", "ADMIN"))],
    actor: Actual,
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> CuadreATM:
    return cuadres.crear(
        conn, usuario, actor.id_interno, id_atm, datos, ip_cliente(request.scope)
    )


@router.patch(
    "/cuadres/{idCuadreATM}/arqueo",
    response_model=CuadreATM,
    operation_id="ATM16",
)
def registrar_arqueo(
    id_cuadre: Annotated[int, Path(alias="idCuadreATM", gt=0, le=INT32_MAX)],
    datos: CuadreATMArqueo,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("SUPERVISOR", "ADMIN"))],
    actor: Actual,
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> CuadreATM:
    return cuadres.arquear(
        conn, usuario, actor.id_interno, id_cuadre, datos, ip_cliente(request.scope)
    )


@router.get("/cuadres", response_model=PageCuadreATM, operation_id="ATM17")
def listar_cuadres(
    usuario: Annotated[
        Usuario, Depends(require_roles("SUPERVISOR", "CONTADOR", "AUDITOR", "ADMIN"))
    ],
    conn: Conexion,
    _: Annotated[
        None,
        Depends(
            solo_parametros(
                "idATM", "desde", "hasta", "estado", "page", "pageSize", "sort"
            )
        ),
    ],
    id_atm: Annotated[int | None, Query(alias="idATM", gt=0, le=INT32_MAX)] = None,
    desde: date | None = None,
    hasta: date | None = None,
    estado: EstadoCuadre | None = None,
    page: Annotated[int, Query(ge=1, le=INT32_MAX)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    sort: Annotated[
        str,
        Query(pattern=r"^(idCuadreATM|fechaContable|estadoCuadre)(,(asc|desc))?$"),
    ] = "fechaContable,desc",
) -> PageCuadreATM:
    return cuadres.listar(
        conn, usuario, id_atm, desde, hasta, estado, page, page_size, sort
    )
