"""Organización · Mantenimiento de agencias y entidad.

Sin DELETE: la baja es lógica por Estado. Solo ADMIN (decisión del responsable,
2026-11-12). La identidad es la sesión de WorkOS; el UsuarioID de auditoría es el mismo
vínculo que usan todos los módulos (require_auth / UsuarioAuditoria).
"""

from datetime import datetime
from typing import Annotated, Any, Literal, TypeVar
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import Connection

from app.core import csv as exportacion
from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    problema,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente, obtener_trace_id
from app.core.database.db import cooperativa
from app.core.security.auth import (
    Usuario,
    UsuarioActual,
    UsuarioAuditoria,
    require_auth,
    require_roles,
)
from app.core.security.operador import auditar
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.boveda.schemas import INT32_MAX
from app.modules.organizacion import (
    actividades,
    autorizaciones,
    bovedas_agencia,
    campos_oficina,
    segmento,
    service,
)
from app.modules.organizacion.aprobacion import (
    CODIGO_BAJA,
    TIPO_AUTORIZACION,
    TIPO_MATRIZ,
    TIPO_OBJETIVO,
    TIPO_TERCEROS,
)
from app.modules.organizacion.schemas import (
    ActividadConfigurada,
    Agencia,
    AgenciaCreate,
    AgenciaEstado,
    AgenciaEstadoUpdate,
    AgenciaUpdate,
    AutorizacionOperacion,
    AutorizacionRegistrada,
    BovedaAgencia,
    BovedaAgenciaCreate,
    BovedaEstadoUpdate,
    CierreAgencia,
    ConfiguracionBovedasAgencia,
    Entidad,
    EntidadCreate,
    EntidadUpdate,
    EstadoAgencia,
    MatrizOficina,
    PresentacionInstitucion,
    PropuestaCierreAgencia,
    PropuestaEliminacionAgencia,
    ReasignacionCuentas,
    RestauracionAgencia,
    SegmentoRegistro,
    SegmentoVigencia,
    SituacionCierre,
    TercerosSolicitud,
    TipoAgencia,
)
from app.modules.parametros.service import hoy

_ROLES = ["ADMIN"]
# Consultar agencias y sus bóvedas; escribir sigue siendo solo de ADMIN (2026-12-03)
_CONSULTA = ["ADMIN", "SUPERVISOR", "AUDITOR"]
router_publico = APIRouter(
    prefix="/institucion", tags=["Institución"], route_class=ProblemDetailsRoute
)


@router_publico.get(
    "",
    response_model=PresentacionInstitucion,
    operation_id="InstitucionConsultar",
    responses={503: RESPUESTAS_ERROR[503]},
)
def consultar_institucion(response: Response) -> PresentacionInstitucion:
    """Solo presentación pública para login/encabezados. No escribe ni usa WorkOS."""
    response.headers["Cache-Control"] = "no-store"
    return service.obtener_presentacion()


@router_publico.get(
    "/sesion",
    response_model=PresentacionInstitucion,
    operation_id="InstitucionConsultarSesion",
    dependencies=[Depends(require_auth)],
    responses={**RESPUESTAS_ERROR, 503: RESPUESTAS_ERROR[503]},
)
def consultar_institucion_sesion(response: Response) -> PresentacionInstitucion:
    """Presentación de la cooperativa de la sesión, para sus pantallas."""
    response.headers["Cache-Control"] = "no-store"
    return service.obtener_presentacion()


_ACEPTADA: dict[int | str, dict[str, Any]] = {
    202: {"model": SolicitudAceptada, "description": "Solicitud pendiente"}
}


def _aviso(datos: AgenciaUpdate | AgenciaEstadoUpdate) -> dict[str, Any]:
    """Aviso de la suspensión, tal como lo aprueba la segunda persona."""
    return datos.model_dump(
        mode="json",
        by_alias=True,
        include={"fecha_aviso_cierre", "cierre_dispuesto_por_control"},
    )


