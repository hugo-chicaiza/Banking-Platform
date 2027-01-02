import logging
from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import Connection

from app.core import csv as csv_tool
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
from app.core.security.operador import auditar
from app.core.trazabilidad import log_evento
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.clientes import (
    adjuntos_alta,
    archivos,
    campos_cliente,
    consultas_externas,
    correos,
    documentos_identidad,
    excepcion_requisito,
    ficha_unica,
    firmantes,
    fusion,
    gestion_documentos,
    revelacion,
    service,
    tutores,
    vinculos_personales,
)
from app.modules.clientes.aprobacion import CODIGO_EDICION, objetivo
from app.modules.clientes.aprobacion_documentos import CLI as CODIGO_DOCUMENTOS
from app.modules.clientes.aprobacion_estado import (
    CODIGO_ESTADO,
)
from app.modules.clientes.aprobacion_estado import (
    objetivo as objetivo_estado,
)
from app.modules.clientes.aprobacion_fusion import CODIGO_FUSION
from app.modules.clientes.aprobacion_fusion import objetivo as objetivo_fusion
from app.modules.clientes.aprobacion_reevaluacion_riesgo import (
    CODIGO_REEVALUACION,
)
from app.modules.clientes.aprobacion_reevaluacion_riesgo import (
    objetivo as objetivo_reevaluacion,
)
from app.modules.clientes.aprobacion_reincorporacion import (
    CODIGO_REINCORPORACION,
)
from app.modules.clientes.aprobacion_reincorporacion import (
    objetivo as objetivo_reincorporacion,
)
from app.modules.clientes.aprobacion_riesgo import (
    CODIGO_RIESGO,
)
from app.modules.clientes.aprobacion_riesgo import (
    objetivo as objetivo_riesgo,
)
from app.modules.clientes.habilitacion import HabilitacionCliente, cliente_habilitado
from app.modules.clientes.schemas import (
    Cliente,
    ClienteBusqueda,
    ClienteDetalle,
    ClienteEstadoUpdate,
    ClientePerfil,
    ClienteRegistrado,
    ClienteReincorporacion,
    ClienteUpdate,
    ComparacionFichas,
    ConsultaDocumentoBody,
    DesafioRevelacion,
    Direccion,
    DireccionNueva,
    DireccionUpdate,
    DocumentoCambio,
    DocumentoNuevo,
    DocumentoPrincipal,
    EstadoEvaluacionRiesgo,
    EvaluacionAlta,
    FusionBody,
    PageCliente,
    PageClienteHistorial,
    Parecidos,
    ParecidosBody,
    Revelacion,
    Riesgo,
    RiesgoCreate,
    RiesgoRegistrado,
    SolicitudDesafio,
    SolicitudReevaluacionRiesgo,
    SolicitudRevelacion,
    ValidacionDocumentoBody,
    ValidacionIdentificacion,
)
from app.modules.clientes.visibilidad import (
    aplicar_visibilidad,
    enmascarar_direccion,
    enmascarar_pagina_historial,
    puede_ver_direcciones,
)
from app.modules.parametros.service import hoy


def _sin_cache(response: Response) -> None:
    """Datos personales: ningún intermediario ni navegador los guarda (ASVS 14.3.2)."""
    response.headers["Cache-Control"] = "no-store"


logger = logging.getLogger(__name__)
_PARECIDOS = "/clientes/validaciones/parecidos"

router = APIRouter(
    tags=["clientes"],
    dependencies=[
        Depends(require_auth),
        Depends(_sin_cache),
        # Los archivos y la revelación de datos registran su propio evento.
        trazar(
            "CLI",
            "Clientes.Cliente",
            auditar=frozenset(
                {
                    "/clientes/busqueda",
                    _PARECIDOS,
                    "/clientes/{idCliente}",
                    "/clientes/{idCliente}/documentos",
                    "/clientes/{idCliente}/direcciones",
                    "/clientes/{idCliente}/emails",
                }
            ),
            consultas=frozenset({"/clientes/busqueda", _PARECIDOS}),
            referenciar_fallos=False,
        ),
    ],
)
_ROLES_EXPORTACION = ["SUPERVISOR", "ADMIN"]
_gestion_router = APIRouter(route_class=ProblemDetailsRoute, responses=RESPUESTAS_ERROR)

Db = Annotated[Connection, Depends(cooperativa)]

# Roles de cada tarea (GitHubProject_Files): 403 SIN_PERMISO si no tiene ninguno
_ASESOR_ADMIN = [Depends(require_roles("ASESOR", "ADMIN"))]
_EDITAR_CLIENTE = [Depends(require_roles("ASESOR", "ADMIN"))]

_consultas_router = APIRouter(route_class=ProblemDetailsRoute)
_ROLES_CONSULTA = ["ASESOR", "CAJERO", "SUPERVISOR", "ADMIN"]


@_consultas_router.post(
    "/busqueda",
    operation_id="CLI03",
    response_model=PageCliente,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*_ROLES_CONSULTA))],
    openapi_extra={"x-roles": _ROLES_CONSULTA},
)
def buscar_clientes(
    filtros: ClienteBusqueda,
    conn: Db,
    usuario: Annotated[Usuario, Depends(require_auth)],
) -> PageCliente:
    """E5-05 · filtros en el cuerpo (no en la URL); siempre con filtro y paginada."""
    return aplicar_visibilidad(service.listar_clientes(conn, filtros), usuario)


_COLUMNAS_EXPORTACION = (
    "idCliente",
    "identificacion",
    "tipoCliente",
    "nombres",
    "apellidos",
    "razonSocial",
    "estado",
    "idAgenciaRegistro",
    "email",
    "telefonoCelular",
)
MAX_FILAS_EXPORTACION = 5000


