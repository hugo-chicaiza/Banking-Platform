"""API de aprobaciones con identidad efectiva y contexto multiagencia existentes."""

from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import ConfigDict, Field, field_validator

from app.core import csv as exportacion
from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente, obtener_trace_id
from app.core.api.schemas import CamelModel
from app.core.security import audit
from app.core.security.auth import UsuarioActual, require_auth, require_roles
from app.core.tareas.planificador import lifespan
from app.modules.aprobaciones import identidad, lecturas
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.contratos import (
    DETALLE_OPENAPI,
    Aprobacion,
    Bandeja,
    Cancelacion,
    EstadoSolicitud,
    FiltrosHistorial,
    HistorialAprobaciones,
    IdSolicitud,
    IndicadoresAprobacion,
    IndicadoresEntrada,
    Rechazo,
    SolicitudAceptada,
    SolicitudDetalle,
)
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.motores import motor
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio, delegable
from app.modules.auth.agencias import exigir_matriz


class ResolucionSolicitud(CamelModel):
    id_solicitud: IdSolicitud
    estado: EstadoSolicitud


router = APIRouter(
    prefix="/aprobaciones",
    tags=["Aprobaciones"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth)],
    lifespan=lifespan,
)
Id = Annotated[int, Path(alias="idSolicitud", gt=0, le=9223372036854775807)]


class Solicitar(CamelModel):
    model_config = ConfigDict(extra="forbid")
    codigo_transaccion: str = Field(
        min_length=1, max_length=20, pattern=r"^[A-Z0-9-]+$"
    )
    tipo_objetivo: str = Field(min_length=1, max_length=40)
    id_objetivo: str = Field(min_length=1, max_length=60)
    id_agencia: str | None = Field(default=None, pattern=r"^[0-9]{3}$")
    contenido: dict[str, Any]

    @field_validator("id_agencia")
    @classmethod
    def agencia_valida(cls, valor: str | None) -> str | None:
        if valor == "000":
            raise ValueError("La agencia 000 no es valida.")
        return valor


def servicio() -> Servicio:
    return Servicio(motor("seguridad"), motor("cooperativa"), registro_inicial())


def actual(usuario: UsuarioActual) -> Actor:
    if not usuario.id_organizacion:
        raise problema(
            403, "ORGANIZACION_NO_AUTORIZADA", "La sesion no tiene organizacion."
        )
    return identidad.vigente(usuario.id_usuario, usuario.id_organizacion)


Actual = Annotated[Actor, Depends(actual)]
Cola = Annotated[Servicio, Depends(servicio)]


def contexto(request: Request, usuario: UsuarioActual) -> ContextoAuditoria:
    return ContextoAuditoria(
        usuario.id_sesion,
        ip_cliente(request.scope),
        obtener_trace_id(request.scope),
        agencia_actor=usuario.agencia(),
    )


def alcance_operativo(actor: Actor, usuario, agencia: str | None) -> None:
    actor.alcance(agencia)
    if not actor.global_admin and agencia is not None and usuario.agencia() != agencia:
        raise problema(
            404,
            "SOLICITUD_NO_ENCONTRADA",
            "El recurso no corresponde a la agencia operativa.",
        )


@router.get("/accesos")
def accesos(actor: Actual, cola: Cola, usuario: UsuarioActual) -> dict[str, Any]:
    ver_corte = lecturas.puede_ver_corte(usuario)
    delegaciones = cola.delegaciones(actor, tolerante=True)
    propia = lecturas.listar(
        cola,
        actor,
        "mias",
        1,
        1,
        None if actor.global_admin else usuario.agencia(),
        ver_corte=ver_corte,
        delegaciones=delegaciones,
    )
    operaciones = [
        op
        for op in cola.registro.operaciones()
        if ver_corte or op.codigo != "CON-CORTE-E201"
    ]
    creador = any(set(actor.roles) & op.roles_ejecucion for op in operaciones)
    aprobador = any(
        op.permite_aprobar(actor)
        or (
            delegable(op) and any(op.permite_aprobar(d.delegante) for d in delegaciones)
        )
        for op in operaciones
    )
    return {
        "puedeVer": creador
        or aprobador
        or propia.total > 0
        or (ver_corte and "ADMIN" in actor.roles)
        or "AUDITOR" in actor.roles
        or exportacion.PERMISO_EXPORTAR in actor.permisos,
        "puedeSolicitar": creador,
        "pendientesParaMi": propia.pendientes_para_mi,
        "diasResaltar": propia.dias_resaltar,
    }