def _solicitar_baja(
    request: Request,
    usuario: Usuario,
    id_agencia: str,
    *,
    confirmacion: Literal["ELIMINAR"] | None = None,
    cierre: PropuestaCierreAgencia | None = None,
    cambios: dict[str, Any] | None = None,
) -> service.SolicitarBaja:
    def solicitar(motivo: str | None) -> SolicitudAceptada:
        actor = aprobaciones.actual(usuario)
        aprobaciones.alcance_operativo(actor, usuario, id_agencia)
        contenido: dict[str, Any] = {"motivo": motivo}
        if confirmacion is not None:
            contenido.update(estado="E", confirmacion=confirmacion)
        if cierre is not None:
            contenido = cierre.model_dump(mode="json", by_alias=True)
        if cambios is not None:
            contenido = {**cambios, "motivo": motivo}
        id_solicitud = aprobaciones.servicio().solicitar(
            actor,
            CODIGO_BAJA,
            Objetivo(TIPO_OBJETIVO, id_agencia, id_agencia),
            contenido,
            datetime.now(ZoneInfo("America/Guayaquil")).date(),
            aprobaciones.contexto(request, usuario),
        )
        return SolicitudAceptada(id_solicitud=id_solicitud)

    return solicitar


router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth)],
)

Db = Annotated[Connection, Depends(cooperativa)]
IdAgenciaPath = Annotated[str, Path(pattern=r"^[0-9A-Z]{3}$")]
router.include_router(campos_oficina.router)
IdBovedaPath = Annotated[int, Path(alias="idBoveda", gt=0, le=INT32_MAX)]


def autorizar_listado_agencias(
    request: Request, usuario: UsuarioActual, formato: Literal["csv"] | None = None
) -> Usuario:
    directorio = request.url.path.endswith("/directorio-agencias")
    if formato == "csv" or (
        directorio and exportacion.PERMISO_EXPORTAR in usuario.permisos
    ):
        exportacion.autorizar(usuario)
    else:
        roles = ("ADMIN", "AUDITOR") if directorio else _CONSULTA
        require_roles(*roles)(usuario, request)
    return usuario


_ESTADO_AGENCIA = {"A": "Activo", "I": "Inactivo", "C": "Cerrado", "E": "Eliminado"}


@router.get(
    "/organizacion/agencias",
    tags=["organizacion"],
    operation_id="AgenciaListar",
    response_model=list[Agencia],
    responses=exportacion.RESPUESTA_CSV,
    dependencies=[Depends(solo_parametros("estado", "formato", "q"))],
    openapi_extra={"x-roles": _ROLES},
)
@router.get(
    "/seguridad/directorio-agencias",
    operation_id="OrganizacionDirectorioAgencias",
    response_model=list[Agencia],
    responses=exportacion.RESPUESTA_CSV,
    dependencies=[Depends(solo_parametros("estado", "formato", "q"))],
)
def listar_agencias(
    request: Request,
    usuario: Annotated[Usuario, Depends(autorizar_listado_agencias)],
    conn: Db,
    estado: EstadoAgencia | None = None,
    formato: Literal["csv"] | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[Agencia] | Response:
    agencias = service.listar_agencias(conn, estado)
    if request.url.path.endswith("/organizacion/agencias"):
        # Las cerradas solo se listan cuando se piden
        visibles = ("C",) if estado == "C" else ("A", "I")
        agencias = [agencia for agencia in agencias if agencia.estado in visibles]
    if q:
        busqueda = q.strip().upper()
        agencias = [
            a
            for a in agencias
            if busqueda in a.codigo.upper() or busqueda in a.id_agencia
        ]
    if formato is None:
        return agencias
    return exportacion.responder_csv(
        usuario,
        ip_cliente(request.scope),
        "agencias",
        "Organizacion.Agencia",
        ("idAgencia", "codigo", "tipoAgencia", "estado"),
        (
            (
                a.id_agencia,
                a.codigo,
                a.tipo_agencia,
                _ESTADO_AGENCIA.get(a.estado, a.estado),
            )
            for a in agencias
        ),
    )


@router.post(
    "/organizacion/agencias",
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaCrear",
    response_model=Agencia,
    status_code=201,
    dependencies=[
        Depends(require_roles(*_ROLES)),
        Depends(solo_parametros()),
    ],
    openapi_extra={"x-roles": _ROLES},
)
@router.post(
    "/agencias",
    tags=["organizacion"],
    operation_id="ORG01",
    response_model=Agencia,
    status_code=201,
    dependencies=[
        Depends(require_roles(*_ROLES)),
        Depends(solo_parametros()),
    ],
    openapi_extra={"x-roles": _ROLES},
)
def crear_agencia(
    payload: AgenciaCreate,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_auth)],
    creado_por: UsuarioAuditoria,
    conn: Db,
) -> Agencia:
    """Crea una agencia en Estado 'I'. SQL genera idAgencia automáticamente."""
    return service.crear_agencia(
        conn,
        payload,
        creado_por,
        ip_cliente(request.scope),
        obtener_trace_id(request.scope),
        usuario,
    )