@_consultas_router.post(
    "/busqueda/exportacion",
    operation_id="CLIExportar",
    responses={**RESPUESTAS_ERROR, **csv_tool.RESPUESTA_CSV},
    response_class=Response,
    dependencies=[Depends(require_roles(*_ROLES_EXPORTACION))],
    openapi_extra={"x-roles": _ROLES_EXPORTACION, "x-permissions": ["org-exportar"]},
)
def exportar_clientes(
    filtros: ClienteBusqueda,
    request: Request,
    conn: Db,
    usuario: Annotated[Usuario, Depends(require_auth)],
) -> Response:
    """CSV del resultado de la búsqueda, enmascarado y auditado (CLI_EXPORTACION)."""
    csv_tool.autorizar(usuario)
    filas: list[list[Any]] = []
    pagina = filtros.model_copy(update={"page_size": 100})
    for numero in range(1, MAX_FILAS_EXPORTACION // 100 + 1):
        resultado = aplicar_visibilidad(
            service.listar_clientes(conn, pagina.model_copy(update={"page": numero})),
            usuario,
            permitido=False,
        )
        filas.extend(
            [
                c.id_cliente,
                c.identificacion,
                c.tipo_cliente,
                c.nombres,
                c.apellidos,
                c.razon_social,
                c.estado,
                c.id_agencia_registro,
                c.email,
                c.telefono_celular,
            ]
            for c in resultado.items
        )
        if numero * 100 >= resultado.total:
            break
    return csv_tool.responder_csv(
        usuario,
        ip_cliente(request.scope),
        "clientes",
        "Clientes.Cliente",
        _COLUMNAS_EXPORTACION,
        filas[:MAX_FILAS_EXPORTACION],
        evento="CLI_EXPORTACION",
    )


@_consultas_router.get(
    "/{idCliente}",
    operation_id="CLI04",
    response_model=ClienteDetalle,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*_ROLES_CONSULTA))],
    openapi_extra={"x-roles": _ROLES_CONSULTA},
)
def obtener_cliente(
    idCliente: int, conn: Db, usuario: Annotated[Usuario, Depends(require_auth)]
) -> ClienteDetalle:
    """Detalle del cliente con sus direcciones activas (CLI-04 / C-03)."""
    return aplicar_visibilidad(
        service.obtener_detalle_cliente(conn, idCliente), usuario
    )


@_consultas_router.get(
    "/{idCliente}/perfil",
    operation_id="CLI08",
    response_model=ClientePerfil,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles("ASESOR", "SUPERVISOR", "ADMIN"))],
    openapi_extra={"x-roles": ["ASESOR", "SUPERVISOR", "ADMIN"]},
)
def obtener_perfil_cliente(
    idCliente: int, conn: Db, usuario: Annotated[Usuario, Depends(require_auth)]
) -> ClientePerfil:
    """Datos generales, riesgo vigente y productos financieros (CLI-08 / C-06)."""
    return aplicar_visibilidad(service.obtener_perfil_cliente(conn, idCliente), usuario)


# ---------------------------------------------------------------------------
# POST /api/v1/clientes/validaciones/documento
# ---------------------------------------------------------------------------
# Roles: ASESOR, ADMIN


@_gestion_router.get("/registro/requisitos", dependencies=_EDITAR_CLIENTE)
def requisitos_registro(conn: Db) -> tutores.RequisitosAlta:
    fecha = hoy()
    return tutores.RequisitosAlta(
        edad_mayoria=tutores.edad_mayoria(conn, fecha), fecha_actual=fecha
    )


@_gestion_router.post(
    "/validaciones/documento",
    operation_id="CLI01",
    response_model=ValidacionIdentificacion,
    dependencies=_ASESOR_ADMIN,
)
def validar_identificacion(
    payload: ConsultaDocumentoBody | ValidacionDocumentoBody,
    conn: Db,
) -> Any:
    """Valida formato del documento (Módulo 10 para Cédula/RUC) y si ya existe (CLI-01 / C-02)."""
    if isinstance(payload, ConsultaDocumentoBody):
        return documentos_identidad.consultar(conn, payload, hoy())
    return service.validar_identificacion(
        conn, payload.tipo_documento, payload.identificacion
    )


@_gestion_router.post(
    "/validaciones/parecidos", operation_id="CLIParecidos", dependencies=_ASESOR_ADMIN
)
def buscar_parecidos(payload: ParecidosBody, conn: Db) -> Parecidos:
    """Fichas que podrían ser la misma persona. Avisa y deja seguir (CLI-I02.2)."""
    return ficha_unica.buscar_parecidos(conn, payload)


# ---------------------------------------------------------------------------
# POST /api/v1/clientes/reincorporaciones
# ---------------------------------------------------------------------------
# Roles: ASESOR, SUPERVISOR, ADMIN

_ROLES_REINCORPORACION = [Depends(require_roles("ASESOR", "ADMIN"))]

SolicitarReincorporacion = Annotated[
    Usuario, Depends(require_roles("ASESOR", "SUPERVISOR", "ADMIN"))
]


def _solicitar_reincorporacion(
    request: Request, usuario: Usuario
) -> service.SolicitarReincorporacion:
    def solicitar(id_cliente: int, contenido: dict[str, Any]) -> SolicitudAceptada:
        actor = aprobaciones.actual(usuario)
        try:
            id_solicitud = aprobaciones.servicio().solicitar(
                actor,
                CODIGO_REINCORPORACION,
                objetivo_reincorporacion(id_cliente),
                contenido,
                hoy(),
                aprobaciones.contexto(request, usuario),
            )
        except HTTPException as error:
            detalle: Any = error.detail
            if (
                isinstance(detalle, dict)
                and detalle.get("code") == "SOLICITUD_YA_PENDIENTE"
            ):
                raise problema(
                    409,
                    "REINCORPORACION_PENDIENTE",
                    "El cliente ya tiene una reincorporación pendiente de aprobación.",
                ) from None
            raise
        return SolicitudAceptada(id_solicitud=id_solicitud)

    return solicitar


