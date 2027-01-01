"""AUT-01..04 · Sesión con WorkOS AuthKit, patrón BFF.

1. El FE navega (no fetch) a GET /auth/login?return_to=/ruta.
2. El backend redirige al Hosted UI de AuthKit; el usuario inicia sesión allí.
3. AuthKit vuelve a GET /auth/callback; el backend crea la cookie de sesión y
   redirige al FE en return_to.
4. El FE llama a la API con la cookie (fetch con credentials) y usa GET /auth/me.
   Un 401 trae el motivo en `code`: NO_AUTENTICADO, SESION_EXPIRADA (8 h),
   SESION_INACTIVA (15 min sin uso) o SESION_REVOCADA (bloqueo, desactivación o
   cambio de rol).
5. Logout: POST /auth/logout y el FE navega a la logoutUrl que recibe.
6. Si la sesión dejó de servir sin pasar por el logout (401 o ingreso rechazado), el
   siguiente GET /auth/login cierra antes la sesión de AuthKit y vuelve a /login.

Un ingreso autenticado reemplaza la sesión anterior de la misma organización.

AUT-05..09 · Usuarios internos (router_usuarios, /usuarios): solo ADMIN.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
)
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import Connection

from app.core import csv as exportacion
from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    problema,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.api.trazas import trazar
from app.core.config.settings import get_settings
from app.core.database.db import cooperativa, seguridad
from app.core.security.auth import (
    COOKIE_CIERRE,
    COOKIE_SESION,
    Rol,
    Usuario,
    UsuarioActual,
    UsuarioAuditoria,
    borrar_cookie_cierre,
    borrar_cookie_sesion,
    codigo_agencia,
    guardar_cookie_cierre,
    guardar_cookie_sesion,
    motivo_rechazo,
    no_autenticado,
    normalizar_roles,
    require_auth,
    require_roles,
    sid_de_cookie,
    verificar_origen,
)
from app.core.security.operador import agencia_de_consulta, exigir_id_interno
from app.core.security.origen import resolver_origen_front
from app.core.tareas.ejecutor import Conteo
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.auth import agencias as multiagencia
from app.modules.auth import agencias_repository as agencias_repo
from app.modules.auth import atajos, control_personal, repository, service
from app.modules.auth.agencias_schemas import (
    AsignacionesEntrada,
    AsignacionesUsuario,
    CambioAgencia,
    ContextoAgencias,
    HistorialAgencias,
    SeleccionAgencia,
    TrasladoUsuario,
)
from app.modules.auth.atajos import AtajosInicio, AtajosInicioUpdate
from app.modules.auth.directorio import Movimiento
from app.modules.auth.excepcion_mfa import EstadoExcepcion, Excepcion
from app.modules.auth.excepcion_mfa import consultar as consultar_excepcion
from app.modules.auth.schemas import (
    BusquedaUsuarios,
    EstadoUsuario,
    LogoutResponse,
    PageUsuario,
    RolUpdate,
    SesionAdministrativa,
    UsuarioCreate,
    UsuarioDetalle,
    UsuarioSesion,
    UsuarioUpdate,
)

COOKIE_STATE = "__Host-oauth_state"
_DURACION_STATE = 10 * 60  # tiempo para completar el login en el Hosted UI
_MAX_USER_AGENT = 512
_MAX_PARAMETRO = 2048

CookieSesion = Annotated[str | None, Cookie(alias=COOKIE_SESION, max_length=8192)]
CookieCierre = Annotated[str | None, Cookie(alias=COOKIE_CIERRE, max_length=1024)]
ParametroCallback = Annotated[str | None, Query(max_length=_MAX_PARAMETRO)]


def _sin_cache(response: Response) -> None:
    """Datos de sesión no deben quedar en caché de navegadores ni proxies."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"


# Sin require_auth a nivel de router: login y callback son públicos. Las demás
# rutas validan la sesión con UsuarioActual o leen la cookie directamente.
router = APIRouter(
    prefix="/auth",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    tags=["auth"],
    dependencies=[Depends(_sin_cache)],
)


def _ip(request: Request) -> str | None:
    # La IP confiable la resuelve ip_cliente (solo del Worker con el secreto)
    return ip_cliente(request.scope)


def _user_agent(request: Request) -> str | None:
    agente = request.headers.get("user-agent")
    return agente[:_MAX_USER_AGENT] if agente else None