@router.get(
    "/organizacion/agencias/{id_agencia}",
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaObtener",
    response_model=Agencia,
    dependencies=[Depends(require_roles(*_CONSULTA)), Depends(solo_parametros())],
    openapi_extra={"x-roles": _CONSULTA},
)
@router.get(
    "/agencias/{id_agencia}",
    tags=["organizacion"],
    operation_id="AgenciaObtener",
    response_model=Agencia,
    dependencies=[Depends(solo_parametros()), Depends(require_roles(*_CONSULTA))],
    openapi_extra={"x-roles": _CONSULTA},
)
def obtener_agencia(id_agencia: IdAgenciaPath, conn: Db) -> Agencia:
    return service.obtener_agencia(conn, id_agencia)


@router.patch(
    "/organizacion/agencias/{id_agencia}",
    responses=_ACEPTADA,
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaEditar",
    response_model=Agencia,
    dependencies=[
        Depends(require_roles(*_ROLES)),
        Depends(solo_parametros()),
    ],
    openapi_extra={"x-roles": _ROLES},
)
@router.patch(
    "/agencias/{id_agencia}",
    responses=_ACEPTADA,
    tags=["organizacion"],
    operation_id="ORG02",
    response_model=Agencia,
    dependencies=[
        Depends(require_roles(*_ROLES)),
        Depends(solo_parametros()),
    ],
    openapi_extra={"x-roles": _ROLES},
)
def actualizar_agencia(
    id_agencia: IdAgenciaPath,
    payload: AgenciaUpdate,
    request: Request,
    response: Response,
    usuario: Annotated[Usuario, Depends(require_auth)],
    modificado_por: UsuarioAuditoria,
    conn: Db,
) -> Agencia | Response:
    """Actualiza datos y permite reactivar la agencia. La baja requiere una segunda persona."""
    resultado = service.actualizar_agencia(
        conn,
        id_agencia,
        payload,
        modificado_por,
        ip_cliente(request.scope),
        obtener_trace_id(request.scope),
        usuario,
        _solicitar_baja(
            request,
            usuario,
            id_agencia,
            cambios=_aviso(payload)
            if payload.estado == "I"
            else {"estado": "T", "tipoAgencia": payload.tipo_agencia}
            if payload.tipo_agencia is not None
            else None,
        ),
    )
    return _respuesta_estado(resultado, response)


# Endpoint heredado del compañero: conservar ruta, operación y auditoría.
T = TypeVar("T", Agencia, AgenciaEstado)


def _respuesta_estado(
    resultado: T | SolicitudAceptada, response: Response
) -> T | Response:
    if isinstance(resultado, SolicitudAceptada):
        return JSONResponse(
            resultado.model_dump(mode="json", by_alias=True),
            status_code=202,
            headers=dict(response.headers),
        )
    return resultado


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"