@_gestion_router.post(
    "/reincorporaciones",
    operation_id="CLIReincorporar",
    responses={
        **RESPUESTAS_ERROR,
        202: {
            "model": SolicitudAceptada,
            "description": "Reincorporación enviada a aprobación de otra persona.",
        },
        404: {**RESPUESTAS_ERROR[500], "description": "Cliente no encontrado"},
        409: {
            **RESPUESTAS_ERROR[500],
            "description": "Cliente no eliminado o reincorporación pendiente",
        },
        422: {
            **RESPUESTAS_ERROR[500],
            "description": "Datos inválidos o tipos no coinciden",
        },
    },
    dependencies=_ROLES_REINCORPORACION,
    openapi_extra={"x-roles": ["ASESOR", "ADMIN"]},
)
def solicitar_reincorporacion(
    payload: ClienteReincorporacion,
    request: Request,
    response: Response,
    usuario: SolicitarReincorporacion,
    modificado_por: UsuarioAuditoria,
    conn: Db,
) -> Response:
    """Reincorpora un cliente eliminado: valida los datos y su verificación de
    antecedentes y los envía juntos a la cola de aprobación (202)."""
    resultado = service.solicitar_reincorporacion(
        conn,
        payload,
        modificado_por,
        _ip_cliente(request),
        usuario.agencia(),
        solicitar=_solicitar_reincorporacion(request, usuario),
    )
    return JSONResponse(
        resultado.model_dump(mode="json", by_alias=True),
        status_code=202,
        headers=dict(response.headers),
    )


# ---------------------------------------------------------------------------
# /api/v1/clientes/{idCliente}/fusion
# ---------------------------------------------------------------------------
# Roles: ASESOR, SUPERVISOR, ADMIN

_ROLES_FUSION = ["ASESOR", "SUPERVISOR", "ADMIN"]


@_gestion_router.get(
    "/{idCliente}/fusion/{idPrincipal}",
    operation_id="CLICompararFichas",
    dependencies=[Depends(require_roles(*_ROLES_FUSION))],
    openapi_extra={"x-roles": _ROLES_FUSION},
)
def comparar_fichas(idCliente: int, idPrincipal: int, conn: Db) -> ComparacionFichas:
    """Las dos fichas y lo que impide unirlas, antes de pedir la unión (CLI-I02.3)."""
    return fusion.comparar(conn, idCliente, idPrincipal, hoy())


