"""Reglas y alertas de negocio (NOT-I04). Aparte del historial de avisos, que exige
matriz: aquí cada responsable consulta lo suyo desde cualquier agencia."""

from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import Connection

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa, get_engine, seguridad
from app.core.security.auth import Usuario, require_auth, require_roles
from app.core.security.operador import exigir_id_interno
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.router import Actual as ActorActual
from app.modules.aprobaciones.router import Cola, contexto
from app.modules.notificaciones import alertas_atencion as atencion
from app.modules.notificaciones import alertas_negocio as alertas
from app.modules.notificaciones import reglas_negocio as reglas
from app.modules.notificaciones import ritmo
from app.modules.notificaciones.router import _sin_cache
from app.modules.organizacion import organigrama

_CONSULTA_TODAS = ("ADMIN", "SUPERVISOR")

router = APIRouter(
    prefix="/notificaciones",
    tags=["notificaciones"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        trazar("NOT", alertas.TABLA),
        Depends(_sin_cache),
    ],
)

Coop = Annotated[Connection, Depends(cooperativa)]
Actual = Annotated[Usuario, Depends(require_auth)]
IdAlerta = Annotated[int, Path(alias="idAlerta", ge=1, le=2**53 - 1)]


class ResponsableItem(CamelModel):
    tipo: Literal["usuario", "cargo"]
    id: int
    nombre: str


def _alcance(usuario: Actual) -> alertas.Alcance:
    """Los cargos se leen en SeguridadDB antes de abrir la conexión de CooperativaDB."""
    id_interno = exigir_id_interno(usuario.interno())
    with get_engine("seguridad").connect() as conn:
        cargos = organigrama.cargos_de(conn, id_interno)
    todas = bool(set(usuario.roles) & set(_CONSULTA_TODAS))
    return alertas.Alcance(todas, id_interno, frozenset(cargos))


Alcance = Annotated[alertas.Alcance, Depends(_alcance)]


@router.get(
    "/reglas-negocio",
    operation_id="NOTReglasNegocioListar",
    response_model=list[reglas.ReglaNegocioItem],
    dependencies=[
        Depends(require_roles(*_CONSULTA_TODAS)),
        Depends(solo_parametros()),
    ],
    openapi_extra={"x-roles": list(_CONSULTA_TODAS)},
)
def listar_reglas(conn: Coop) -> list[reglas.ReglaNegocioItem]:
    """Reglas de alertas de negocio de la cooperativa, con el rango de cada umbral."""
    return reglas.listar(conn)


@router.put(
    "/reglas-negocio/{codigo}",
    operation_id="NOTReglaNegocioSolicitar",
    status_code=202,
    response_model=SolicitudAceptada,
    dependencies=[Depends(require_roles("ADMIN")), Depends(ritmo.acciones)],
    openapi_extra={"x-roles": ["ADMIN"]},
)
def solicitar_cambio_regla(
    codigo: Annotated[reglas.CodigoRegla, Path()],
    datos: reglas.ReglaNegocioEntrada,
    request: Request,
    actor: ActorActual,
    cola: Cola,
    usuario: Actual,
) -> SolicitudAceptada:
    """Pide el cambio; rige cuando otra persona con parametros:aprobar lo aprueba."""
    id_solicitud = cola.solicitar(
        actor,
        reglas.CODIGO_OPERACION,
        Objetivo(reglas.TIPO_OBJETIVO, codigo, None),
        datos.model_dump(mode="json", by_alias=True),
        datetime.now(ZoneInfo("America/Guayaquil")).date(),
        contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)