@router.get("", response_model=Bandeja, responses=exportacion.RESPUESTA_CSV)
def bandeja(
    request: Request,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
    bandeja: Literal["pendientes", "mias", "resueltas", "aprobadas"] = "pendientes",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    formato: Literal["csv"] | None = None,
    estado: Literal["Ejecutada", "Rechazada", "Cancelada", "Fallida"] | None = None,
) -> Bandeja | Response:
    """La bandeja aprobadas muestra cortes E2-01 pendientes de aplicación en Matriz."""
    if formato == "csv":
        exportacion.autorizar(usuario)
    if estado is not None and bandeja != "resueltas":
        raise problema(
            422,
            "FILTRO_ESTADO_NO_APLICA",
            "El estado solo filtra las solicitudes resueltas.",
        )
    resultado = lecturas.listar(
        cola,
        actor,
        bandeja,
        page,
        page_size,
        None if actor.global_admin else usuario.agencia(),
        estado=estado,
        ver_corte=lecturas.puede_ver_corte(usuario),
    )
    if formato is None:
        return resultado
    return exportacion.responder_csv(
        usuario,
        ip_cliente(request.scope),
        "aprobaciones",
        "Seguridad.SolicitudAprobacion",
        (
            "idSolicitud",
            "operacion",
            "agencia",
            "estado",
            "solicitante",
            "fechaSolicitud",
            "resolutor",
            "fechaResolucion",
        ),
        (
            (
                s.id_solicitud,
                s.codigo_transaccion,
                s.id_agencia,
                s.estado,
                s.solicitante.nombre,
                s.fecha_solicitud,
                s.resolutor.nombre if s.resolutor else None,
                s.fecha_resolucion,
            )
            for s in resultado.items
        ),
    )


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@router.get("/notificaciones", dependencies=[Depends(_sin_cache)])
def notificaciones(actor: Actual, cola: Cola, usuario: UsuarioActual) -> dict:
    return lecturas.notificaciones(
        cola,
        actor,
        None if actor.global_admin else usuario.agencia(),
        ver_corte=lecturas.puede_ver_corte(usuario),
    )


@router.post("", status_code=202, response_model=SolicitudAceptada)
def solicitar(
    datos: Solicitar,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
    request: Request,
) -> SolicitudAceptada:
    operacion = cola.registro.obtener(datos.codigo_transaccion, datos.tipo_objetivo)
    if not operacion.solicitud_directa:
        raise problema(
            403, "SIN_PERMISO", "Use la ruta de la operacion para solicitar el cambio."
        )
    alcance_operativo(actor, usuario, datos.id_agencia)
    id_ = cola.solicitar(
        actor,
        datos.codigo_transaccion,
        Objetivo(datos.tipo_objetivo, datos.id_objetivo, datos.id_agencia),
        datos.contenido,
        datetime.now(ZoneInfo("America/Guayaquil")).date(),
        contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_)


_ROLES_HISTORIAL = ("ADMIN", "SUPERVISOR", "AUDITOR")


_DEP_HISTORIAL = [Depends(require_roles(*_ROLES_HISTORIAL)), Depends(_sin_cache)]
_X_HISTORIAL = {"x-roles": list(_ROLES_HISTORIAL)}