@_gestion_router.post(
    "/{idCliente}/fusion",
    operation_id="CLIUnirFichas",
    responses={
        **RESPUESTAS_ERROR,
        202: {
            "model": SolicitudAceptada,
            "description": "Unión enviada a aprobación de otra persona.",
        },
        404: {**RESPUESTAS_ERROR[500], "description": "Cliente no encontrado"},
        409: {
            **RESPUESTAS_ERROR[500],
            "description": "Las fichas no se pueden unir o ya hay una solicitud pendiente",
        },
    },
    openapi_extra={"x-roles": _ROLES_FUSION},
)
def solicitar_fusion(
    idCliente: int,
    payload: FusionBody,
    request: Request,
    response: Response,
    usuario: Annotated[Usuario, Depends(require_roles(*_ROLES_FUSION))],
    modificado_por: UsuarioAuditoria,
) -> Response:
    """Pide unir esta ficha a la principal. Otra persona lo aprueba (202)."""
    id_solicitud = aprobaciones.servicio().solicitar(
        aprobaciones.actual(usuario),
        CODIGO_FUSION,
        objetivo_fusion(idCliente),
        {
            **payload.model_dump(mode="json", by_alias=True),
            "modificadoPor": modificado_por,
            "direccionIp": _ip_cliente(request),
        },
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return JSONResponse(
        SolicitudAceptada(id_solicitud=id_solicitud).model_dump(
            mode="json", by_alias=True
        ),
        status_code=202,
        headers=dict(response.headers),
    )


# ---------------------------------------------------------------------------
# POST /api/v1/clientes
# ---------------------------------------------------------------------------
# Roles: ASESOR, ADMIN


@_gestion_router.post(
    "",
    operation_id="CLI02",
    response_model=ClienteRegistrado,
    status_code=201,
    dependencies=_EDITAR_CLIENTE,
)
def registrar_cliente(
    payload: tutores.ClienteAlta | tutores.ClienteAltaEmpresarial,
    request: Request,
    creado_por: UsuarioAuditoria,
    conn: Db,
    usuario: Annotated[Usuario, Depends(require_auth)],
) -> Any:
    """Registra un cliente (Natural o Jurídico) con su dirección principal (CLI-02 / C-01)
    y evalúa en el mismo paso los antecedentes declarados (E5-06): con eso queda activo,
    en revisión del supervisor (PEP o delito Alto) o rechazado (delito Crítico).

    `creado_por` es el usuario de la sesión, vinculado por Organizacion.Usuarios.KeyUsuario.
    """
    # Obtener IP del cliente para auditoría en ClientesHis
    direccion_ip = _ip_cliente(request)
    visibles = puede_ver_direcciones(usuario)

    # Sin datos personales: tipo de persona y el id creado; la correlación es el traceId
    with auditar(
        "CLI_REGISTRADO",
        "Clientes.Cliente",
        usuario,
        direccion_ip,
        f"tipoCliente={payload.tipo_cliente}",
    ) as registro:
        agencia = usuario.agencia()
        if isinstance(payload, tutores.ClienteAltaEmpresarial):
            cliente = service.registrar_cliente(
                conn, payload, creado_por, direccion_ip, agencia, registro=registro
            )
        else:
            cliente = service.registrar_cliente(
                conn, payload, creado_por, direccion_ip, agencia
            )
        registro.id_registro = str(cliente.id_cliente)
    log_evento(
        logger,
        "CLI_REGISTRADO",
        usuario=usuario.id_usuario,
        cliente=cliente.id_cliente,
        tipoCliente=payload.tipo_cliente,
    )
    evaluacion = (
        EvaluacionAlta(estado="NO_REGISTRADA", codigo="EVALUAR_DESDE_FICHA")
        if isinstance(payload, tutores.ClienteAltaEmpresarial)
        else _evaluar_en_alta(
            conn, cliente.id_cliente, payload, creado_por, request, usuario
        )
    )
    registrado = ClienteRegistrado(
        **service.obtener_cliente(conn, cliente.id_cliente).model_dump(),
        evaluacion_riesgo=evaluacion,
    )
    return aplicar_visibilidad(registrado, usuario, permitido=visibles)


class ConfirmacionAltaTemporal(BaseModel):
    cliente: tutores.ClienteAlta | tutores.ClienteAltaEmpresarial
    adjuntos: list[UUID] = Field(min_length=1, max_length=32)
    respaldo_tutor: UUID | None = Field(default=None, alias="respaldoTutor")
    respaldos_representantes: dict[int, UUID] = Field(
        default_factory=dict, alias="respaldosRepresentantes", max_length=32
    )


@_gestion_router.post(
    "/alta-temporal/{tramite}/confirmacion",
    response_model=ClienteRegistrado,
    status_code=201,
    dependencies=_EDITAR_CLIENTE,
)
def confirmar_alta_temporal(
    tramite: UUID,
    datos: ConfirmacionAltaTemporal,
    request: Request,
    creado_por: UsuarioAuditoria,
    conn: Db,
    usuario: archivos.GestionarArchivos,
) -> Any:
    agencia = usuario.agencia()
    if agencia is None:
        raise problema(403, "AGENCIA_REQUERIDA", "Selecciona una agencia operativa.")
    ip = _ip_cliente(request)
    payload = datos.cliente
    if (
        isinstance(payload, tutores.ClienteAlta)
        and payload.tutor is not None
        and payload.tutor.id_archivo_soporte_alta is not None
    ) or (
        isinstance(payload, tutores.ClienteAltaEmpresarial)
        and payload.representacion is not None
        and payload.representacion.adjuntos()
    ):
        raise problema(422, "ADJUNTO_INVALIDO", "Vincula solo archivos del trámite.")
    adjuntos = sorted(set(datos.adjuntos))
    if len(adjuntos) != len(datos.adjuntos):
        raise problema(422, "ADJUNTO_INVALIDO", "Un adjunto aparece más de una vez.")
    clases: dict[UUID, str | None] = dict.fromkeys(adjuntos)
    vinculos = list(datos.respaldos_representantes.values())
    if datos.respaldo_tutor is not None:
        vinculos.append(datos.respaldo_tutor)
    if len(set(vinculos)) != len(vinculos) or not set(vinculos) <= clases.keys():
        raise problema(422, "ADJUNTO_INVALIDO", "Revisa los respaldos vinculados.")
    if datos.respaldo_tutor is not None:
        clases[datos.respaldo_tutor] = "RESPALDO_TUTOR"
    for adjunto in datos.respaldos_representantes.values():
        clases[adjunto] = "NOMBRAMIENTO"
    solicitud = datos.model_copy(
        update={
            "adjuntos": adjuntos,
            "respaldos_representantes": dict(
                sorted(datos.respaldos_representantes.items())
            ),
        }
    ).model_dump_json()
    relacion_tutor: int | None = None
    promovidos: dict[UUID, int] = {}

    def capturar_relacion_tutor(relacion: int) -> None:
        nonlocal relacion_tutor
        relacion_tutor = relacion

    with auditar(
        "CLI_REGISTRADO",
        "Clientes.Cliente",
        usuario,
        ip,
        "Alta con adjuntos",
        solo_fallos=True,
    ) as registro:

        def crear(asociar: Callable[[int], dict[UUID, int]]) -> int:
            def promover(id_cliente: int) -> dict[UUID, int]:
                promovidos.update(asociar(id_cliente))
                return promovidos

            cliente = service.registrar_cliente(
                conn,
                payload,
                creado_por,
                ip,
                agencia,
                registro=registro,
                asociar_adjuntos=promover,
                respaldo_tutor=datos.respaldo_tutor,
                respaldos_representantes=datos.respaldos_representantes,
                confirmar_transaccion=False,
                capturar_relacion_tutor=capturar_relacion_tutor,
            )
            if isinstance(payload, tutores.ClienteAlta):
                registro.id_registro = str(cliente.id_cliente)
                registro.confirmar(conn)
            return cliente.id_cliente

        try:
            cliente, repeticion = adjuntos_alta.confirmar(
                conn,
                tramite,
                creado_por,
                agencia,
                solicitud.encode(),
                clases,
                crear,
            )
            if repeticion:
                archivos._cliente(conn, cliente, usuario)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        registro.id_registro = str(cliente)
    for id_archivo in promovidos.values():
        archivos.auditar_subida(cliente, id_archivo, usuario, request)
    if relacion_tutor is not None:
        tutores.auditar_tutor("CLI_RELACION_INICIADA", relacion_tutor, creado_por, ip)
    evaluacion = EvaluacionAlta(estado="NO_REGISTRADA", codigo="EVALUAR_DESDE_FICHA")
    if isinstance(payload, tutores.ClienteAlta) and not repeticion:
        evaluacion = _evaluar_en_alta(
            conn, cliente, payload, creado_por, request, usuario
        )
    registrado = ClienteRegistrado(
        **service.obtener_cliente(conn, cliente).model_dump(),
        evaluacion_riesgo=evaluacion,
    )
    return aplicar_visibilidad(
        registrado, usuario, permitido=puede_ver_direcciones(usuario)
    )


def _evaluar_en_alta(
    conn: Connection,
    id_cliente: int,
    payload: tutores.ClienteAlta,
    evaluador: int,
    request: Request,
    usuario: Usuario,
) -> EvaluacionAlta:
    """La evaluación corre después del alta (necesita el cliente). Si falla, el cliente
    ya existe y queda Pendiente: el turno no se consumió y se evalúa desde la ficha."""
    try:
        resultado = service.registrar_evaluacion_riesgo(
            conn,
            id_cliente,
            payload.riesgo,
            evaluador,
            _ip_cliente(request),
            solicitar=_solicitar_riesgo(request, usuario, id_cliente),
        )
    except HTTPException as error:
        detalle: Any = error.detail
        codigo = detalle.get("code") if isinstance(detalle, dict) else None
        log_evento(
            logger,
            "CLI_RIESGO_ALTA_FALLIDA",
            nivel=logging.WARNING,
            cliente=id_cliente,
            codigo=codigo or error.status_code,
        )
        return EvaluacionAlta(
            estado="NO_REGISTRADA", codigo=str(codigo or error.status_code)
        )
    except Exception as error:  # noqa: BLE001 - el cliente ya quedó creado: no es un 500
        logger.error(
            "evento=CLI_RIESGO_ALTA_FALLIDA cliente=%s tipo=%s",
            id_cliente,
            type(error).__name__,
        )
        return EvaluacionAlta(estado="NO_REGISTRADA", codigo="ERROR_INTERNO")
    if isinstance(resultado, SolicitudAceptada):
        return EvaluacionAlta(estado="EN_REVISION", id_solicitud=resultado.id_solicitud)
    return EvaluacionAlta(
        estado="REGISTRADA", resultado=str(resultado.resultado_evaluacion)
    )


@_gestion_router.get(
    "/{idCliente}/documentos",
    dependencies=[Depends(require_roles(*_ROLES_CONSULTA))],
)
def listar_documentos(
    idCliente: int, conn: Db
) -> list[gestion_documentos.DocumentoFicha]:
    return gestion_documentos.listar(conn, idCliente, hoy())


@_gestion_router.post(
    "/{idCliente}/documentos", status_code=201, dependencies=_EDITAR_CLIENTE
)
def agregar_documento(
    idCliente: int,
    payload: DocumentoNuevo,
    conn: Db,
    request: Request,
    actor: UsuarioAuditoria,
) -> gestion_documentos.DocumentoFicha:
    resultado = gestion_documentos.agregar(
        conn, idCliente, payload, hoy(), actor, _ip_cliente(request)
    )
    conn.commit()
    return resultado


@_gestion_router.patch(
    "/{idCliente}/documentos/{idDocumento}", dependencies=_EDITAR_CLIENTE
)
def actualizar_documento(
    idCliente: int,
    idDocumento: int,
    payload: DocumentoCambio,
    conn: Db,
    request: Request,
    actor: UsuarioAuditoria,
) -> gestion_documentos.DocumentoFicha:
    resultado = gestion_documentos.actualizar(
        conn,
        idCliente,
        idDocumento,
        payload,
        hoy(),
        actor,
        _ip_cliente(request),
    )
    conn.commit()
    return resultado


@_gestion_router.put(
    "/{idCliente}/documentos/{idDocumento}/principal",
    status_code=202,
    dependencies=_EDITAR_CLIENTE,
)
def solicitar_documento_principal(
    idCliente: int,
    idDocumento: int,
    payload: DocumentoPrincipal,
    request: Request,
    actor: UsuarioAuditoria,
    usuario: Annotated[Usuario, Depends(require_auth)],
) -> SolicitudAceptada:
    solicitud = aprobaciones.servicio().solicitar(
        aprobaciones.actual(usuario),
        CODIGO_DOCUMENTOS,
        Objetivo("ClienteDocumento", str(idCliente), None),
        {
            "documento": idDocumento,
            "cambio": payload.model_dump(mode="json"),
            "actor": actor,
            "ip": _ip_cliente(request),
        },
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=solicitud)


# ---------------------------------------------------------------------------
# GET /api/v1/clientes/{idCliente}/direcciones
# ---------------------------------------------------------------------------
# Roles: ASESOR, ADMIN


@_gestion_router.get(
    "/{idCliente}/direcciones",
    operation_id="CLI09",
    response_model=list[Direccion],
    dependencies=_ASESOR_ADMIN,
)
def listar_direcciones(
    idCliente: int,
    conn: Db,
) -> Any:
    """Retorna las direcciones activas e inactivas del cliente (CLI-09 / C-07)."""
    return [
        enmascarar_direccion(d) for d in service.listar_direcciones(conn, idCliente)
    ]


# ---------------------------------------------------------------------------
# POST /api/v1/clientes/{idCliente}/direcciones
# ---------------------------------------------------------------------------
# Roles: ASESOR, ADMIN


@_gestion_router.post(
    "/{idCliente}/direcciones",
    operation_id="CLI10",
    response_model=Direccion,
    status_code=201,
    dependencies=_EDITAR_CLIENTE,
)
def agregar_direccion(
    idCliente: int,
    payload: DireccionNueva,
    request: Request,
    modificado_por: UsuarioAuditoria,
    conn: Db,
) -> Any:
    """Agrega una nueva dirección al cliente (CLI-10 / C-07)."""
    direccion_ip = _ip_cliente(request)
    return enmascarar_direccion(
        service.agregar_direccion(
            conn, idCliente, payload, modificado_por, direccion_ip
        )
    )


# ---------------------------------------------------------------------------
# PATCH /api/v1/clientes/{idCliente}/direcciones/{idDireccion}
# ---------------------------------------------------------------------------
# Roles: ASESOR, ADMIN


@_gestion_router.patch(
    "/{idCliente}/direcciones/{idDireccion}",
    operation_id="CLI11",
    response_model=Direccion,
    dependencies=_EDITAR_CLIENTE,
)
def editar_direccion(
    idCliente: int,
    idDireccion: int,
    payload: DireccionUpdate,
    request: Request,
    modificado_por: UsuarioAuditoria,
    conn: Db,
) -> Any:
    """Edita una dirección o la promueve a principal."""
    direccion_ip = _ip_cliente(request)
    return enmascarar_direccion(
        service.editar_direccion(
            conn, idCliente, idDireccion, payload, modificado_por, direccion_ip
        )
    )


# ---------------------------------------------------------------------------
# DELETE /api/v1/clientes/{idCliente}/direcciones/{idDireccion}
# ---------------------------------------------------------------------------
# Roles: ASESOR, ADMIN


@_gestion_router.delete(
    "/{idCliente}/direcciones/{idDireccion}",
    operation_id="CLI12",
    status_code=204,
    dependencies=_EDITAR_CLIENTE,
)
def eliminar_direccion(
    idCliente: int,
    idDireccion: int,
    request: Request,
    modificado_por: UsuarioAuditoria,
    conn: Db,
) -> Response:
    """Baja lógica de una dirección (CLI-12 / C-07)."""
    service.eliminar_direccion(
        conn, idCliente, idDireccion, modificado_por, _ip_cliente(request)
    )
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Helpers internos del router
# ---------------------------------------------------------------------------


def _ip_cliente(request: Request) -> str:
    """IP confiable del usuario: X-Forwarded-For no se lee porque el cliente puede
    falsificarlo (ASVS 4.1.3); ip_cliente solo acepta la que fija el Worker."""
    return ip_cliente(request.scope)


_riesgo_router = APIRouter(route_class=ProblemDetailsRoute)


def _solicitar_riesgo(
    request: Request, usuario: Usuario, id_cliente: int
) -> service.SolicitarRiesgo:
    def solicitar(contenido: dict[str, Any]) -> SolicitudAceptada:
        actor = aprobaciones.actual(usuario)
        try:
            id_solicitud = aprobaciones.servicio().solicitar(
                actor,
                CODIGO_RIESGO,
                objetivo_riesgo(id_cliente),
                contenido,
                hoy(),
                aprobaciones.contexto(request, usuario),
            )
        except HTTPException as error:
            detalle: Any = error.detail
            if (
                isinstance(detalle, dict)
                and detalle.get("code") == "SOLICITUD_YA_PENDIENTE"
            ):
                raise problema(
                    409,
                    "EVALUACION_PENDIENTE",
                    "El cliente ya tiene una evaluación de riesgo pendiente de aprobación.",
                ) from None
            raise
        return SolicitudAceptada(id_solicitud=id_solicitud)

    return solicitar


@_riesgo_router.post(
    "/{idCliente}/evaluaciones-riesgo",
    operation_id="CLI13",
    response_model=RiesgoRegistrado,
    status_code=201,
    responses={
        **RESPUESTAS_ERROR,
        202: {
            "model": SolicitudAceptada,
            "description": "Cliente PEP: la evaluación calculada espera la aprobación de otra persona.",
        },
        409: {
            **RESPUESTAS_ERROR[500],
            "description": "Evaluación pendiente de aprobación o reevaluación requerida",
        },
        422: {**RESPUESTAS_ERROR[500], "description": "Datos de evaluación inválidos"},
    },
    dependencies=[Depends(require_roles("ASESOR", "SUPERVISOR", "ADMIN"))],
    openapi_extra={"x-roles": ["ASESOR", "SUPERVISOR", "ADMIN"]},
)
def registrar_evaluacion_riesgo(
    idCliente: int,
    payload: RiesgoCreate,
    request: Request,
    response: Response,
    usuario: Annotated[Usuario, Depends(require_auth)],
    evaluador: UsuarioAuditoria,
    conn: Db,
) -> RiesgoRegistrado | Response:
    """E5-06 · El nivel LAFT y el resultado los calcula el backend con los
    antecedentes marcados; cada cliente tiene un solo turno de evaluación salvo
    reevaluación autorizada (CLI-13 / C-08)."""
    resultado = service.registrar_evaluacion_riesgo(
        conn,
        idCliente,
        payload,
        evaluador,
        _ip_cliente(request),
        solicitar=_solicitar_riesgo(request, usuario, idCliente),
    )
    if isinstance(resultado, SolicitudAceptada):
        return JSONResponse(
            resultado.model_dump(mode="json", by_alias=True),
            status_code=202,
            headers=dict(response.headers),
        )
    return resultado


@_riesgo_router.get(
    "/{idCliente}/evaluaciones-riesgo",
    operation_id="CLI14",
    response_model=list[Riesgo],
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles("ASESOR", "SUPERVISOR", "AUDITOR", "ADMIN"))],
    openapi_extra={"x-roles": ["ASESOR", "SUPERVISOR", "AUDITOR", "ADMIN"]},
)
def listar_evaluaciones_riesgo(idCliente: int, conn: Db) -> list[Riesgo]:
    """Historial de evaluaciones por fecha e identificador descendentes (CLI-14)."""
    return service.listar_evaluaciones_riesgo(conn, idCliente)