@router.get(
    "/alertas-negocio",
    operation_id="NOTAlertasNegocioListar",
    response_model=alertas.PageAlertasNegocio,
    dependencies=[Depends(ritmo.consultas)],
)
def listar_alertas(
    alcance: Alcance,
    # Después del alcance: primero se comprueba quién consulta
    _: Annotated[
        None,
        Depends(
            solo_parametros(
                "regla",
                "estado",
                "abiertas",
                "antiguedadDias",
                "mias",
                "idUsuarioResponsable",
                "idCargoResponsable",
                "page",
                "pageSize",
            )
        ),
    ],
    conn: Coop,
    regla: Annotated[reglas.CodigoRegla | None, Query()] = None,
    estado: Annotated[alertas.EstadoAlerta | None, Query()] = None,
    id_usuario_responsable: Annotated[
        int | None, Query(alias="idUsuarioResponsable", ge=1, le=2_147_483_647)
    ] = None,
    id_cargo_responsable: Annotated[
        int | None, Query(alias="idCargoResponsable", ge=1, le=2_147_483_647)
    ] = None,
    antiguedad_dias: Annotated[
        int | None, Query(alias="antiguedadDias", ge=0, le=3650)
    ] = None,
    abiertas: Annotated[bool, Query()] = False,
    mias: Annotated[bool, Query()] = False,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> alertas.PageAlertasNegocio:
    """ADMIN y SUPERVISOR ven todas; los demás, las suyas y las de los cargos que ocupan
    hoy. Recientes primero; `antiguedadDias` trae las creadas hace al menos esos días,
    `abiertas` las que nadie ha atendido y `mias` las que esperan a quien consulta."""
    filtros = alertas.FiltrosAlertas(
        regla,
        estado,
        id_usuario_responsable,
        id_cargo_responsable,
        antiguedad_dias,
        abiertas,
        mias,
    )
    return alertas.listar(conn, alcance, filtros, page, page_size)


# Antes que /{idAlerta}: si no, se leerían como un id
@router.get(
    "/alertas-negocio/pendientes",
    operation_id="NOTAlertasNegocioPendientes",
    response_model=alertas.TotalPendientes,
)
def contar_pendientes(
    alcance: Alcance, _: Annotated[None, Depends(solo_parametros())], conn: Coop
) -> alertas.TotalPendientes:
    """Cuántas esperan a quien consulta, también si es ADMIN o SUPERVISOR."""
    return alertas.contar_pendientes(conn, alcance)


@router.get(
    "/alertas-negocio/responsables",
    operation_id="NOTAlertasNegocioResponsables",
    response_model=list[ResponsableItem],
    dependencies=[
        Depends(require_roles(*_CONSULTA_TODAS)),
        Depends(solo_parametros("q")),
    ],
    openapi_extra={"x-roles": list(_CONSULTA_TODAS)},
)
def buscar_responsables(
    conn: Annotated[Connection, Depends(seguridad)],
    q: Annotated[str, Query(max_length=100)] = "",
) -> list[ResponsableItem]:
    """Hasta 20 personas activas y cargos ocupados hoy, por nombre."""
    return [
        ResponsableItem.model_validate(dict(fila))
        for fila in organigrama.buscar_responsables(conn, q.strip(), 20)
    ]


@router.get(
    "/alertas-negocio/{idAlerta}",
    operation_id="NOTAlertaNegocioObtener",
    response_model=atencion.AlertaNegocioDetalle,
    dependencies=[Depends(ritmo.consultas)],
)
def obtener_alerta(
    id_alerta: IdAlerta, alcance: Alcance, conn: Coop
) -> atencion.AlertaNegocioDetalle:
    """Con su historial y lo que quien consulta puede hacer con ella."""
    return atencion.detalle(conn, alcance, id_alerta)


@router.post(
    "/alertas-negocio/{idAlerta}/tomar",
    operation_id="NOTAlertaNegocioTomar",
    response_model=atencion.AlertaNegocioDetalle,
    dependencies=[Depends(ritmo.acciones)],
)
def tomar_alerta(
    id_alerta: IdAlerta,
    datos: atencion.TomarEntrada,
    request: Request,
    alcance: Alcance,
    usuario: Actual,
    conn: Coop,
) -> atencion.AlertaNegocioDetalle:
    """Solo su responsable. 409 si la alerta cambió desde que se leyó `version`."""
    cambio = atencion.Cambio("tomar", datos.version)
    ip = ip_cliente(request.scope)
    return atencion.cambiar(conn, alcance, usuario, ip, id_alerta, cambio)


@router.post(
    "/alertas-negocio/{idAlerta}/atender",
    operation_id="NOTAlertaNegocioAtender",
    response_model=atencion.AlertaNegocioDetalle,
    dependencies=[Depends(ritmo.acciones)],
)
def atender_alerta(
    id_alerta: IdAlerta,
    datos: atencion.AtenderEntrada,
    request: Request,
    alcance: Alcance,
    usuario: Actual,
    conn: Coop,
) -> atencion.AlertaNegocioDetalle:
    """Solo su responsable, con comentario. Después no admite más cambios."""
    cambio = atencion.Cambio("atender", datos.version, datos.comentario)
    ip = ip_cliente(request.scope)
    return atencion.cambiar(conn, alcance, usuario, ip, id_alerta, cambio)


@router.post(
    "/alertas-negocio/{idAlerta}/reasignar",
    operation_id="NOTAlertaNegocioReasignar",
    response_model=atencion.AlertaNegocioDetalle,
    dependencies=[Depends(ritmo.acciones)],
)
def reasignar_alerta(
    id_alerta: IdAlerta,
    datos: atencion.ReasignarEntrada,
    request: Request,
    alcance: Alcance,
    usuario: Actual,
    conn: Coop,
) -> atencion.AlertaNegocioDetalle:
    """ADMIN y SUPERVISOR; vuelve a quedar pendiente y se avisa al nuevo responsable.
    Sin ese rol: 403 si la alerta es suya y 404 si es ajena."""
    ip = ip_cliente(request.scope)
    return atencion.reasignar(conn, alcance, usuario, ip, id_alerta, datos)