def _auditar_consulta(
    usuario: UsuarioActual,
    request: Request,
    descripcion: str,
    filtros: dict[str, Any],
) -> None:
    audit.registrar(
        audit.EventoAuditoria(
            accion="APR_HISTORIAL_CONSULTA",
            tabla="Seguridad.SolicitudAprobacion",
            id_registro=None,
            resultado="Exitoso",
            usuario=usuario.interno(),
            ip=ip_cliente(request.scope),
            descripcion=descripcion,
            roles=usuario.roles_texto(),
            agencia=usuario.agencia(),
            sesion=usuario.id_sesion,
            cambios={"filtros": {k: v for k, v in filtros.items() if v is not None}},
        )
    )


def _exigir_sin_query(request: Request) -> None:
    if request.query_params:
        raise problema(
            400,
            "FILTROS_EN_URL",
            "Los filtros deben enviarse en el cuerpo de la peticion, no en la URL.",
        )


@router.post(
    "/historial/busqueda",
    response_model=HistorialAprobaciones,
    dependencies=_DEP_HISTORIAL,
    openapi_extra=_X_HISTORIAL,
)
def buscar_historial(
    filtros: FiltrosHistorial,
    request: Request,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
) -> HistorialAprobaciones:
    """Historial paginado de aprobaciones con filtros en el cuerpo (E8-07)."""
    _exigir_sin_query(request)
    datos = filtros.model_dump()
    resultado = lecturas.historial(
        cola, actor, datos, ver_corte=lecturas.puede_ver_corte(usuario)
    )
    _auditar_consulta(usuario, request, f"historial filas={resultado.total}", datos)
    return resultado


@router.post(
    "/indicadores",
    response_model=IndicadoresAprobacion,
    dependencies=_DEP_HISTORIAL,
    openapi_extra=_X_HISTORIAL,
)
def obtener_indicadores(
    entrada: IndicadoresEntrada,
    request: Request,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
) -> IndicadoresAprobacion:
    """Indicadores mensuales de aprobaciones (E8-07)."""
    _exigir_sin_query(request)
    resultado = lecturas.indicadores(
        cola,
        actor,
        entrada.anio,
        entrada.mes,
        entrada.agencia,
        ver_corte=lecturas.puede_ver_corte(usuario),
    )
    _auditar_consulta(
        usuario,
        request,
        f"indicadores {entrada.anio}-{entrada.mes:02d} total={resultado.total}",
        entrada.model_dump(),
    )
    return resultado


def _es_lectura_supervision(
    actor: Actor, cola: Servicio, datos: SolicitudDetalle
) -> bool:
    if datos.solicitante.sujeto == actor.sujeto:
        return False
    if not (set(_ROLES_HISTORIAL) & set(actor.roles)):
        return False
    try:
        operacion = cola.registro.obtener(datos.codigo_transaccion, datos.tipo_objetivo)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        return True
    # `puede_aprobar` ya considera los encargos vigentes
    return not (operacion.permite_aprobar(actor) or datos.puede_aprobar)


@router.get(
    "/{idSolicitud}", response_model=SolicitudDetalle, openapi_extra=DETALLE_OPENAPI
)
def ficha(
    id_: Id, actor: Actual, cola: Cola, usuario: UsuarioActual, request: Request
) -> SolicitudDetalle:
    """En SEG-DIRECTORIO solo decide otro ADMIN sin CAJERO ni ASESOR con
    seg:directorio:aprobar directo. El solicitante y el afectado quedan excluidos.
    Respetar puedeAprobar, puedeRechazar y puedeCancelar en la respuesta.
    SEG-DIRECTORIO compara roles, estado, agencia, desde, hasta y soporte.
    Alta indica existe=false en antes y muestra persona al decisor. Baja con
    finInmediato corta el acceso al ejecutar. No reconstruir históricos incompletos.
    """
    datos = comprobar_agencia(id_, actor, cola, usuario)
    if _es_lectura_supervision(actor, cola, datos):
        audit.registrar(
            audit.EventoAuditoria(
                accion="APR_HISTORIAL_CONSULTA",
                tabla="Seguridad.SolicitudAprobacion",
                id_registro=str(id_),
                resultado="Exitoso",
                usuario=usuario.interno(),
                ip=ip_cliente(request.scope),
                descripcion=f"detalle supervision solicitud={id_}",
                roles=usuario.roles_texto(),
                agencia=usuario.agencia(),
                sesion=usuario.id_sesion,
                cambios=None,
            )
        )
    return datos