@_riesgo_router.get(
    "/{idCliente}/evaluaciones-riesgo/estado",
    operation_id="CLIRiesgoEstado",
    response_model=EstadoEvaluacionRiesgo,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles("ASESOR", "SUPERVISOR", "ADMIN"))],
    openapi_extra={"x-roles": ["ASESOR", "SUPERVISOR", "ADMIN"]},
)
def consultar_estado_evaluacion_riesgo(
    idCliente: int, conn: Db
) -> EstadoEvaluacionRiesgo:
    """E5-06 · Si se puede evaluar ahora (primera vez o reevaluación autorizada)."""
    return service.estado_evaluacion_riesgo(conn, idCliente)


def _solicitar_reevaluacion(
    request: Request, usuario: Usuario, id_cliente: int
) -> service.SolicitarReevaluacion:
    def solicitar(contenido: dict[str, Any]) -> SolicitudAceptada:
        id_solicitud = aprobaciones.servicio().solicitar(
            aprobaciones.actual(usuario),
            CODIGO_REEVALUACION,
            objetivo_reevaluacion(id_cliente),
            contenido,
            hoy(),
            aprobaciones.contexto(request, usuario),
        )
        return SolicitudAceptada(id_solicitud=id_solicitud)

    return solicitar


@_riesgo_router.post(
    "/{idCliente}/evaluaciones-riesgo/reevaluaciones",
    operation_id="CLIRiesgoReevaluacion",
    status_code=202,
    response_model=SolicitudAceptada,
    responses={
        **RESPUESTAS_ERROR,
        409: {
            **RESPUESTAS_ERROR[500],
            "description": "Sin evaluación previa, apertura sin usar o solicitud pendiente",
        },
        422: {**RESPUESTAS_ERROR[500], "description": "Motivo inválido"},
    },
    dependencies=[Depends(require_roles("ASESOR", "SUPERVISOR", "ADMIN"))],
    openapi_extra={"x-roles": ["ASESOR", "SUPERVISOR", "ADMIN"]},
)
def solicitar_reevaluacion_riesgo(
    idCliente: int,
    payload: SolicitudReevaluacionRiesgo,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_auth)],
    solicitante: UsuarioAuditoria,
    conn: Db,
) -> SolicitudAceptada:
    """E5-06 · Pide reabrir la evaluación con motivo; la autoriza un SUPERVISOR o
    ADMIN distinto de quien la pide (cola E0-08)."""
    return service.solicitar_reevaluacion_riesgo(
        conn,
        idCliente,
        payload.motivo,
        solicitante,
        _ip_cliente(request),
        _solicitar_reevaluacion(request, usuario, idCliente),
    )