@router.patch(
    "/organizacion/agencias/{id_agencia}/estado",
    response_model=AgenciaEstado,
    responses=_ACEPTADA,
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaCambiarEstado",
    openapi_extra={"x-roles": _ROLES},
    dependencies=[
        Depends(require_roles(*_ROLES)),
        Depends(solo_parametros()),
        Depends(_sin_cache),
    ],
)
@router.patch(
    "/agencias/{id_agencia}/estado",
    responses=_ACEPTADA,
    response_model=AgenciaEstado,
    tags=["organizacion"],
    operation_id="AgenciaCambiarEstado",
    openapi_extra={"x-roles": _ROLES},
    dependencies=[
        Depends(require_roles(*_ROLES)),
        Depends(solo_parametros()),
        Depends(_sin_cache),
    ],
)
def cambiar_estado(
    id_agencia: Annotated[str, Path(min_length=3, max_length=3)],
    datos: Annotated[
        AgenciaEstadoUpdate | PropuestaEliminacionAgencia, Body(discriminator="estado")
    ],
    conn: Db,
    request: Request,
    response: Response,
    usuario: Annotated[Usuario, Depends(require_auth)],
) -> AgenciaEstado | Response:
    """Para eliminar una agencia inactiva, envíe estado E, motivo y confirmacion ELIMINAR."""
    if isinstance(datos, PropuestaEliminacionAgencia):
        solicitar = _solicitar_baja(
            request, usuario, id_agencia, confirmacion=datos.confirmacion
        )
        return _respuesta_estado(solicitar(datos.motivo), response)
    if datos.estado == "I":
        resultado = service.solicitar_estado_inactivo(
            conn,
            id_agencia,
            datos.motivo,
            _solicitar_baja(request, usuario, id_agencia, cambios=_aviso(datos)),
        )
        return _respuesta_estado(resultado, response)
    resultado, _ = service.cambiar_estado(
        conn,
        id_agencia,
        datos.estado,
        actor=usuario,
        ip=ip_cliente(request.scope),
        trace_id=obtener_trace_id(request.scope),
        motivo=datos.motivo,
    )
    return resultado


@router.post(
    "/organizacion/agencias/{id_agencia}/restauracion",
    response_model=AgenciaEstado,
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaRestaurar",
    openapi_extra={"x-roles": _ROLES},
    dependencies=[
        Depends(require_roles(*_ROLES)),
        Depends(solo_parametros()),
        Depends(_sin_cache),
    ],
)
def restaurar_agencia(
    id_agencia: IdAgenciaPath,
    datos: RestauracionAgencia,
    conn: Db,
    request: Request,
    usuario: UsuarioActual,
    modificado_por: UsuarioAuditoria,
) -> AgenciaEstado:
    """Restaura una agencia eliminada a Inactiva."""
    actor = aprobaciones.actual(usuario)
    if "ADMIN" not in actor.roles:
        raise problema(403, "SIN_PERMISO", "No tiene acceso a esta operación.")
    aprobaciones.alcance_operativo(actor, usuario, id_agencia)
    return service.restaurar_agencia(
        conn,
        id_agencia,
        datos.motivo,
        modificado_por,
        usuario,
        ip_cliente(request.scope),
        obtener_trace_id(request.scope),
    )


@router.get(
    "/organizacion/agencias/{id_agencia}/bovedas",
    response_model=ConfiguracionBovedasAgencia,
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaListarBovedas",
    dependencies=[
        Depends(require_roles(*_CONSULTA)),
        Depends(solo_parametros()),
        Depends(_sin_cache),
    ],
    openapi_extra={"x-roles": _CONSULTA},
)
def listar_bovedas_agencia(
    id_agencia: IdAgenciaPath, usuario: UsuarioActual, conn: Db
) -> ConfiguracionBovedasAgencia:
    actor = aprobaciones.actual(usuario)
    aprobaciones.alcance_operativo(actor, usuario, id_agencia)
    return bovedas_agencia.consultar(conn, id_agencia)