def comprobar_agencia(
    id_: int, actor: Actor, cola: Servicio, usuario: UsuarioActual
) -> SolicitudDetalle:
    datos = lecturas.detalle(cola, actor, id_)
    if datos.codigo_transaccion == "CON-CORTE-E201":
        exigir_matriz(usuario)
    alcance_operativo(actor, usuario, datos.id_agencia)
    return datos


@router.post("/{idSolicitud}/aprobar", responses={200: {"model": ResolucionSolicitud}})
def aprobar(
    id_: Id,
    datos: Aprobacion,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
    request: Request,
) -> dict[str, Any]:
    """Aprueba una solicitud ajena. E2-01 requiere hashPlan y comentario.
    SEG-DIRECTORIO devuelve 409 COMPARACION_INCOMPLETA si faltan evidencias.
    Conservar la solicitud y usar solo las acciones autorizadas del detalle.
    """
    comprobar_agencia(id_, actor, cola, usuario)
    if datos.hash_plan is not None:
        return cola.aprobar(
            actor,
            id_,
            datos.comentario,
            contexto(request, usuario),
            hash_plan=datos.hash_plan,
        )
    return cola.aprobar(actor, id_, datos.comentario, contexto(request, usuario))


@router.post("/{idSolicitud}/rechazar", responses={200: {"model": ResolucionSolicitud}})
def rechazar(
    id_: Id,
    datos: Rechazo,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
    request: Request,
) -> dict[str, Any]:
    comprobar_agencia(id_, actor, cola, usuario)
    return cola.resolver(
        actor, id_, "Rechazada", datos.comentario, contexto(request, usuario)
    )


@router.post("/{idSolicitud}/cancelar", responses={200: {"model": ResolucionSolicitud}})
def cancelar(
    id_: Id,
    datos: Cancelacion,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
    request: Request,
) -> dict[str, Any]:
    comprobar_agencia(id_, actor, cola, usuario)
    return cola.resolver(
        actor,
        id_,
        "Cancelada",
        datos.comentario or "Cancelada por el solicitante",
        contexto(request, usuario),
    )


@router.post(
    "/{idSolicitud}/cerrar-fallida", responses={200: {"model": ResolucionSolicitud}}
)
def cerrar_fallida(
    id_: Id,
    datos: Rechazo,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
    request: Request,
) -> dict[str, Any]:
    """Resolucion administrativa: una solicitud aprobada que no pudo aplicarse.

    Exige el permiso de aprobacion de la operacion, otra persona distinta del
    solicitante, justificacion e intentos fallidos registrados. Solo cierra como
    Fallida cuando se confirma que la operacion no se aplico.
    """
    comprobar_agencia(id_, actor, cola, usuario)
    return cola.cerrar_fallida(actor, id_, datos.comentario, contexto(request, usuario))


@router.post("/{idSolicitud}/revocar", responses={200: {"model": ResolucionSolicitud}})
def revocar(
    id_: Id,
    datos: Rechazo,
    actor: Actual,
    cola: Cola,
    usuario: UsuarioActual,
    request: Request,
) -> dict[str, Any]:
    """Revoca un corte E2-01 aprobado sin efecto. Devuelve Fallida con código CORTE_REVOCADO."""
    comprobar_agencia(id_, actor, cola, usuario)
    return cola.cerrar_fallida(
        actor, id_, datos.comentario, contexto(request, usuario), revocar=True
    )