@_riesgo_router.get(
    "/{idCliente}/habilitacion",
    operation_id="CLIHabilitacionProducto",
    response_model=HabilitacionCliente,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles("ASESOR", "SUPERVISOR", "AUDITOR", "ADMIN"))],
    openapi_extra={"x-roles": ["ASESOR", "SUPERVISOR", "AUDITOR", "ADMIN"]},
)
def consultar_habilitacion(idCliente: int, conn: Db) -> HabilitacionCliente:
    return cliente_habilitado(conn, idCliente, hoy())


_edicion_router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses={
        **RESPUESTAS_ERROR,
        503: {**RESPUESTAS_ERROR[500], "description": "Service Unavailable"},
    },
)
EditorCliente = Annotated[Usuario, Depends(require_roles("ASESOR", "ADMIN"))]
GestorEstado = Annotated[
    Usuario, Depends(require_roles("ASESOR", "SUPERVISOR", "ADMIN"))
]
LectorHistorial = Annotated[
    Usuario, Depends(require_roles("SUPERVISOR", "AUDITOR", "ADMIN"))
]


def _solicitar_cambio(
    request: Request, usuario: Usuario, id_cliente: int
) -> service.SolicitarCambio:
    def solicitar(contenido: dict[str, Any]) -> SolicitudAceptada:
        actor = aprobaciones.actual(usuario)
        try:
            id_solicitud = aprobaciones.servicio().solicitar(
                actor,
                CODIGO_EDICION,
                objetivo(id_cliente),
                contenido,
                hoy(),
                aprobaciones.contexto(request, usuario),
            )
        except HTTPException as error:
            detalle: Any = error.detail
            if (
                isinstance(detalle, dict)
                and detalle.get("code") == "SOLICITUD_YA_PENDIENTE"
            ):
                raise problema(
                    409,
                    "CAMBIO_PENDIENTE",
                    "El cliente ya tiene un cambio sensible pendiente de aprobación.",
                ) from None
            raise
        return SolicitudAceptada(id_solicitud=id_solicitud)

    return solicitar