@router.post(
    "/organizacion/agencias/{id_agencia}/bovedas",
    response_model=BovedaAgencia,
    status_code=201,
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaCrearBoveda",
    dependencies=[
        Depends(require_roles(*_ROLES)),
        Depends(solo_parametros()),
        Depends(_sin_cache),
    ],
    openapi_extra={"x-roles": _ROLES},
)
def crear_boveda_agencia(
    id_agencia: IdAgenciaPath,
    datos: BovedaAgenciaCreate,
    request: Request,
    usuario: UsuarioActual,
    conn: Db,
) -> BovedaAgencia:
    actor = aprobaciones.actual(usuario)
    aprobaciones.alcance_operativo(actor, usuario, id_agencia)
    return bovedas_agencia.crear(
        conn, id_agencia, datos, actor, aprobaciones.contexto(request, usuario)
    )


@router.patch(
    "/organizacion/agencias/{id_agencia}/bovedas/{idBoveda}/estado",
    response_model=BovedaAgencia,
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaCambiarEstadoBoveda",
    dependencies=[
        Depends(require_roles(*_ROLES)),
        Depends(solo_parametros()),
        Depends(_sin_cache),
    ],
    openapi_extra={"x-roles": _ROLES},
)
def cambiar_estado_boveda_agencia(
    id_agencia: IdAgenciaPath,
    id_boveda: IdBovedaPath,
    datos: BovedaEstadoUpdate,
    request: Request,
    usuario: UsuarioActual,
    conn: Db,
) -> BovedaAgencia:
    actor = aprobaciones.actual(usuario)
    aprobaciones.alcance_operativo(actor, usuario, id_agencia)
    return bovedas_agencia.cambiar_estado(
        conn,
        id_agencia,
        id_boveda,
        datos,
        actor,
        aprobaciones.contexto(request, usuario),
    )


@router.get(
    "/organizacion/entidad",
    tags=["Organización"],
    response_model=Entidad,
    operation_id="EntidadObtener",
    summary="Obtener la entidad",
    openapi_extra={"x-roles": ["ASESOR", "ADMIN"]},
    dependencies=[
        Depends(_sin_cache),
        Depends(require_roles("ASESOR", "ADMIN")),
        Depends(solo_parametros()),
    ],
)
def obtener_entidad(conn: Db) -> Entidad:
    """Devuelve la entidad en curso, incluso si está inactiva.

    Requiere sesión y rol ASESOR o ADMIN. Si falta el registro, responde
    404 ENTIDAD_NO_ENCONTRADA.
    """
    return service.obtener_entidad(conn)


@router.post(
    "/organizacion/entidad",
    tags=["Organización"],
    response_model=Entidad,
    status_code=201,
    operation_id="EntidadCrear",
    summary="Crear la entidad",
    openapi_extra={"x-roles": ["ADMIN"]},
    dependencies=[Depends(solo_parametros()), Depends(_sin_cache)],
)
def crear_entidad(
    datos: EntidadCreate,
    conn: Db,
    request: Request,
    modificado_por: UsuarioAuditoria,
    usuario: Annotated[Usuario, Depends(require_roles("ADMIN"))],
) -> Entidad:
    """Crea el registro de la entidad en curso. Requiere ADMIN.

    Devuelve 201 con la entidad persistida. Si el registro ya existe, responde
    409 ENTIDAD_YA_EXISTE. Los campos idEntidad, fechaRegistro y modificadoPor
    son administrados por el backend. SQL Server asigna FechaRegistro y
    ModificadoPor se obtiene de la sesión. El contrato exige ruc, razonSocial,
    fechaConstitucion, representanteLegal e identificacionRepresentante.
    TipoOrganizacion toma 'Cooperativa de Ahorro y Credito' y Estado toma 'A'
    cuando se omiten. Los campos anulables omitidos se guardan como NULL.
    La creación se audita después del commit.
    """
    resultado = service.crear_entidad(conn, datos, modificado_por)
    with auditar(
        "CREAR_ENTIDAD",
        "Organizacion.Entidad",
        usuario,
        ip_cliente(request.scope),
        "alta",
        str(resultado.id_entidad),
    ):
        pass
    return resultado


