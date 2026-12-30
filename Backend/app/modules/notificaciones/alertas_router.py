"""Reglas y alertas de negocio (NOT-I04). Aparte del historial de avisos, que exige
matriz: aquí cada responsable consulta lo suyo desde cualquier agencia."""

from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa, get_engine
from app.core.security.auth import Usuario, require_auth, require_roles
from app.core.security.operador import exigir_id_interno
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.router import Actual as ActorActual
from app.modules.aprobaciones.router import Cola, contexto
from app.modules.notificaciones import alertas_negocio as alertas
from app.modules.notificaciones import reglas_negocio as reglas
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


def _alcance(usuario: Actual) -> alertas.Alcance:
    """Los cargos se leen en SeguridadDB antes de abrir la conexión de CooperativaDB."""
    id_interno = exigir_id_interno(usuario.interno())
    if set(usuario.roles) & set(_CONSULTA_TODAS):
        return alertas.Alcance(True, id_interno)
    with get_engine("seguridad").connect() as conn:
        cargos = organigrama.cargos_de(conn, id_interno)
    return alertas.Alcance(False, id_interno, frozenset(cargos))


Alcance = Annotated[alertas.Alcance, Depends(_alcance)]


@router.get(
    "/reglas-negocio",
    operation_id="NOTReglasNegocioListar",
    response_model=list[reglas.ReglaNegocioItem],
    dependencies=[Depends(require_roles(*_CONSULTA_TODAS))],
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
    dependencies=[Depends(require_roles("ADMIN"))],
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
)
def listar_alertas(
    alcance: Alcance,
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
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> alertas.PageAlertasNegocio:
    """ADMIN y SUPERVISOR ven todas; los demás, las suyas y las de los cargos que ocupan
    hoy. Recientes primero; `antiguedadDias` trae las creadas hace al menos esos días."""
    filtros = alertas.FiltrosAlertas(
        regla, estado, id_usuario_responsable, id_cargo_responsable, antiguedad_dias
    )
    return alertas.listar(conn, alcance, filtros, page, page_size)


@router.get(
    "/alertas-negocio/{idAlerta}",
    operation_id="NOTAlertaNegocioObtener",
    response_model=alertas.AlertaNegocioItem,
)
def obtener_alerta(
    id_alerta: Annotated[int, Path(alias="idAlerta", ge=1, le=2**53 - 1)],
    alcance: Alcance,
    conn: Coop,
) -> alertas.AlertaNegocioItem:
    return alertas.obtener(conn, alcance, id_alerta)