@_edicion_router.patch(
    "/{idCliente}",
    operation_id="CLI05",
    response_model=Cliente,
    responses={
        202: {
            "model": SolicitudAceptada,
            "description": "Cambio sensible enviado a aprobación de otra persona.",
        },
        423: {**RESPUESTAS_ERROR[500], "description": "Cliente bloqueado"},
    },
    openapi_extra={"x-roles": ["ASESOR", "ADMIN"]},
)
def editar_cliente(
    idCliente: int,
    payload: ClienteUpdate,
    request: Request,
    response: Response,
    usuario: EditorCliente,
    modificado_por: UsuarioAuditoria,
    conn: Db,
) -> Cliente | Response:
    """Datos ordinarios al instante (200); nombres, documento, fecha de nacimiento y
    correo principal quedan pendientes de la aprobación de otra persona (202)."""
    visibles = puede_ver_direcciones(usuario)
    resultado = service.editar_cliente(
        conn,
        idCliente,
        payload,
        modificado_por,
        ip_cliente(request.scope),
        _solicitar_cambio(request, usuario, idCliente),
    )
    if isinstance(resultado, SolicitudAceptada):
        return JSONResponse(
            resultado.model_dump(mode="json", by_alias=True),
            status_code=202,
            headers=dict(response.headers),
        )
    return aplicar_visibilidad(resultado, usuario, permitido=visibles)