@router.patch(
    "/organizacion/entidad",
    tags=["Organización"],
    response_model=Entidad,
    operation_id="EntidadEditar",
    summary="Editar parcialmente la entidad",
    openapi_extra={"x-roles": ["ADMIN"]},
    dependencies=[Depends(solo_parametros()), Depends(_sin_cache)],
)
def editar_entidad(
    datos: EntidadUpdate,
    conn: Db,
    request: Request,
    modificado_por: UsuarioAuditoria,
    usuario: Annotated[Usuario, Depends(require_roles("ADMIN"))],
) -> Entidad:
    """Actualiza la entidad en curso y devuelve todos sus datos persistidos.

    Requiere ADMIN. Envíe al menos un campo editable. Omitir un campo conserva
    su valor y null vacía los campos anulables. Los campos idEntidad,
    fechaRegistro y modificadoPor son administrados por el backend.
    ModificadoPor se obtiene de la sesión. Un cuerpo inválido responde
    400 DATOS_INVALIDOS. Una entidad inexistente responde
    404 ENTIDAD_NO_ENCONTRADA. Repetir los valores actuales devuelve 200
    sin otra escritura de auditoría. Los cambios efectivos se auditan
    después del commit mediante el mecanismo best-effort existente.
    """
    resultado, campos = service.editar_entidad(conn, datos, modificado_por)
    if campos:
        with auditar(
            "EDITAR_ENTIDAD",
            "Organizacion.Entidad",
            usuario,
            ip_cliente(request.scope),
            "campos=" + ",".join(campos),
            str(resultado.id_entidad),
        ):
            pass
    return resultado


# --- PAR-I01: cierre con reasignación, actividades por oficina y segmento ---------

_LECTURA = [
    Depends(require_roles(*_CONSULTA)),
    Depends(solo_parametros()),
    Depends(_sin_cache),
]
_ESCRITURA = [
    Depends(require_roles(*_ROLES)),
    Depends(solo_parametros()),
    Depends(_sin_cache),
]


@router.get(
    "/organizacion/agencias/{id_agencia}/cierre",
    response_model=SituacionCierre,
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaSituacionCierre",
    dependencies=_LECTURA,
    openapi_extra={"x-roles": _CONSULTA},
)
def situacion_cierre(
    id_agencia: IdAgenciaPath, usuario: UsuarioActual, conn: Db
) -> SituacionCierre:
    """Cuentas por reasignar y lo demás que impide cerrar la oficina."""
    aprobaciones.alcance_operativo(aprobaciones.actual(usuario), usuario, id_agencia)
    return service.situacion_cierre(conn, id_agencia)


@router.post(
    "/organizacion/agencias/{id_agencia}/cierre/reasignacion",
    response_model=SolicitudAceptada,
    status_code=202,
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaReasignarCuentas",
    dependencies=_ESCRITURA,
    openapi_extra={"x-roles": _ROLES},
)
def reasignar_cuentas(
    id_agencia: IdAgenciaPath,
    datos: ReasignacionCuentas,
    request: Request,
    usuario: UsuarioActual,
) -> SolicitudAceptada:
    """Pide mover cuentas y créditos a otra oficina; lo aprueba una segunda persona.

    Al aprobarse se contabiliza el traspaso de saldos entre las dos oficinas.
    """
    actor = aprobaciones.actual(usuario)
    solicitar = _solicitar_baja(
        request,
        usuario,
        id_agencia,
        cambios={
            "estado": "R",
            "idAgenciaDestino": datos.id_agencia_destino,
            "actor": actor.id_interno,
        },
    )
    return solicitar(datos.motivo)


