"""Rutas de personal para terminales y gavetas (ATM-10 a ATM-13, E10-02)."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa, seguridad
from app.core.security.auth import Usuario, require_auth, require_permiso, require_roles
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.router import Actual
from app.modules.atm import auditoria, cuadres
from app.modules.atm import efectivo_service as efectivo
from app.modules.atm import terminales_service as service
from app.modules.atm.cuadres import (
    AlertaIntegridadCuadre,
    CuadreATM,
    CuadreATMArqueo,
    CuadreATMCierre,
    CuadreATMCreate,
    CuadreATMReingresoCreate,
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
    HistorialEstado,
    PageATMTerminal,
)
from app.modules.atm.transacciones_personal import PageTransaccionTerminal
from app.modules.parametros.service import hoy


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
TipoMovimientoATM = Literal[
    "Retiro", "Deposito", "Transferencia_Enviada", "Transferencia_Recibida", "Reverso"
]
Conexion = Annotated[Connection, Depends(cooperativa)]
ConexionSeg = Annotated[Connection, Depends(seguridad)]
IdATM = Annotated[int, Path(alias="idATM", gt=0, le=INT32_MAX)]
NumeroGaveta = Annotated[int, Path(alias="numeroGaveta", ge=1, le=16)]


@router.get("/terminales", response_model=PageATMTerminal, operation_id="ATM10")
def listar_terminales(
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-consultar"))],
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
    resultado = service.listar_terminales(
        conn, usuario, id_agencia, estado, page, page_size, sort
    )
    auditoria.consulta(usuario, ip_cliente(request.scope), "terminales")
    return resultado


@router.post(
    "/terminales", response_model=ATMTerminal, status_code=201, operation_id="ATM11"
)
def crear_terminal(
    datos: ATMTerminalCreate,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-administrar"))],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> ATMTerminal:
    return service.crear_terminal(conn, usuario, datos, ip_cliente(request.scope))


@router.get(
    "/terminales/{idATM}", response_model=ATMTerminal, operation_id="ATM10Detalle"
)
def obtener_terminal(
    request: Request,
    id_atm: IdATM,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-consultar"))],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> ATMTerminal:
    resultado = service.obtener_terminal(conn, usuario, id_atm)
    auditoria.consulta(usuario, ip_cliente(request.scope), "terminal")
    return resultado


@router.patch(
    "/terminales/{idATM}", response_model=ATMTerminal, operation_id="ATM11Editar"
)
def editar_terminal(
    id_atm: IdATM,
    datos: ATMTerminalUpdate,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-administrar"))],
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
    usuario: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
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
    request: Request,
    id_atm: IdATM,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-consultar"))],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> list[Gaveta]:
    resultado = service.listar_gavetas(conn, usuario, id_atm)
    auditoria.consulta(usuario, ip_cliente(request.scope), "gavetas")
    return resultado


@router.get(
    "/terminales/{idATM}/historial-estados",
    response_model=list[HistorialEstado],
    operation_id="ATM12Historial",
)
def historial_estados(
    request: Request,
    id_atm: IdATM,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-consultar"))],
    conn: Conexion,
    seg: ConexionSeg,
    _: Annotated[None, Depends(solo_parametros())],
) -> list[HistorialEstado]:
    resultado = service.historial_estados(conn, seg, usuario, id_atm)
    auditoria.consulta(usuario, ip_cliente(request.scope), "historial-estados")
    return resultado


@router.get(
    "/terminales/{idATM}/transacciones",
    response_model=PageTransaccionTerminal,
    operation_id="ATM07Personal",
)
def listar_transacciones(
    request: Request,
    id_atm: IdATM,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-consultar"))],
    conn: Conexion,
    _: Annotated[
        None,
        Depends(
            solo_parametros("desde", "hasta", "tipo", "estado", "page", "pageSize")
        ),
    ],
    desde: date | None = None,
    hasta: date | None = None,
    tipo: TipoMovimientoATM | None = None,
    estado: Annotated[str | None, Query(pattern=r"^[A-Za-z_]{1,30}$")] = None,
    page: Annotated[int, Query(ge=1, le=INT32_MAX)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> PageTransaccionTerminal:
    resultado = service.transacciones(
        conn, usuario, id_atm, desde, hasta, tipo, estado, page, page_size
    )
    auditoria.consulta(usuario, ip_cliente(request.scope), "transacciones")
    return resultado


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
    usuario: Annotated[Usuario, Depends(require_permiso("atm-administrar"))],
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
    usuario: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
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
    usuario: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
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
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-consultar"))],
    conn: Conexion,
    seg: ConexionSeg,
    _: Annotated[None, Depends(solo_parametros("idATM", "estado"))],
    id_atm: Annotated[int | None, Query(alias="idATM", gt=0, le=INT32_MAX)] = None,
    estado: EstadoSolicitud | None = None,
) -> list[SolicitudEfectivo]:
    resultado = efectivo.listar(conn, seg, usuario, id_atm, estado)
    auditoria.consulta(usuario, ip_cliente(request.scope), "solicitudes-efectivo")
    return resultado


@router.post(
    "/solicitudes-efectivo/{idSolicitud}/confirmacion",
    response_model=SolicitudEfectivo,
    operation_id="ATM14Confirmar",
)
def confirmar_solicitud(
    id_solicitud: Annotated[int, Path(alias="idSolicitud", gt=0, le=INT32_MAX)],
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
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
    usuario: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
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
    usuario: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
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
    usuario: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
    actor: Actual,
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> CuadreATM:
    return cuadres.arquear(
        conn, usuario, actor.id_interno, id_cuadre, datos, ip_cliente(request.scope)
    )


@router.patch(
    "/cuadres/{idCuadreATM}/revision",
    response_model=CuadreATM,
    operation_id="ATM18",
)
def iniciar_revision_cuadre(
    id_cuadre: Annotated[int, Path(alias="idCuadreATM", gt=0, le=INT32_MAX)],
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
    actor: Actual,
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> CuadreATM:
    return cuadres.iniciar_revision(
        conn, usuario, actor.id_interno, id_cuadre, ip_cliente(request.scope)
    )


@router.patch(
    "/cuadres/{idCuadreATM}/cierre",
    response_model=CuadreATM,
    operation_id="ATM19",
)
def cerrar_cuadre(
    id_cuadre: Annotated[int, Path(alias="idCuadreATM", gt=0, le=INT32_MAX)],
    datos: CuadreATMCierre,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
    actor: Actual,
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> CuadreATM:
    return cuadres.cerrar(
        conn, usuario, actor.id_interno, id_cuadre, datos, ip_cliente(request.scope)
    )


@router.get("/cuadres", response_model=PageCuadreATM, operation_id="ATM17")
def listar_cuadres(
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-consultar"))],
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
    auditoria.consulta(usuario, ip_cliente(request.scope), "cuadres")
    return cuadres.listar(
        conn, usuario, id_atm, desde, hasta, estado, page, page_size, sort
    )


@router.get(
    "/cuadres/{idCuadreATM}/alerta-integridad",
    response_model=AlertaIntegridadCuadre,
    operation_id="ATM20",
    openapi_extra={"x-roles": ["ADMIN", "SUPERVISOR"]},
)
def consultar_alerta_integridad_cuadre(
    id_cuadre: Annotated[int, Path(alias="idCuadreATM", gt=0, le=INT32_MAX)],
    request: Request,
    usuario: Annotated[Usuario, Depends(require_roles("ADMIN", "SUPERVISOR"))],
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
) -> AlertaIntegridadCuadre:
    resultado = cuadres.detalle_alerta(conn, usuario, id_cuadre)
    auditoria.consulta(usuario, ip_cliente(request.scope), "cuadres-alerta-integridad")
    return resultado


@router.post(
    "/cuadres/{idCuadreATM}/reingreso",
    status_code=202,
    response_model=SolicitudAceptada,
    operation_id="ATM21",
)
def solicitar_reingreso_cuadre(
    id_cuadre: Annotated[int, Path(alias="idCuadreATM", gt=0, le=INT32_MAX)],
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
    actor: Actual,
    cola: aprobaciones.Cola,
    conn: Conexion,
    _: Annotated[None, Depends(solo_parametros())],
    datos: CuadreATMReingresoCreate | None = None,
) -> SolicitudAceptada:
    agencia = cuadres.preparar_solicitud_reingreso(conn, usuario, id_cuadre)
    contenido = {"motivo": datos.motivo} if datos and datos.motivo else {}
    id_solicitud = cola.solicitar(
        actor,
        cuadres.CODIGO_REINGRESO,
        Objetivo(cuadres.TIPO_OBJETIVO_CUADRE, str(id_cuadre), agencia),
        contenido,
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)