def _solicitar_estado(
    request: Request, usuario: Usuario, id_cliente: int
) -> service.SolicitarEstado:
    def solicitar(contenido: dict[str, Any]) -> SolicitudAceptada:
        actor = aprobaciones.actual(usuario)
        try:
            id_solicitud = aprobaciones.servicio().solicitar(
                actor,
                CODIGO_ESTADO,
                objetivo_estado(id_cliente),
                contenido,
                hoy(),
                aprobaciones.contexto(request, usuario),
            )
        except HTTPException as error:
            detalle: Any = error.detail
            if (
                isinstance(detalle, dict)
                and detalle.get("code") == "SOLICITUD_YA_PENDIENTE"
            ):
                raise problema(
                    409,
                    "CAMBIO_ESTADO_PENDIENTE",
                    "El cliente ya tiene un cambio de estado pendiente de aprobación.",
                ) from None
            raise
        return SolicitudAceptada(id_solicitud=id_solicitud)

    return solicitar


@_edicion_router.patch(
    "/{idCliente}/estado",
    operation_id="CLI06",
    response_model=Cliente,
    responses={
        **RESPUESTAS_ERROR,
        202: {
            "model": SolicitudAceptada,
            "description": "Cambio de estado enviado a aprobación de otra persona.",
        },
        409: {
            **RESPUESTAS_ERROR[500],
            "description": "Cambio de estado pendiente o conflicto de transición",
        },
        422: {
            **RESPUESTAS_ERROR[500],
            "description": "Datos de cambio de estado inválidos",
        },
    },
    openapi_extra={"x-roles": ["ASESOR", "SUPERVISOR", "ADMIN"]},
)
def cambiar_estado_cliente(
    idCliente: int,
    payload: ClienteEstadoUpdate,
    request: Request,
    response: Response,
    usuario: GestorEstado,
    modificado_por: UsuarioAuditoria,
    conn: Db,
) -> Cliente | Response:
    """Transición explícita, con comprobación de productos para la baja."""
    from app.modules.seguridad import funciones

    autorizacion = (
        {"funcion_autorizada": True}
        if funciones.autorizar_operacion(request, usuario)
        else {}
    )
    visibles = puede_ver_direcciones(usuario)
    resultado = service.cambiar_estado_cliente(
        conn,
        idCliente,
        payload,
        modificado_por,
        ip_cliente(request.scope),
        usuario.roles,
        solicitar=_solicitar_estado(request, usuario, idCliente),
        **autorizacion,
    )
    if isinstance(resultado, SolicitudAceptada):
        return JSONResponse(
            resultado.model_dump(mode="json", by_alias=True),
            status_code=202,
            headers=dict(response.headers),
        )
    return aplicar_visibilidad(resultado, usuario, permitido=visibles)


@_edicion_router.get(
    "/{idCliente}/historial",
    operation_id="CLI07",
    response_model=PageClienteHistorial,
    openapi_extra={"x-roles": ["SUPERVISOR", "AUDITOR", "ADMIN"]},
)
def listar_historial_cliente(
    idCliente: int,
    usuario: LectorHistorial,
    conn: Db,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    sort: str | None = None,
) -> PageClienteHistorial:
    """Historial inmutable; exige una sesión válida de WorkOS y el rol indicado."""
    return enmascarar_pagina_historial(
        service.listar_historial_cliente(
            conn, idCliente, page=page, page_size=page_size, sort=sort
        )
    )


_ROLES_REVELACION = ["ASESOR", "SUPERVISOR", "ADMIN"]
_revelacion_router = APIRouter(
    route_class=ProblemDetailsRoute, responses=RESPUESTAS_ERROR
)
Revelador = Annotated[Usuario, Depends(require_roles(*_ROLES_REVELACION))]


@_revelacion_router.post(
    "/{idCliente}/revelacion/desafio",
    operation_id="CLIRevelacionDesafio",
    response_model=DesafioRevelacion,
    openapi_extra={"x-roles": _ROLES_REVELACION},
)
def pedir_desafio(
    idCliente: int, solicitud: SolicitudDesafio, usuario: Revelador, conn: Db
) -> DesafioRevelacion:
    """Segundo factor para mostrar ESTOS campos de ESTE cliente (no sirve para otros)."""
    return revelacion.desafiar(conn, idCliente, usuario, solicitud.campos)


@_revelacion_router.post(
    "/{idCliente}/revelacion",
    operation_id="CLIRevelacion",
    response_model=Revelacion,
    openapi_extra={"x-roles": _ROLES_REVELACION},
)
def revelar_datos(
    idCliente: int,
    solicitud: SolicitudRevelacion,
    request: Request,
    usuario: Revelador,
    id_interno: UsuarioAuditoria,
    conn: Db,
) -> Revelacion:
    """Valor completo de los campos pedidos tras verificar el código; auditado."""
    return revelacion.revelar(
        conn, idCliente, solicitud, usuario, id_interno, ip_cliente(request.scope)
    )


router.include_router(_gestion_router, prefix="/clientes")
router.include_router(_edicion_router, prefix="/clientes")
router.include_router(_riesgo_router, prefix="/clientes")
router.include_router(_consultas_router, prefix="/clientes")
router.include_router(_revelacion_router, prefix="/clientes")
router.include_router(correos.router, prefix="/clientes")
router.include_router(consultas_externas.router, prefix="/clientes")
router.include_router(archivos.router, prefix="/clientes")
router.include_router(campos_cliente.router, prefix="/clientes")
router.include_router(excepcion_requisito.router, prefix="/clientes")
router.include_router(firmantes.router, prefix="/clientes")
router.include_router(tutores.router, prefix="/clientes")
router.include_router(vinculos_personales.router, prefix="/clientes")