@router.post(
    "/organizacion/agencias/{id_agencia}/cierre",
    response_model=SolicitudAceptada,
    status_code=202,
    tags=["organizacion"],
    operation_id="OrganizacionAgenciaSolicitarCierre",
    dependencies=_ESCRITURA,
    openapi_extra={"x-roles": _ROLES},
)
def solicitar_cierre(
    id_agencia: IdAgenciaPath,
    datos: CierreAgencia,
    request: Request,
    usuario: UsuarioActual,
) -> SolicitudAceptada:
    """El cierre lo aprueba una segunda persona; exige resolución y aviso previo."""
    try:
        cierre = PropuestaCierreAgencia.model_validate(
            {**datos.model_dump(by_alias=True), "estado": "C"}
        )
    except ValidationError:
        raise problema(
            422,
            "AVISO_CIERRE_REQUERIDO",
            "El aviso a la Superintendencia y al público exige 5 días de anticipación.",
        ) from None
    solicitar = _solicitar_baja(request, usuario, id_agencia, cierre=cierre)
    return solicitar(datos.motivo)


@router.get(
    "/organizacion/actividades-oficina",
    response_model=list[ActividadConfigurada],
    tags=["organizacion"],
    operation_id="OrganizacionActividadOficinaListar",
    dependencies=[
        Depends(require_roles(*_CONSULTA)),
        Depends(solo_parametros("tipoAgencia")),
        Depends(_sin_cache),
    ],
    openapi_extra={"x-roles": _CONSULTA},
)
def listar_actividades(
    conn: Db,
    tipo_agencia: Annotated[TipoAgencia | None, Query(alias="tipoAgencia")] = None,
) -> list[ActividadConfigurada]:
    """Un tipo de oficina que no figura no está configurado y admite todo."""
    return [
        ActividadConfigurada(**fila) for fila in actividades.listar(conn, tipo_agencia)
    ]


@router.get(
    "/organizacion/actividades-oficina/transacciones-interbancarias",
    response_model=list[str],
    tags=["organizacion"],
    operation_id="OrganizacionActividadOficinaInterbancarias",
    dependencies=[
        Depends(require_roles(*_CONSULTA)),
        Depends(solo_parametros()),
        Depends(_sin_cache),
    ],
    openapi_extra={"x-roles": _CONSULTA},
)
def transacciones_interbancarias(conn: Db, usuario: UsuarioActual) -> list[str]:
    """Códigos con los que la institución envía transferencias; vacío si no hay."""
    return actividades.transferencias_interbancarias(
        conn, usuario.id_organizacion or "", hoy()
    )


@router.get(
    "/organizacion/autorizaciones-operacion",
    response_model=list[AutorizacionRegistrada],
    tags=["organizacion"],
    operation_id="OrganizacionAutorizacionOperacionListar",
    dependencies=[
        Depends(require_roles(*_CONSULTA)),
        Depends(solo_parametros()),
        Depends(_sin_cache),
    ],
    openapi_extra={"x-roles": _CONSULTA},
)
def listar_autorizaciones(conn: Db) -> list[AutorizacionRegistrada]:
    """Operaciones autorizadas o suspendidas por segmento. Sin filas no se restringe."""
    return [AutorizacionRegistrada(**f) for f in autorizaciones.listar(conn)]


@router.post(
    "/organizacion/autorizaciones-operacion",
    response_model=SolicitudAceptada,
    status_code=202,
    tags=["organizacion"],
    operation_id="OrganizacionAutorizacionOperacionRegistrar",
    dependencies=_ESCRITURA,
    openapi_extra={"x-roles": _ROLES},
)
def registrar_autorizacion(
    datos: AutorizacionOperacion, request: Request, usuario: UsuarioActual
) -> SolicitudAceptada:
    """Autoriza o suspende una operación; rige cuando la aprueba otra persona."""
    actor = aprobaciones.actual(usuario)
    id_solicitud = aprobaciones.servicio().solicitar(
        actor,
        CODIGO_BAJA,
        Objetivo(
            TIPO_AUTORIZACION, f"{datos.segmento}-{datos.codigo_transaccion}", None
        ),
        {**datos.model_dump(mode="json", by_alias=True), "actor": actor.id_interno},
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)