def _redireccion(url: str) -> RedirectResponse:
    respuesta = RedirectResponse(url, status_code=302)
    _sin_cache(respuesta)
    return respuesta


# AUT-01. Público. El FE navega aquí con window.location, no con fetch
@router.get("/login", response_class=RedirectResponse, status_code=302)
def login(
    request: Request,
    return_to: Annotated[str | None, Query(max_length=512)] = None,
    intento: Annotated[str | None, Query(max_length=64)] = None,
    cierre: CookieCierre = None,
) -> RedirectResponse:
    """Redirige al Hosted UI de AuthKit. `return_to` es la ruta del FE a la que se
    vuelve después; si no es una ruta interna se usa "/". `intento` es un valor
    aleatorio del FE que vuelve solo con el aviso de bloqueo temporal.

    Si este navegador tiene pendiente cerrar una sesión de AuthKit, redirige primero a
    su logout, que vuelve a /login. La siguiente llamada ya va al Hosted UI.
    """
    salida = service.salida_pendiente(cierre, resolver_origen_front(request))
    if salida is not None:
        respuesta = _redireccion(salida)
        # Una sola vez: si AuthKit no la cerrara, no debe quedar en un bucle
        borrar_cookie_cierre(respuesta)
        return respuesta
    url, valor_state = service.iniciar_login(
        return_to, resolver_origen_front(request), intento
    )
    respuesta = _redireccion(url)
    # Lax: tiene que viajar en la navegación de vuelta desde WorkOS
    respuesta.set_cookie(
        COOKIE_STATE,
        valor_state,
        max_age=_DURACION_STATE,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return respuesta


# AUT-01. Público. Es la WORKOS_REDIRECT_URI (o la de la preview): aquí vuelve AuthKit
@router.get("/callback", response_class=RedirectResponse, status_code=302)
def callback(
    request: Request,
    code: ParametroCallback = None,
    state: ParametroCallback = None,
    error: ParametroCallback = None,
    cookie_state: Annotated[
        str | None, Cookie(alias=COOKIE_STATE, max_length=1024)
    ] = None,
) -> RedirectResponse:
    """Crea la cookie de sesión y vuelve al FE o a /login?error=CODIGO."""
    destino, sellada, rechazada = service.completar_login(
        code,
        state,
        error,
        cookie_state,
        _ip(request),
        _user_agent(request),
        resolver_origen_front(request),
    )
    respuesta = _redireccion(destino)
    respuesta.delete_cookie(
        COOKIE_STATE, path="/", secure=True, httponly=True, samesite="lax"
    )
    if sellada:
        guardar_cookie_sesion(respuesta, sellada)
        borrar_cookie_cierre(respuesta)
    elif rechazada:
        guardar_cookie_cierre(respuesta, rechazada)
    return respuesta


# AUT-02. Requiere cookie de sesión. Opcional: /me y las demás rutas ya renuevan solas
@router.post("/refresh", status_code=204, dependencies=[Depends(verificar_origen)])
def refresh(response: Response, sellada: CookieSesion = None) -> None:
    """Renueva el access token de la sesión y reescribe la cookie."""
    sesion = service.refrescar(sellada)
    if sesion is None or not sesion.sellada_nueva:
        raise no_autenticado(
            borrar_cookie=True,
            motivo=motivo_rechazo(sellada),
            cierre=sid_de_cookie(sellada),
        )
    guardar_cookie_sesion(response, sesion.sellada_nueva)


# AUT-03. Idempotente: sin sesión también responde 200
@router.post(
    "/logout", response_model=LogoutResponse, dependencies=[Depends(verificar_origen)]
)
def logout(
    request: Request,
    response: Response,
    sellada: CookieSesion = None,
    cierre: CookieCierre = None,
) -> Any:
    """Borra la cookie y devuelve la URL que cierra la sesión en AuthKit, también si la
    sesión ya estaba revocada, vencida o no se puede validar. Sin nada que cerrar
    devuelve /login.
    """
    url = service.cerrar_sesion(
        sellada, _ip(request), resolver_origen_front(request), cierre
    )
    borrar_cookie_sesion(response)
    borrar_cookie_cierre(response)
    return LogoutResponse(logout_url=url)


# AUT-04. Roles: AUTH. require_auth: una sesión viva de un usuario que luego se
# bloquea o desactiva responde 403 USUARIO_NO_REGISTRADO
@router.get("/me", response_model=UsuarioSesion)
@router.get("/sesion", response_model=UsuarioSesion)
def me(usuario: Annotated[Usuario, Depends(require_auth)]) -> Any:
    """Usuario de la sesión, sus roles, permisos y agencia vigente. 403 si no está
    registrado o no está Activo.
    """
    return service.perfil(usuario)


# --- AUT-05..09 · Usuarios internos (C-05). Roles: ADMIN -------------------------

ConexionSeguridad = Annotated[Connection, Depends(seguridad)]
ConexionCooperativa = Annotated[Connection, Depends(cooperativa)]
Admin = Annotated[Usuario, Depends(require_roles("ADMIN"))]
EditorUsuarios = Annotated[Usuario, Depends(require_roles("ADMIN"))]
IdUsuario = Annotated[int, Path(alias="idUsuario", ge=1)]

router_usuarios = APIRouter(
    prefix="/usuarios",
    route_class=ProblemDetailsRoute,
    responses={**RESPUESTAS_ERROR, 503: {"description": "WorkOS no disponible"}},
    tags=["usuarios"],
    dependencies=[
        Depends(require_auth),
        Depends(_sin_cache),
        trazar(
            "USR",
            "Organizacion.Usuarios",
            auditar=True,
            consultas=frozenset({"/usuarios/busqueda"}),
        ),
    ],
)


directorio_router = APIRouter(
    prefix="/seguridad",
    tags=["seguridad"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        Depends(_sin_cache),
        trazar(
            "USR",
            "Organizacion.Usuarios",
            auditar=True,
            consultas=frozenset({"/directorio-usuarios/busqueda"}),
        ),
    ],
)


def _es_directorio_usuarios(request: Request) -> bool:
    return request.url.path.endswith(
        ("/directorio-usuarios", "/directorio-usuarios/busqueda")
    )


def autorizar_listado_usuarios(
    request: Request, usuario: UsuarioActual, formato: Literal["csv"] | None = None
) -> Usuario:
    directorio = _es_directorio_usuarios(request)
    if formato == "csv" or (
        directorio and exportacion.PERMISO_EXPORTAR in usuario.permisos
    ):
        exportacion.autorizar(usuario)
    else:
        roles = ("ADMIN", "AUDITOR") if directorio else ("ADMIN",)
        require_roles(*roles)(usuario, request)
    return usuario


@directorio_router.get(
    "/directorio-usuarios",
    response_model=PageUsuario,
    operation_id="OrganizacionDirectorioUsuarios",
    responses=exportacion.RESPUESTA_CSV,
)
@router_usuarios.get(
    "",
    response_model=PageUsuario,
    operation_id="AUT05",
    responses=exportacion.RESPUESTA_CSV,
)
def listar_usuarios(
    request: Request,
    usuario: Annotated[Usuario, Depends(autorizar_listado_usuarios)],
    _parametros: Annotated[
        None,
        Depends(
            solo_parametros(
                "estado",
                "idAgencia",
                "idUsuario",
                "rol",
                "vinculado",
                "page",
                "pageSize",
                "sort",
                "formato",
            )
        ),
    ],
    conn: ConexionSeguridad,
    filtro_id_usuario: Annotated[
        int | None, Query(alias="idUsuario", ge=1, le=2147483647)
    ] = None,
    estado: EstadoUsuario | None = None,
    id_agencia: Annotated[
        str | None, Query(alias="idAgencia", pattern=r"^\d{3}$")
    ] = None,
    rol: Rol | None = None,
    vinculado: bool | None = None,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    sort: Annotated[str | None, Query(max_length=40)] = None,
    formato: Literal["csv"] | None = None,
) -> PageUsuario | Response:
    """Listado sin filtros personales en la URL."""
    filtros = BusquedaUsuarios(
        id_usuario=filtro_id_usuario,
        estado=estado,
        id_agencia=id_agencia,
        rol=rol,
        vinculado=vinculado,
        page=page,
        page_size=page_size,
        sort=sort,
        formato=formato,
    )
    return _resultado_usuarios(request, usuario, filtros, conn)


def autorizar_busqueda_usuarios(
    request: Request, usuario: UsuarioActual, filtros: BusquedaUsuarios
) -> tuple[Usuario, BusquedaUsuarios]:
    return autorizar_listado_usuarios(request, usuario, filtros.formato), filtros


@directorio_router.post(
    "/directorio-usuarios/busqueda",
    response_model=PageUsuario,
    operation_id="BuscarDirectorioUsuarios",
    responses=exportacion.RESPUESTA_CSV,
    dependencies=[Depends(solo_parametros()), Depends(verificar_origen)],
)
@router_usuarios.post(
    "/busqueda",
    response_model=PageUsuario,
    operation_id="BuscarUsuarios",
    responses=exportacion.RESPUESTA_CSV,
    dependencies=[Depends(solo_parametros()), Depends(verificar_origen)],
)
def buscar_usuarios(
    request: Request,
    consulta: Annotated[
        tuple[Usuario, BusquedaUsuarios], Depends(autorizar_busqueda_usuarios)
    ],
    conn: ConexionSeguridad,
) -> PageUsuario | Response:
    """Busca o exporta usuarios; recibe los filtros personales en el cuerpo."""
    usuario, filtros = consulta
    return _resultado_usuarios(request, usuario, filtros, conn)


def _resultado_usuarios(
    request: Request, usuario: Usuario, filtros: BusquedaUsuarios, conn: Connection
) -> PageUsuario | Response:
    directorio = _es_directorio_usuarios(request)
    agencia = filtros.id_agencia
    if "AUDITOR" not in usuario.roles or {"CAJERO", "ASESOR"} & set(usuario.roles):
        agencia = agencia_de_consulta(usuario, agencia)
    incluir_correo = not directorio and (
        filtros.formato is None or "ADMIN" in usuario.roles
    )
    if filtros.formato == "csv":
        filas, _ = repository.listar_usuarios(
            conn,
            q=filtros.q.strip() if filtros.q else None,
            estado=filtros.estado,
            agencia_id=int(agencia) if agencia else None,
            rol=filtros.rol,
            vinculado=filtros.vinculado,
            orden=service.orden_listado(filtros.sort, incluir_correo=incluir_correo),
            page=filtros.page,
            page_size=filtros.page_size,
            id_usuario=filtros.id_usuario,
            nombre=filtros.nombre.strip() if filtros.nombre else None,
            incluir_correo=incluir_correo,
        )
        return exportacion.responder_csv(
            usuario,
            ip_cliente(request.scope),
            "usuarios",
            "Organizacion.Usuarios",
            (
                "idUsuario",
                "usuario",
                "nombres",
                "apellidos",
                "documento",
                "estado",
                "roles",
                "idAgencia",
            ),
            (
                (
                    f["UsuarioID"],
                    f["NombreUsuario"],
                    f["Nombres"],
                    f["Apellidos"],
                    exportacion.enmascarar_documento(f["Cedula"]),
                    f["Estado"],
                    ",".join(
                        normalizar_roles((f["RolesWorkOS"] or "").split(","), None)
                    ),
                    codigo_agencia(f["AgenciaID"]),
                )
                for f in filas
            ),
        )
    return service.listar_usuarios(
        conn,
        q=filtros.q,
        estado=filtros.estado,
        id_agencia=agencia,
        rol=filtros.rol,
        vinculado=filtros.vinculado,
        page=filtros.page,
        page_size=filtros.page_size,
        sort=filtros.sort,
        id_usuario=filtros.id_usuario,
        nombre=filtros.nombre,
        incluir_correo=incluir_correo,
    )


@router_usuarios.post(
    "",
    response_model=UsuarioDetalle,
    status_code=201,
    operation_id="AUT06",
    responses={202: {"model": SolicitudAceptada}},
)
def crear_usuario(
    request: Request,
    admin: EditorUsuarios,
    datos: UsuarioCreate,
    conn: ConexionSeguridad,
    conn_coop: ConexionCooperativa,
) -> UsuarioDetalle | JSONResponse:
    """Invita al usuario ordinario o solicita el alta privilegiada."""
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.auth import aprobacion_alta

    de_admin = datos.rol == "ADMIN"
    # Siempre primero: sus niveles e incompatibilidades rechazan sin solicitud
    privilegiada = aprobacion_alta.requiere_aprobacion(datos, admin.roles)
    if de_admin or privilegiada:
        actor = aprobaciones.actual(admin)
        # Para Administrador basta el rol, aunque opere además con caja o asesoría
        autorizado = "ADMIN" in actor.roles if de_admin else actor.global_admin
        if not autorizado:
            raise problema(
                403, "SIN_PERMISO", "El alta requiere administración institucional."
            )
        if not de_admin and aprobacion_alta.operacion() is None:
            raise problema(
                503,
                "OPERACION_NO_CONFIGURADA",
                "Falta configurar la aprobación del alta.",
            )
        solicitud = aprobaciones.servicio().solicitar(
            actor,
            aprobacion_alta.CODIGO_ADMINISTRADOR
            if de_admin
            else aprobacion_alta.CODIGO,
            aprobacion_alta.objetivo(datos),
            datos.model_dump(mode="json", by_alias=True),
            datetime.now(ZoneInfo("America/Guayaquil")).date(),
            aprobaciones.contexto(request, admin),
        )
        return JSONResponse(
            status_code=202,
            content=SolicitudAceptada(id_solicitud=solicitud).model_dump(by_alias=True),
        )
    return service.crear_usuario(
        conn, conn_coop, datos, admin, ip_cliente(request.scope)
    )


@router_usuarios.get(
    "/{idUsuario}", response_model=UsuarioDetalle, operation_id="AUT07"
)
def obtener_usuario(
    _admin: Admin,
    _parametros: Annotated[None, Depends(solo_parametros())],
    id_usuario: IdUsuario,
    conn: ConexionSeguridad,
) -> UsuarioDetalle:
    """Detalle para precargar la edición. estadoInvitacion solo si no está vinculado."""
    return service.obtener_usuario(conn, id_usuario)


def autorizacion_cierre_sesion(admin: Admin) -> Usuario:
    if "seg-sesion-cerrar" not in admin.permisos:
        raise problema(
            403, "SIN_PERMISO", "No tiene permiso para administrar sesiones."
        )
    return admin


AdminSesiones = Annotated[Usuario, Depends(autorizacion_cierre_sesion)]
UsuarioSesiones = Annotated[int, Query(alias="idUsuario", ge=1)]


@directorio_router.get("/sesiones", response_model=list[SesionAdministrativa])
def listar_sesiones_usuario(
    admin: AdminSesiones,
    id_usuario: UsuarioSesiones,
) -> list[SesionAdministrativa]:
    return service.listar_sesiones_usuario(id_usuario, admin)


@directorio_router.delete("/sesiones/{huella}", status_code=204)
def cerrar_sesion_administrativa(
    request: Request,
    admin: AdminSesiones,
    actor: UsuarioAuditoria,
    id_usuario: UsuarioSesiones,
    huella: Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")],
) -> Response:
    service.cerrar_sesiones_usuario(
        id_usuario, admin, actor, ip_cliente(request.scope), huella=huella
    )
    return Response(status_code=204)


@router_usuarios.delete("/{idUsuario}/sesiones", status_code=204)
@directorio_router.delete("/usuarios/{idUsuario}/sesiones", status_code=204)
def cerrar_sesiones_usuario(
    request: Request,
    admin: AdminSesiones,
    actor: UsuarioAuditoria,
    id_usuario: IdUsuario,
) -> Response:
    service.cerrar_sesiones_usuario(id_usuario, admin, actor, ip_cliente(request.scope))
    return Response(status_code=204)


@router_usuarios.patch(
    "/{idUsuario}", response_model=UsuarioDetalle, operation_id="AUT08"
)
def actualizar_usuario(
    request: Request,
    admin: EditorUsuarios,
    id_admin: UsuarioAuditoria,
    id_usuario: IdUsuario,
    cambios: UsuarioUpdate,
    conn: ConexionSeguridad,
    conn_coop: ConexionCooperativa,
) -> UsuarioDetalle:
    """Edita nombres, apellidos, email, estado (motivo obligatorio al bloquear) e
    idAgencia. Bloquear o desactivar corta las sesiones del usuario en WorkOS.
    Reactivar con baja laboral registrada devuelve 409 BAJA_PERSONAL_REGISTRADA.
    """
    return service.actualizar_usuario(
        conn,
        conn_coop,
        id_usuario,
        cambios,
        admin,
        id_admin,
        ip_cliente(request.scope),
    )


@router_usuarios.put(
    "/{idUsuario}/agencia", response_model=UsuarioDetalle, operation_id="E104Agencia"
)
def trasladar_usuario(
    request: Request,
    admin: EditorUsuarios,
    id_admin: UsuarioAuditoria,
    id_usuario: IdUsuario,
    datos: TrasladoUsuario,
    conn: ConexionSeguridad,
    conn_coop: ConexionCooperativa,
) -> UsuarioDetalle:
    return service.actualizar_usuario(
        conn,
        conn_coop,
        id_usuario,
        UsuarioUpdate(id_agencia=datos.id_agencia),
        admin,
        id_admin,
        ip_cliente(request.scope),
    )


@router_usuarios.put(
    "/{idUsuario}/roles",
    response_model=UsuarioDetalle,
    operation_id="AUT09",
    responses={202: {"model": SolicitudAceptada}},
)
def cambiar_rol(
    request: Request,
    admin: EditorUsuarios,
    id_admin: UsuarioAuditoria,
    id_usuario: IdUsuario,
    datos: RolUpdate,
    conn: ConexionSeguridad,
    conn_coop: ConexionCooperativa,
) -> UsuarioDetalle | JSONResponse:
    """Solicita reemplazar el conjunto de roles. Responde 202 y no cambia nada hasta
    que otra persona aprueba. Otorgar ADMIN usa SEG-ADMIN-ROL, los roles privilegiados
    de la política SEG-USUARIO-ROLES y los demás cambios, incluida la retirada,
    SEG-DIRECTORIO con seg:directorio:solicitar. La vigencia se conserva. Responde 200
    solo si los roles ya son los pedidos.
    """
    try:
        return service.cambiar_rol(
            conn,
            conn_coop,
            id_usuario,
            datos,
            admin,
            id_admin,
            ip_cliente(request.scope),
        )
    except HTTPException as error:
        de_admin = isinstance(error, service.AdministradorRequiereAprobacion)
        por_directorio = isinstance(error, service.CambioPorDirectorio)
        detalle: Any = error.detail
        if not (de_admin or por_directorio) and not (
            isinstance(detalle, dict)
            and detalle.get("code") == "APROBACION_REQUERIDA"
            and get_settings().e104_politica_roles_activa
            and get_settings().e104_permiso_aprobar_roles.strip()
        ):
            raise
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.aprobaciones.registro import Objetivo
    from app.modules.auth.aprobacion_roles import CODIGO, CODIGO_ADMINISTRADOR, TIPO

    if por_directorio:
        roles = list(normalizar_roles(datos.roles, datos.rol))
        solicitud = movimiento_directorio(
            request,
            admin,
            Movimiento.model_validate(
                {"accion": "Cambio", "usuario": id_usuario, "roles": roles}
            ),
        )
        return JSONResponse(
            status_code=202, content=solicitud.model_dump(mode="json", by_alias=True)
        )

    actor = aprobaciones.actual(admin)
    autorizado = "ADMIN" in actor.roles if de_admin else actor.global_admin
    if not autorizado or actor.id_interno == id_usuario:
        raise problema(
            403, "SIN_PERMISO", "El solicitante carece de autorización vigente."
        )
    solicitud = aprobaciones.servicio().solicitar(
        actor,
        CODIGO_ADMINISTRADOR if de_admin else CODIGO,
        Objetivo(TIPO, str(id_usuario), None),
        datos.model_dump(mode="json", by_alias=True),
        datetime.now(ZoneInfo("America/Guayaquil")).date(),
        aprobaciones.contexto(request, admin),
    )
    return JSONResponse(
        status_code=202,
        content=SolicitudAceptada(id_solicitud=solicitud).model_dump(by_alias=True),
    )


# #450: rutas de asignaciones reutilizan los routers BFF existentes.


def _editor_asignaciones(admin: Admin, _: EditorUsuarios) -> Usuario:
    return admin


EditorAsignaciones = Annotated[Usuario, Depends(_editor_asignaciones)]


@router_usuarios.get(
    "/{idUsuario}/agencias",
    response_model=AsignacionesUsuario,
    operation_id="AUTAgenciasUsuario",
)
def agencias_usuario(
    _admin: Admin,
    id_usuario: IdUsuario,
    conn: ConexionSeguridad,
    coop: ConexionCooperativa,
) -> AsignacionesUsuario:
    return multiagencia.consultar(conn, coop, id_usuario)


@router_usuarios.put(
    "/{idUsuario}/agencias",
    response_model=AsignacionesUsuario,
    operation_id="AUTGuardarAgencias",
)
def guardar_agencias(
    request: Request,
    actor: EditorAsignaciones,
    id_usuario: IdUsuario,
    datos: AsignacionesEntrada,
    conn: ConexionSeguridad,
    coop: ConexionCooperativa,
) -> AsignacionesUsuario:
    return multiagencia.guardar(
        conn, coop, id_usuario, datos, actor, ip_cliente(request.scope)
    )


@router_usuarios.get(
    "/{idUsuario}/historial",
    response_model=HistorialAgencias,
    operation_id="E104HistorialAgencias",
)
@router_usuarios.get(
    "/{idUsuario}/agencias/historial",
    response_model=HistorialAgencias,
    operation_id="AUTHistorialAgencias",
)
def historial_agencias(
    _admin: Admin,
    id_usuario: IdUsuario,
    conn: ConexionSeguridad,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> HistorialAgencias:
    service._cargar(conn, id_usuario)
    rows, total = agencias_repo.historial(conn, id_usuario, page, page_size)
    return HistorialAgencias(
        items=[CambioAgencia.model_validate(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get(
    "/agencias", response_model=ContextoAgencias, operation_id="AUTAgenciasSesion"
)
def agencias_sesion(
    actor: Annotated[Usuario, Depends(require_auth)],
) -> ContextoAgencias:
    return multiagencia.contexto_usuario(actor)


@router.post(
    "/agencia-activa",
    response_model=ContextoAgencias,
    operation_id="AUTSeleccionarAgencia",
)
def seleccionar_agencia(
    request: Request,
    actor: Annotated[Usuario, Depends(require_auth)],
    datos: SeleccionAgencia,
    conn: ConexionSeguridad,
    coop: ConexionCooperativa,
) -> ContextoAgencias:
    return multiagencia.seleccionar(
        conn, coop, actor, datos.id_agencia, ip_cliente(request.scope)
    )


@router.get(
    "/atajos",
    response_model=AtajosInicio,
    operation_id="AUTAtajosConsultar",
    dependencies=[Depends(solo_parametros())],
)
def consultar_atajos(
    actor: Annotated[Usuario, Depends(require_auth)],
    conn: ConexionSeguridad,
) -> AtajosInicio:
    """Lista ordenada de claves de atajos de inicio del usuario autenticado."""
    return atajos.obtener(conn, exigir_id_interno(actor.interno()))


@router.put(
    "/atajos",
    response_model=AtajosInicio,
    operation_id="AUTAtajosGuardar",
    dependencies=[Depends(solo_parametros())],
)
def guardar_atajos(
    actor: Annotated[Usuario, Depends(require_auth)],
    datos: AtajosInicioUpdate,
    conn: ConexionSeguridad,
) -> AtajosInicio:
    """Reemplaza la lista ordenada de atajos de inicio del usuario autenticado."""
    return atajos.guardar(conn, exigir_id_interno(actor.interno()), datos)


@router_usuarios.get("/{idUsuario}/excepcion-mfa", operation_id="SEG009Consulta")
def estado_excepcion(
    admin: EditorUsuarios, id_usuario: IdUsuario, conn: ConexionSeguridad
) -> EstadoExcepcion:
    from app.modules.aprobaciones import router as aprobaciones

    actor = aprobaciones.actual(admin)
    if not actor.global_admin or not actor.permisos.intersection(
        {"seg:mfa:solicitar", "seg:mfa:aprobar"}
    ):
        raise problema(403, "SIN_PERMISO", "Acceso denegado.")
    return consultar_excepcion(conn, id_usuario, actor.organizacion)


@router_usuarios.post(
    "/{idUsuario}/excepcion-mfa", operation_id="SEG009", status_code=202
)
def solicitar_excepcion(
    request: Request, admin: EditorUsuarios, id_usuario: IdUsuario, datos: Excepcion
) -> SolicitudAceptada:
    """Solicita una excepción temporal de passkey para ingreso con contraseña bajo MFA Required de Hosted AuthKit."""
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.aprobaciones.registro import EXCEPCION_MFA, Objetivo

    actor = aprobaciones.actual(admin)
    destino = Objetivo("Personal", str(id_usuario), None)
    return SolicitudAceptada(
        id_solicitud=aprobaciones.servicio().solicitar(
            actor,
            EXCEPCION_MFA,
            destino,
            datos.model_dump(),
            datetime.now(ZoneInfo("America/Guayaquil")).date(),
            aprobaciones.contexto(request, admin),
        )
    )


@router_usuarios.post(
    "/directorio/movimientos", operation_id="SEG008Solicitud", status_code=202
)
def movimiento_directorio(
    request: Request, admin: EditorUsuarios, datos: Movimiento
) -> SolicitudAceptada:
    """Solicita SEG-DIRECTORIO con seg:directorio:solicitar. Requiere ADMIN sin
    CAJERO ni ASESOR. Otro ADMIN con el mismo alcance y seg:directorio:aprobar
    decide directamente, sin encargos. El afectado no puede solicitar ni decidir.
    La baja corta el acceso al aprobar. Altas y cambios requieren sincronización.
    E0-08 congela roles, estado, agencia, desde, hasta y soporte en la comparación.
    Un Cambio sin desde, hasta ni soporte conserva la vigencia. Con cualquiera de
    los tres, la reemplaza completa. Otorgar ADMIN se solicita en /roles.
    Consultar el detalle por idSolicitud antes de decidir.
    """
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.auth.directorio import CODIGO, _independiente

    actor = aprobaciones.actual(admin)
    destino = datos.objetivo()
    _independiente(destino, actor.id_interno)
    return SolicitudAceptada(
        id_solicitud=aprobaciones.servicio().solicitar(
            actor,
            CODIGO,
            destino,
            # Lo no enviado se distingue de null: decide si se conserva la vigencia
            datos.model_dump(mode="json", by_alias=True, exclude_unset=True),
            datetime.now(ZoneInfo("America/Guayaquil")).date(),
            aprobaciones.contexto(request, admin),
        )
    )


@router_usuarios.post("/directorio/sincronizar", operation_id="SEG008Sincronizar")
def sincronizar_directorio(admin: EditorUsuarios) -> Conteo:
    """Requiere ADMIN sin CAJERO ni ASESOR y seg:directorio:sincronizar.
    Procesa movimientos de la entidad autenticada. Revalida a ambas personas,
    sus permisos y el comprobante. Un 200 con errores no acredita la aplicación.
    """
    from app.modules.aprobaciones.router import actual
    from app.modules.auth.directorio import sincronizar

    actor = actual(admin)
    if (
        not actor.global_admin
        or "seg:directorio:sincronizar" not in admin.permisos
        or "seg:directorio:sincronizar" not in actor.permisos
    ):
        raise problema(403, "SIN_PERMISO", "Falta permiso de sincronización.")
    return sincronizar(actor.sujeto)


@router_usuarios.get("/acceso/politica", operation_id="SEG011Politica")
def politica_personal(_admin: Admin) -> control_personal.PoliticaPersonal:
    """Consulta por entidad. Las propuestas se tramitan con PAR-EDITAR."""
    return control_personal.limites()


@router_usuarios.get("/{idUsuario}/acceso", operation_id="SEG011Estado")
def estado_personal(
    _admin: Admin, id_usuario: IdUsuario, conn: ConexionSeguridad
) -> control_personal.EstadoPersonal:
    """Vigencia y bloqueo temporal. No expone identificadores del proveedor."""
    return control_personal.consultar(conn, id_usuario)


@router_usuarios.post(
    "/{idUsuario}/acceso/desbloquear", status_code=204, operation_id="SEG011Desbloquear"
)
def desbloquear_personal(
    request: Request,
    admin: EditorUsuarios,
    id_usuario: IdUsuario,
    datos: control_personal.DesbloqueoPersonal,
) -> Response:
    """Requiere otro ADMIN sin CAJERO ni ASESOR, seg:personal:desbloquear
    e identidad reciente del titular. Solo para bloqueo temporal. No revierte bajas.
    """
    from app.modules.aprobaciones.router import actual

    control_personal.desbloquear(
        actual(admin), id_usuario, datos, ip_cliente(request.scope)
    )
    return Response(status_code=204)