@router.post(
    "/organizacion/entidad/operacion-terceros",
    response_model=SolicitudAceptada,
    status_code=202,
    tags=["organizacion"],
    operation_id="OrganizacionEntidadOperacionTercerosSolicitar",
    dependencies=_ESCRITURA,
    openapi_extra={"x-roles": _ROLES},
)
def solicitar_operacion_terceros(
    datos: TercerosSolicitud, request: Request, usuario: UsuarioActual, conn: Db
) -> SolicitudAceptada:
    """Pide cambiar el tipo de cooperativa o la autorización de terceros."""
    actor = aprobaciones.actual(usuario)
    entidad = str(service.obtener_entidad(conn).id_entidad)
    conn.rollback()
    id_solicitud = aprobaciones.servicio().solicitar(
        actor,
        CODIGO_BAJA,
        Objetivo(TIPO_TERCEROS, entidad, None),
        {**datos.model_dump(mode="json", by_alias=True), "actor": actor.id_interno},
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)


@router.put(
    "/organizacion/actividades-oficina/{tipoAgencia}",
    response_model=SolicitudAceptada,
    status_code=202,
    tags=["organizacion"],
    operation_id="OrganizacionActividadOficinaGuardar",
    dependencies=_ESCRITURA,
    openapi_extra={"x-roles": _ROLES},
)
def guardar_actividades(
    tipo_agencia: Annotated[TipoAgencia, Path(alias="tipoAgencia")],
    datos: MatrizOficina,
    request: Request,
    usuario: UsuarioActual,
) -> SolicitudAceptada:
    """La matriz rige cuando la aprueba una segunda persona."""
    actor = aprobaciones.actual(usuario)
    id_solicitud = aprobaciones.servicio().solicitar(
        actor,
        CODIGO_BAJA,
        Objetivo(TIPO_MATRIZ, tipo_agencia, None),
        {**datos.model_dump(mode="json", by_alias=True), "actor": actor.id_interno},
        datetime.now(ZoneInfo("America/Guayaquil")).date(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)


@router.get(
    "/organizacion/entidad/segmentos",
    response_model=list[SegmentoVigencia],
    tags=["Organización"],
    operation_id="EntidadSegmentoListar",
    dependencies=[
        Depends(require_roles("ASESOR", "ADMIN")),
        Depends(solo_parametros()),
        Depends(_sin_cache),
    ],
    openapi_extra={"x-roles": ["ASESOR", "ADMIN"]},
)
def listar_segmentos(conn: Db) -> list[SegmentoVigencia]:
    return [SegmentoVigencia(**fila) for fila in segmento.historial(conn)]


@router.post(
    "/organizacion/entidad/segmentos",
    response_model=SegmentoVigencia,
    status_code=201,
    tags=["Organización"],
    operation_id="EntidadSegmentoRegistrar",
    dependencies=_ESCRITURA,
    openapi_extra={"x-roles": _ROLES},
)
def registrar_segmento(
    datos: SegmentoRegistro,
    request: Request,
    usuario: UsuarioActual,
    modificado_por: UsuarioAuditoria,
    conn: Db,
) -> SegmentoVigencia:
    resultado = service.registrar_segmento(conn, datos, modificado_por)
    with auditar(
        "EDITAR_ENTIDAD",
        "Organizacion.SegmentoEntidad",
        usuario,
        ip_cliente(request.scope),
        f"segmento anio={resultado.anio} segmento={resultado.segmento}",
        str(resultado.anio),
    ):
        pass
    return resultado
