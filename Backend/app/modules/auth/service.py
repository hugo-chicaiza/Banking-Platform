"""Reglas de AUT-01..04 (sesión, patrón BFF) y AUT-05..09 (usuarios internos, C-05).

WorkOS guarda credenciales, sesiones y el rol (membresía en EnquoCoop). La base guarda
el usuario interno (Organizacion.Usuarios), su estado, agencia y bloqueos. Nunca se
registran tokens, codes, cookies ni datos personales en logs.
"""

import base64
import binascii
import hashlib
import logging
import re
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from workos.exceptions import (
    AuthenticationException,
    BaseRequestException,
    ServerException,
)
from workos.types.user_management import Invitation, OrganizationMembership, User

from app.core.api.errors import problema
from app.core.api.validaciones import DE_CORREO, DE_NOMBRE, exigir
from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.security import audit
from app.core.security.auth import (
    SesionValida,
    Usuario,
    codigo_agencia,
    motivo_revocacion,
    normalizar_roles,
    organizacion_de_cookie,
    renovar_sesion,
    revocar_sesion_local,
    sesion_invalidada,
    sid_de_cierre,
    sid_de_cookie,
    slug_rol,
    validar_sesion,
)
from app.core.security.operador import auditar
from app.core.security.plataforma import impedir_cambio_de_administrador
from app.integrations.workos_client import (
    get_cookie_password,
    get_frontend_url,
    get_organizacion_id,
    get_redirect_uri,
    get_workos,
    organizacion_sin_configurar,
)
from app.modules.auth import agencias as multiagencia
from app.modules.auth import agencias_repository as agencias_repo
from app.modules.auth import mfa_personal, politica_roles, repository
from app.modules.auth.schemas import (
    BloqueoVigente,
    EstadoInvitacion,
    PageUsuario,
    RolUpdate,
    SesionAdministrativa,
    UsuarioCreate,
    UsuarioDetalle,
    UsuarioResumen,
    UsuarioSesion,
    UsuarioUpdate,
)
from app.modules.seguridad import segregacion

logger = logging.getLogger(__name__)

# Ruta interna del FE: empieza con "/"
_RUTA_INTERNA = re.compile(r"^/(?![/\\])[!-\[\]-~]{0,511}$")
_VERIFICADOR_PKCE = re.compile(r"[A-Za-z0-9_-]{43}")
_INTENTO = re.compile(r"[A-Za-z0-9_-]{22,64}")
_RUTA_POR_DEFECTO = "/"
_RUTA_LOGIN = "/login"
_TABLA_AUDITORIA = "WorkOS.Sesiones"
# Códigos de error de WorkOS (user_already_organization_member): se publican tal cual
_CODIGO_WORKOS = re.compile(r"[a-z0-9_]{1,64}")


def ruta_segura(return_to: str | None) -> str:
    """return_to solo puede ser una ruta del FE; si no, se usa "/"."""
    if return_to and _RUTA_INTERNA.fullmatch(return_to):
        return return_to
    return _RUTA_POR_DEFECTO


def _url_error(code: str, origen: str) -> str:
    return f"{origen}{_RUTA_LOGIN}?error={code}"


def _redirect_uri(origen: str) -> str:
    """WORKOS_REDIRECT_URI; desde una preview (backend-dev), la misma ruta en el origen
    de la preview: así la cookie de state vuelve al host que la creó.
    """
    configurada = get_redirect_uri()
    if origen == get_frontend_url():
        return configurada
    return f"{origen}{urlsplit(configurada).path}"


def _auditar(
    accion: str,
    resultado: audit.Resultado,
    descripcion: str,
    ip: str | None,
    sujeto: str | None = None,
    *,
    sesion: str | None = None,
) -> None:
    # `sujeto` (id de WorkOS): al escribir se busca su UsuarioID y su agencia, que no
    # pueden quedar vacíos. Sin sujeto (login fallido) no hay a quién atribuirlo.
    audit.registrar(
        audit.EventoAuditoria(
            accion=accion,
            tabla=_TABLA_AUDITORIA,
            id_registro=None,
            resultado=resultado,
            usuario=None,
            ip=ip,
            descripcion=descripcion,
            sujeto=sujeto,
            sesion=sesion,
        )
    )


# --- AUT-01 login + callback -------------------------------------------------------


class _InvitadoNoAutorizado(Exception):
    pass


def _vincular(
    id_workos: str,
    email: str,
    email_verificado: bool,
    ip: str | None,
    autorizar_invitado: Callable[[Connection, int], bool],
) -> bool:
    """Primer login de un usuario creado con AUT-06: guarda su KeyUsuario (mismo
    email, verificado por WorkOS al aceptar la invitación). El ingreso se registra después.

    Si la base falla el login sigue: las rutas protegidas responderán 403 hasta que
    el vínculo exista (fallan cerradas).
    """
    correo = email.lower()
    activado = False
    try:
        with get_engine("seguridad").begin() as conn:
            if get_settings().e104_recuperar_correo and (
                not repository.bloquear_cambios_administrativos(conn)
                or repository.invitacion_en_conciliacion(conn, email.lower())
            ):
                return False
            invitado = (
                repository.invitado_para_ingreso(conn, id_workos, correo)
                if email_verificado
                else None
            )
            if invitado is not None:
                activado = repository.activar_invitado(conn, id_workos, correo)
                if not activado or not autorizar_invitado(conn, invitado):
                    raise _InvitadoNoAutorizado
                vinculado = True
            else:
                vinculado = email_verificado and repository.vincular(
                    conn, id_workos, correo
                )
            # El acceso se registra solo tras completar todas las comprobaciones.
    except _InvitadoNoAutorizado:
        return False
    except SQLAlchemyError as exc:
        logger.warning("auth: no se pudo vincular error=%s", type(exc).__name__)
        return False
    if vinculado:
        _auditar(
            "VINCULAR",
            "Exitoso",
            f"AUT-01 Vínculo workos_user={id_workos}",
            ip,
            id_workos,
        )
    return activado


def _descartar(id_sesion: str | None) -> None:
    """Revoca en WorkOS la sesión recién creada que no llega a ser cookie."""
    if not id_sesion:
        logger.warning("auth: sesión rechazada sin sid, no se pudo revocar")
        return
    try:
        get_workos().user_management.revoke_session(session_id=id_sesion)
    except Exception as exc:  # noqa: BLE001 - la cookie no se crea igual
        logger.warning("auth: no se pudo revocar la sesión tipo=%s", type(exc).__name__)


def _abierta(sesion: Any) -> bool:
    """Sesión de WorkOS activa y no vencida. Si expires_at no se entiende, cuenta como
    abierta (falla cerrado).
    """
    if sesion.status != "active":
        return False
    try:
        vence = datetime.fromisoformat(sesion.expires_at)
    except (AttributeError, TypeError, ValueError):
        return True
    return vence > datetime.now(UTC)


def _reemplazar_en_transaccion(
    conn: Connection, usuario: Usuario, interno: int, ip: str | None
) -> list[str] | None:
    if not repository.bloquear_ingreso(conn, interno) or sesion_invalidada(
        usuario.id_sesion, conexion=conn
    ):
        return None
    gestion = get_workos().user_management
    abiertas = [
        s.id
        for s in gestion.list_sessions(user_id=usuario.id_usuario)
        if s.organization_id == usuario.id_organizacion and _abierta(s)
    ]
    if usuario.id_sesion not in abiertas:
        return None
    anteriores = [sid for sid in abiertas if sid != usuario.id_sesion]
    for sid in anteriores:
        if sesion_invalidada(sid, conexion=conn):
            continue
        repository.invalidar_sesion(
            conn, hashlib.sha256(sid.encode()).digest(), "Reemplazada"
        )
        audit.registrar_en_transaccion(
            conn,
            audit.EventoAuditoria(
                accion="SEG_SESION_CERRADA",
                tabla=_TABLA_AUDITORIA,
                id_registro=None,
                resultado="Exitoso",
                usuario=interno,
                ip=ip,
                descripcion="Sesión Reemplazada al iniciar otra sesión.",
                sujeto=usuario.id_usuario,
                sesion=sid,
            ),
        )
    return anteriores


def _revocar_anteriores(anteriores: list[str]) -> None:
    for sid in anteriores:
        revocar_sesion_local(sid)
        _descartar(sid)


def _sesion_unica(usuario: Usuario, interno: int, ip: str | None) -> str | None:
    """Serializa los reemplazos por usuario y conserva evidencia del cierre."""
    try:
        with _workos("reemplazar_sesion"):
            with get_engine("seguridad").begin() as conn:
                anteriores = _reemplazar_en_transaccion(conn, usuario, interno, ip)
                if anteriores is None:
                    return "AUTENTICACION_NO_DISPONIBLE"
            _revocar_anteriores(anteriores)
    except (HTTPException, SQLAlchemyError):
        return "AUTENTICACION_NO_DISPONIBLE"
    return None


def _no_habilitado(
    sellada: str,
    ip: str | None,
    *,
    validada: SesionValida | None = None,
    unicidad_comprobada: bool = False,
) -> str | None:
    """Código de error si la sesión recién creada no puede entrar; None si puede.

    Solo entra un usuario interno vinculado y Activo (Bloqueado o Inactivo no), con
    sesión de una entidad activa: WorkOS no tiene bloqueo de usuario y con la membresía inactiva
    igual entrega una sesión, sin organización. Si no puede entrar, la sesión nueva se revoca en WorkOS
    para que no quede viva.
    """
    try:
        sesion = validada or validar_sesion(sellada)
    except HTTPException as exc:
        if exc.status_code == 403:
            return "USUARIO_NO_HABILITADO"
        # No se pudieron descargar las llaves de WorkOS
        return "AUTENTICACION_NO_DISPONIBLE"
    if sesion is None:
        return "CREDENCIALES_INVALIDAS"
    usuario = sesion.usuario
    interno = usuario.interno()
    if interno is None or not usuario.roles:
        _descartar(usuario.id_sesion)
        return "USUARIO_NO_HABILITADO"
    alcance_global = "ADMIN" in usuario.roles and not multiagencia.UNICA.intersection(
        usuario.roles
    )
    if not alcance_global:
        try:
            tiene_agencia = bool(usuario.agencias_permitidas())
        except HTTPException:
            _descartar(usuario.id_sesion)
            return "AUTENTICACION_NO_DISPONIBLE"
        if not tiene_agencia:
            _descartar(usuario.id_sesion)
            return "USUARIO_NO_HABILITADO"
    codigo = None if unicidad_comprobada else _sesion_unica(usuario, interno, ip)
    if codigo is not None:
        _descartar(usuario.id_sesion)
    return codigo


def iniciar_login(
    return_to: str | None, origen: str, intento: str | None = None
) -> tuple[str, str]:
    """Devuelve la URL del Hosted UI y el valor de la cookie de state.

    La cookie guarda el state, el verificador PKCE, la ruta de regreso y el `intento`
    del FE, que solo vuelve con el aviso de bloqueo para que un enlace no lo imite.
    `origen` es
    el del FE (resolver_origen_front): define a qué callback vuelve AuthKit.
    """
    state = secrets.token_urlsafe(32)
    verificador = secrets.token_urlsafe(32)
    resumen = hashlib.sha256(verificador.encode("ascii")).digest()
    desafio = base64.urlsafe_b64encode(resumen).decode("ascii").rstrip("=")
    # Sin el relleno "=": así el valor de la cookie no necesita comillas
    ruta = ruta_segura(return_to).encode()
    destino = base64.urlsafe_b64encode(ruta).decode().rstrip("=")
    url = get_workos().user_management.get_authorization_url(
        provider="authkit",
        redirect_uri=_redirect_uri(origen),
        state=state,
        code_challenge=desafio,
    )
    # max_age=0: AuthKit pide credenciales y 2FA en cada login aunque su sesión del
    # navegador siga viva. Sin esto, tras un login rechazado (usuario inactivo, sesión
    # abierta) AuthKit vuelve a entrar solo con el mismo usuario y no deja cambiarlo;
    # en un equipo compartido (caja) el siguiente usuario entraría como el anterior.
    # El SDK 5.46 no tiene el parámetro.
    url = f"{url}&max_age=0"
    if not _INTENTO.fullmatch(intento or ""):
        intento = ""
    return url, f"{state}.{verificador}.{destino}.{intento}"


def _leer_cookie_state(valor: str | None) -> tuple[str, str, str, str] | None:
    partes = (valor or "").split(".")
    if len(partes) == 3:  # Ingresos iniciados antes de incluir el intento
        partes.append("")
    if len(partes) != 4:
        return None
    state, verificador, destino, intento = partes
    if intento and not _INTENTO.fullmatch(intento):
        return None
    if not _VERIFICADOR_PKCE.fullmatch(verificador):
        return None
    try:
        relleno = "=" * (-len(destino) % 4)
        ruta = base64.urlsafe_b64decode((destino + relleno).encode()).decode()
    except (binascii.Error, UnicodeDecodeError):
        return None
    return state, verificador, ruta_segura(ruta), intento


def completar_login(
    code: str | None,
    state: str | None,
    error: str | None,
    cookie_state: str | None,
    ip: str | None,
    user_agent: str | None,
    origen: str,
) -> tuple[str, str | None, str | None]:
    """Canjea el code. Devuelve a dónde redirigir (en `origen`, el del FE), la sesión
    sellada (None si falló) y, si AuthKit autenticó pero no se admite el ingreso, el sid
    que queda por cerrar en el navegador.
    """
    guardado = _leer_cookie_state(cookie_state)
    rechazada: str | None = None

    def fallo(code_error: str, motivo: str) -> tuple[str, None, str | None]:
        logger.warning("auth: login fallido motivo=%s", motivo)
        _auditar("LOGIN", "Fallido", f"AUT-01 Inicio de sesión {code_error}", ip)
        return _url_error(code_error, origen), None, rechazada

    if error:
        # El usuario canceló en el Hosted UI o WorkOS rechazó la solicitud
        return fallo("LOGIN_CANCELADO", "error_en_callback")
    if (
        not code
        or not state
        or guardado is None
        or not secrets.compare_digest(state, guardado[0])
    ):
        return fallo("SOLICITUD_INVALIDA", "state")

    _, verificador, ruta, intento = guardado
    try:
        resultado = get_workos().user_management.authenticate_with_code(
            code=code,
            code_verifier=verificador,
            session={"seal_session": True, "cookie_password": get_cookie_password()},
            ip_address=ip,
            user_agent=user_agent,
        )
    except (ServerException, httpx.HTTPError) as exc:
        logger.error("auth: WorkOS no disponible tipo=%s", type(exc).__name__)
        return _url_error("AUTENTICACION_NO_DISPONIBLE", origen), None, None
    except BaseRequestException as exc:
        # code y request_id de WorkOS sirven para soporte y no son secretos
        logger.warning(
            "auth: WorkOS rechazó el code code=%s request_id=%s",
            exc.code or exc.error,
            exc.request_id,
        )
        return fallo("CREDENCIALES_INVALIDAS", "code")

    if not resultado.sealed_session:
        return fallo("CREDENCIALES_INVALIDAS", "sin_sesion")
    rechazada = sid_de_cookie(resultado.sealed_session)
    from app.modules.auth.control_personal import bloqueo_del_callback

    # Rechazar otra organizacion antes de vincular o modificar datos locales.
    try:
        with bloqueo_del_callback() as bloqueo:
            validada = (
                validar_sesion(resultado.sealed_session, ingreso=resultado)
                if get_settings().personal_mfa_obligatorio
                else validar_sesion(resultado.sealed_session)
            )
    except HTTPException as exc:
        if exc.status_code == 403:
            # Membresía inactiva (usuario Inactivo o Bloqueado): WorkOS igual crea la
            # sesión, sin organización. Se revoca para que no quede viva.
            _descartar(sid_de_cookie(resultado.sealed_session))
            return fallo("USUARIO_NO_HABILITADO", "organizacion")
        logger.error("auth: no se pudo validar la sesión nueva")
        return _url_error("AUTENTICACION_NO_DISPONIBLE", origen), None, rechazada
    if validada is None:
        _descartar(sid_de_cookie(resultado.sealed_session))
        if bloqueo.hasta is not None and bloqueo.hasta > datetime.now(UTC):
            destino, _, _ = fallo("BLOQUEO_TEMPORAL", "bloqueo_temporal")
            # Segundo superior: a la hora mostrada el bloqueo ya terminó
            hasta = (bloqueo.hasta + timedelta(microseconds=999_999)).replace(
                microsecond=0
            )
            datos = {"bloqueoHasta": hasta.isoformat()}
            if intento:
                datos["intento"] = intento
            return f"{destino}&{urlencode(datos)}", None, rechazada
        return fallo("CREDENCIALES_INVALIDAS", "sin_sesion_validada")
    sellada = resultado.sealed_session
    if get_settings().personal_mfa_obligatorio:
        sellada = mfa_personal.marcar(sellada, validada.solicitud_mfa)
    usuario = validada.usuario
    rechazada = usuario.id_sesion
    anteriores: list[str] = []

    def autorizar_invitado(conn: Connection, interno: int) -> bool:
        if not usuario.roles:
            return False
        try:
            with _workos("reemplazar_sesion"):
                if not multiagencia.alcance_sesion_en_transaccion(
                    conn, usuario.id_usuario, usuario.roles
                ):
                    return False
                reemplazadas = _reemplazar_en_transaccion(conn, usuario, interno, ip)
        except HTTPException:
            return False
        if reemplazadas is None:
            return False
        anteriores.extend(reemplazadas)
        return True

    activado = _vincular(
        resultado.user.id,
        resultado.user.email,
        resultado.user.email_verified,
        ip,
        autorizar_invitado,
    )
    if activado:
        _revocar_anteriores(anteriores)
    codigo = _no_habilitado(
        resultado.sealed_session,
        ip,
        validada=validada,
        unicidad_comprobada=bool(activado),
    )
    if codigo is not None:
        logger.info("auth: login rechazado")
        return fallo(codigo, "no_habilitado")
    from app.modules.auth.acceso_personal import registrar_ingreso

    if not (
        registrar_ingreso(usuario, solicitud_mfa=validada.solicitud_mfa)
        if get_settings().personal_mfa_obligatorio
        else registrar_ingreso(usuario)
    ):
        _descartar(usuario.id_sesion)
        return fallo("USUARIO_NO_HABILITADO", "vigencia")
    _auditar(
        "LOGIN",
        "Exitoso",
        ("SEG009 AuthKit excepción" if validada.solicitud_mfa else "SEG009 Passkey")
        if get_settings().personal_mfa_obligatorio
        else "AUT-01 Inicio de sesión",
        ip,
        resultado.user.id,
        sesion=validada.usuario.id_sesion,
    )
    logger.info("auth: login completado")
    return f"{origen}{ruta}", sellada, None


# --- AUT-02 refresh ----------------------------------------------------------------


def refrescar(sellada: str | None) -> SesionValida | None:
    """Renueva el access token aunque no haya vencido. None si la sesión no sirve."""
    return renovar_sesion(sellada) if sellada else None


# --- AUT-03 logout -----------------------------------------------------------------


def _url_salida(sid: str, origen: str) -> str:
    """Logout del Hosted UI, que vuelve a /login. No llama a WorkOS."""
    return get_workos().user_management.get_logout_url(
        session_id=sid, return_to=f"{origen}{_RUTA_LOGIN}"
    )


def salida_pendiente(cierre: str | None, origen: str) -> str | None:
    """Logout de AuthKit que falta en este navegador. None si no hay ninguno."""
    sid = sid_de_cierre(cierre)
    return _url_salida(sid, origen) if sid else None


def _invalidar_y_encolar(sid: str) -> None:
    """Rechaza el sid desde ya y deja pendiente su revocación en WorkOS, o ninguna de las
    dos. Lanza SQLAlchemyError si no se pudo guardar."""
    from app.modules.auth.acceso_personal import encolar_cierre

    huella = hashlib.sha256(sid.encode()).digest()
    with get_engine("seguridad").begin() as conn:
        encolado = entidad.actual() is not None and encolar_cierre(conn, huella)
        repository.invalidar_sesion(conn, huella, "Logout")
    if not encolado:
        _descartar(sid)


def _cerrar_sin_validar(sellada: str, ip: str | None, origen: str) -> str | None:
    """Sesión revocada, vencida o que no se pudo validar. El sid sale de la cookie, que
    está autenticada, y solo sirve para cerrar. None si no se puede leer."""
    sid = sid_de_cookie(sellada)
    if sid is None:
        return None
    try:
        entidad.fijar(entidad.resolver(organizacion_de_cookie(sellada)))
    except (entidad.OrganizacionNoRegistrada, entidad.RegistroNoDisponible):
        logger.warning("auth: cierre de una sesión sin entidad activa")
    try:
        _invalidar_y_encolar(sid)
    except SQLAlchemyError as exc:
        # Sin constancia local, la sesión se corta al menos en WorkOS
        logger.warning(
            "auth: no se pudo persistir el cierre tipo=%s", type(exc).__name__
        )
        _descartar(sid)
    if motivo_revocacion(sid) is None:
        revocar_sesion_local(sid)
    _auditar(
        "LOGOUT",
        "Fallido",
        "AUT-03 Cierre de sesión sin sesión válida",
        ip,
        sesion=sid,
    )
    return _url_salida(sid, origen)


def cerrar_sesion(
    sellada: str | None, ip: str | None, origen: str, cierre: str | None = None
) -> str:
    """URL a la que el FE debe navegar. Idempotente: sin nada que cerrar devuelve
    /login del `origen` (el del FE). `cierre`: cookie del cierre pendiente.
    """
    login = f"{origen}{_RUTA_LOGIN}"
    if not sellada:
        return salida_pendiente(cierre, origen) or login
    # Si el access token venció hay que renovarlo para conocer el id de la sesión
    try:
        sesion = validar_sesion(sellada)
    except HTTPException:
        # WorkOS o la base no responden, o la organización no tiene entidad activa
        sesion = None
    if sesion is None:
        url = _cerrar_sin_validar(sellada, ip, origen)
        if url is not None:
            return url
        _auditar("LOGOUT", "Fallido", "AUT-03 Cierre de sesión sin sesión válida", ip)
        return salida_pendiente(cierre, origen) or login
    sid = sesion.usuario.id_sesion
    try:
        _invalidar_y_encolar(sid)
    except SQLAlchemyError as exc:
        logger.warning(
            "auth: no se pudo persistir el cierre tipo=%s", type(exc).__name__
        )
        raise problema(
            503, "AUTENTICACION_NO_DISPONIBLE", "No se pudo cerrar la sesión."
        ) from None
    revocar_sesion_local(sid)
    # Aquí ya no sirve en ninguna instancia. En WorkOS la termina el navegador al pasar
    # por el logout: revocarla antes dejaría sin garantía que AuthKit la olvide. Si no
    # llega, la revoca SEG_INACTIVAR_PERSONAL con lo que quedó encolado.
    url = _url_salida(sid, origen)
    _auditar(
        "LOGOUT",
        "Exitoso",
        f"AUT-03 Cierre de sesión workos_user={sesion.usuario.id_usuario}",
        ip,
        sesion.usuario.id_usuario,
    )
    return url


# --- AUT-04 me ---------------------------------------------------------------------


def _nombre_agencia(agencia: str | None) -> str | None:
    if agencia is None or not get_settings().cooperativa_db_server:
        return None
    try:
        with get_engine("cooperativa").connect() as conn:
            return agencias_repo.nombre_agencia(conn, agencia)
    except SQLAlchemyError as exc:
        logger.warning(
            "auth: nombre de agencia no disponible tipo=%s", type(exc).__name__
        )
        return None


def _ultima_conexion(usuario: Usuario) -> datetime | None:
    sesion = usuario.id_sesion
    if not sesion or len(sesion) > 64 or not get_settings().seguridad_db_server:
        return None
    interno = usuario.interno()
    if interno is None:
        return None
    try:
        with get_engine("seguridad").connect() as conn:
            return repository.ingreso_anterior(conn, interno, sesion)
    except SQLAlchemyError as exc:
        logger.warning(
            "auth: ingreso anterior no disponible tipo=%s", type(exc).__name__
        )
        return None


def perfil(usuario: Usuario) -> UsuarioSesion:
    from app.core.security import modulos
    from app.core.security.plataforma import es_administrador
    from app.modules.seguridad import accesos, funciones
    from app.modules.tarjetas.accesos import permisos_para_frontend

    autorizacion = funciones.efectivos(usuario) if funciones.activa() else None
    agencia = usuario.agencia()
    return UsuarioSesion(
        id_usuario=usuario.id_usuario,
        nombre=usuario.nombre,
        email=usuario.email,
        id_organizacion=usuario.id_organizacion,
        roles=list(usuario.roles),
        permisos=permisos_para_frontend(
            usuario.permisos,
            usuario.roles,
            autorizacion.funciones if autorizacion else None,
        ),
        id_agencia=agencia,
        nombre_agencia=_nombre_agencia(agencia),
        ultima_conexion=_ultima_conexion(usuario),
        administrador_plataforma=es_administrador(usuario),
        modulos=list(modulos.contratados()),
        accesos_secciones=(
            accesos.efectivos(usuario)
            if accesos.activa() and not funciones.activa()
            else None
        ),
        autorizacion=autorizacion,
    )


def validar_participante_boveda(
    id_usuario: int, id_agencia: str, roles_permitidos: frozenset[str]
) -> None:
    """Valida identidad interna vigente y alcance del autorizador/testigo.

    Usa la copia de roles de la última sesión, igual que Caja. No constituye una
    segunda autenticación ni prueba de presencia física del participante.
    """
    with get_engine("seguridad").connect() as conn:
        fila = repository.obtener_usuario(conn, id_usuario)
        if fila is None or fila["Estado"] != "Activo" or not fila["KeyUsuario"]:
            raise problema(
                422, "PARTICIPANTE_NO_HABILITADO", "El participante no está habilitado."
            )
        roles = set(normalizar_roles((fila["RolesWorkOS"] or "").split(","), None))
        if (
            not roles & roles_permitidos
            or repository.bloqueo_vigente(conn, id_usuario) is not None
        ):
            raise problema(
                422, "PARTICIPANTE_NO_HABILITADO", "El participante no está habilitado."
            )
        auditor_global = "AUDITOR" in roles_permitidos and "AUDITOR" in roles
        if not auditor_global and codigo_agencia(fila["AgenciaID"]) != id_agencia:
            raise problema(
                403, "SIN_ACCESO_AGENCIA", "El participante pertenece a otra agencia."
            )


# --- AUT-05..09 usuarios internos (C-05) -------------------------------------------
#
# La base es la fuente del usuario interno (datos, estado, agencia, bloqueos) y WorkOS
# la del rol (membresía en EnquoCoop), que se copia en RolesWorkOS. Las llamadas a
# WorkOS van dentro de la transacción: si fallan, la base se revierte (503). Lo que
# WorkOS ya aplicó se deshace en orden inverso (best effort, queda en el log).

_TABLA_USUARIOS = "Organizacion.Usuarios"
_ORDEN_POR_DEFECTO = "fechaCreacion,desc"
_ORDENES = frozenset(
    f"{campo},{direccion}"
    for campo in (
        "username",
        "nombres",
        "apellidos",
        "email",
        "estado",
        "fechaCreacion",
        "idUsuario",
        "idAgencia",
        "roles",
    )
    for direccion in ("asc", "desc")
)
_ESTADOS_INVITACION: frozenset[str] = frozenset(
    {"pending", "accepted", "expired", "revoked"}
)
_SLUG_ADMIN = slug_rol("ADMIN")

Deshacer = list[Callable[[], object]]


@contextmanager
def _workos(operacion: str) -> Iterator[None]:
    """Traduce los errores de WorkOS: caído o mal configurado → 503; rechazo → 422."""
    try:
        yield
    except (ServerException, AuthenticationException, httpx.HTTPError) as exc:
        logger.error(
            "usuarios: WorkOS no disponible operacion=%s tipo=%s",
            operacion,
            type(exc).__name__,
        )
        raise problema(
            503, "WORKOS_NO_DISPONIBLE", "El servicio de usuarios no está disponible."
        ) from None
    except BaseRequestException as exc:
        recibido = exc.code or exc.error
        codigo = (
            recibido
            if isinstance(recibido, str) and _CODIGO_WORKOS.fullmatch(recibido)
            else None
        )
        logger.warning(
            "usuarios: WorkOS rechazó operacion=%s code=%s",
            operacion,
            codigo,
        )
        mensaje = "WorkOS rechazó la operación solicitada."
        if codigo:
            mensaje = f"WorkOS rechazó la operación solicitada ({codigo})."
        raise problema(422, "WORKOS_RECHAZO", mensaje) from None


def _deshacer(pasos: Deshacer) -> None:
    for paso in reversed(pasos):
        try:
            paso()
        except Exception as exc:  # noqa: BLE001 - best effort, se registra
            logger.error(
                "usuarios: no se pudo deshacer en WorkOS tipo=%s (revisar a mano)",
                type(exc).__name__,
            )


@contextmanager
def _mutacion_compensable(
    operacion: str, deshacer: Deshacer, compensar: Callable[[], object]
) -> Iterator[None]:
    """Un error transitorio no confirma que el proveedor descartara la escritura."""
    try:
        with _workos(operacion):
            yield
    except HTTPException as error:
        if error.status_code == 503:
            _deshacer([compensar])
        raise
    else:
        deshacer.append(compensar)


def _no_encontrado() -> HTTPException:
    return problema(404, "USUARIO_NO_ENCONTRADO", "El usuario no existe.")


def _duplicado() -> HTTPException:
    return problema(
        409,
        "USUARIO_DUPLICADO",
        "Ya existe un usuario con ese username, email o cédula.",
    )


def _roles(fila: repository.Fila) -> tuple[str, ...]:
    return tuple(normalizar_roles((fila["RolesWorkOS"] or "").split(","), None))


def _rol(fila: repository.Fila) -> str | None:
    roles = _roles(fila)
    return roles[0] if roles else None


def _resumen(fila: repository.Fila) -> UsuarioResumen:
    return UsuarioResumen(
        id_usuario=fila["UsuarioID"],
        username=fila["NombreUsuario"],
        nombres=fila["Nombres"],
        apellidos=fila["Apellidos"],
        email=fila["Email"],
        rol=_rol(fila),
        roles=list(_roles(fila)),
        estado=fila["Estado"],
        id_agencia=codigo_agencia(fila["AgenciaID"]),
        vinculado=fila["KeyUsuario"] is not None,
        fecha_creacion=fila["FechaCreacion"],
    )


def _detalle(
    conn: Connection,
    fila: repository.Fila,
    estado_invitacion: EstadoInvitacion | None = None,
) -> UsuarioDetalle:
    bloqueo = None
    if fila["Estado"] == "Bloqueado":
        vigente = repository.bloqueo_vigente(conn, fila["UsuarioID"])
        if vigente is not None:
            bloqueo = BloqueoVigente(
                motivo=vigente["MotivoBloqueo"],
                fecha_bloqueo=vigente["FechaBloqueo"],
                observaciones=vigente["Observaciones"],
            )
    return UsuarioDetalle(
        **_resumen(fila).model_dump(),
        cedula=fila["Cedula"],
        ultimo_acceso=repository.fecha(fila["UltimoAcceso"]),
        estado_invitacion=estado_invitacion,
        bloqueo=bloqueo,
    )


def _cargar(
    conn: Connection, id_usuario: int, bloquear: bool = False
) -> repository.Fila:
    fila = repository.obtener_usuario(conn, id_usuario, bloquear=bloquear)
    if fila is None:
        raise _no_encontrado()
    return fila


def _validar_agencia(conn_coop: Connection, id_agencia: str) -> None:
    if not repository.agencia_activa(conn_coop, id_agencia):
        raise problema(
            422, "AGENCIA_INVALIDA", "La agencia no existe o no está activa."
        )


def bloquear_corte_caja(conn_coop: Connection) -> None:
    """Serializa altas, traslados y cambios de rol con la baja de agencias (E1-04)."""
    from app.modules.organizacion.repository import bloquear_corte_asignaciones

    bloquear_corte_asignaciones(conn_coop)


# --- WorkOS ------------------------------------------------------------------------


def _inviter(usuario: Usuario) -> str | None:
    # WorkOS exige que quien invita sea miembro de la organización
    if usuario.id_organizacion == get_organizacion_id():
        return usuario.id_usuario
    return None


def _invitar(email: str, rol: str, usuario: Usuario) -> Invitation:
    with _workos("send_invitation"):
        return get_workos().user_management.send_invitation(
            email=email,
            organization_id=get_organizacion_id(),
            role_slug=slug_rol(rol),
            inviter_user_id=_inviter(usuario),
        )


def _revocar_invitacion(id_invitacion: str) -> None:
    with _workos("revoke_invitation"):
        get_workos().user_management.revoke_invitation(id_invitacion)


def _invitacion_pendiente(email: str) -> Invitation | None:
    return next(iter(_invitaciones_pendientes(email)), None)


def _invitaciones_pendientes(email: str) -> list[Invitation]:
    with _workos("list_invitations"):
        invitaciones = get_workos().user_management.list_invitations(
            email=email, organization_id=get_organizacion_id()
        )
        return [i for i in invitaciones if i.state == "pending"]


def _revocar_invitacion_pendiente(
    fila: repository.Fila, usuario: Usuario, deshacer: Deshacer
) -> None:
    pendiente = _invitacion_pendiente(fila["Email"])
    if pendiente is None:
        return
    rol = _rol(fila)
    if rol is None:
        raise problema(
            409, "INVITACION_SIN_ROL", "La invitación no tiene un rol restaurable."
        )
    _revocar_invitacion(pendiente.id)
    deshacer.append(lambda: _invitar(fila["Email"], rol, usuario))


def _membresia(id_workos: str) -> OrganizationMembership | None:
    with _workos("list_organization_memberships"):
        membresias = get_workos().user_management.list_organization_memberships(
            user_id=id_workos,
            organization_id=get_organizacion_id(),
            statuses=["active", "inactive"],
        )
        return next(iter(membresias), None)


def _usuario_workos(email: str) -> User | None:
    with _workos("list_users"):
        usuarios = get_workos().user_management.list_users(email=email, limit=1)
        return next(iter(usuarios), None)


def _resolver_sin_vinculo(conn: Connection, fila: repository.Fila) -> str | None:
    """Fila sin KeyUsuario: decide qué hay en WorkOS con ese email.

    - Ni usuario ni miembro: None, la invitación sigue pendiente (se revoca y reinvita).
    - Usuario de WorkOS sin membresía en EnquoCoop: 409, no se reinvita.
    - Miembro de EnquoCoop (aceptó, pero el login no lo vinculó): su id. Si WorkOS
      verificó su email se guarda como KeyUsuario, igual que en el primer login.
    """
    encontrado = _usuario_workos(fila["Email"])
    if encontrado is None:
        return None
    if _membresia(encontrado.id) is None:
        raise problema(
            409,
            "USUARIO_WORKOS_SIN_MEMBRESIA",
            "El email ya tiene usuario en WorkOS, pero no es miembro de la organización.",
        )
    if repository.vinculado_a_otro(conn, encontrado.id, fila["UsuarioID"]):
        logger.warning(
            "usuarios: workos_user=%s ya vinculado a otro usuario", encontrado.id
        )
        raise problema(
            409,
            "VINCULO_EN_CONFLICTO",
            "El usuario de WorkOS ya está vinculado a otro usuario interno.",
        )
    if encontrado.email_verified and repository.vincular_por_id(
        conn, fila["UsuarioID"], encontrado.id
    ):
        logger.info(
            "usuarios: vinculado id=%s workos_user=%s", fila["UsuarioID"], encontrado.id
        )
    return encontrado.id


def _slugs(membresia: OrganizationMembership) -> set[str]:
    roles = membresia.roles or ([membresia.role] if membresia.role else [])
    return {rol["slug"] for rol in roles}


@contextmanager
def proteger_apertura_caja(
    conn: Connection, id_usuario: int, usuario: Usuario
) -> Iterator[None]:
    """Mantiene el bloqueo de edición hasta confirmar la apertura en Caja."""
    with conn.begin():
        fila = repository.obtener_usuario(conn, id_usuario, bloquear=True)
        if (
            fila is None
            or fila["Estado"] != "Activo"
            or fila["KeyUsuario"] != usuario.id_usuario
        ):
            raise problema(
                403, "USUARIO_INTERNO_NO_VINCULADO", "Su usuario no está habilitado."
            )
        impedir_edicion_durante_recuperacion(conn, id_usuario)
        membresia = _membresia(usuario.id_usuario)
        if (
            membresia is None
            or membresia.status != "active"
            or slug_rol("CAJERO") not in _slugs(membresia)
        ):
            raise problema(
                403, "SIN_PERMISO", "Su usuario no tiene el rol de cajero vigente."
            )
        yield


def _revocar_sesiones(id_workos: str) -> None:
    """Cierra las sesiones activas del usuario y las rechaza desde ya en todas las
    instancias: un bloqueo o un cambio de rol no espera a que venza el access token.
    La revocación se guarda antes de cerrar en WorkOS; si la base falla, la operación
    falla y puede repetirse, porque las sesiones siguen activas.
    """
    with _workos("revoke_session"):
        gestion = get_workos().user_management
        activas = [
            sesion.id
            for sesion in gestion.list_sessions(user_id=id_workos)
            if sesion.status == "active"
            and sesion.organization_id == get_organizacion_id()
        ]
        if not activas:
            return
        try:
            with get_engine("seguridad").begin() as conn:
                for sid in activas:
                    repository.invalidar_sesion(
                        conn, hashlib.sha256(sid.encode()).digest(), "Administrador"
                    )
        except SQLAlchemyError as exc:
            logger.warning(
                "auth: no se pudo persistir la revocación tipo=%s", type(exc).__name__
            )
            raise problema(
                503, "AUTENTICACION_NO_DISPONIBLE", "No se pudo cerrar la sesión."
            ) from None
        for sid in activas:
            gestion.revoke_session(session_id=sid)
            revocar_sesion_local(sid)


def _sesiones_abiertas_usuario(
    conn: Connection, id_usuario: int, organizacion: str
) -> Iterator[Any]:
    sujeto = _cargar(conn, id_usuario)["KeyUsuario"]
    if sujeto:
        for sesion in get_workos().user_management.list_sessions(user_id=sujeto):
            if (
                sesion.organization_id == organizacion
                and _abierta(sesion)
                and not sesion_invalidada(sesion.id, conexion=conn)
            ):
                yield sesion


def listar_sesiones_usuario(
    id_usuario: int, admin: Usuario
) -> list[SesionAdministrativa]:
    if not admin.id_organizacion:
        raise problema(403, "SIN_ORGANIZACION", "No hay una organización activa.")
    with _workos("listar_sesiones_usuario"), get_engine("seguridad").connect() as conn:
        return [
            SesionAdministrativa(
                huella=hashlib.sha256(sesion.id.encode()).hexdigest(),
                inicio_utc=sesion.created_at,
                expira_utc=sesion.expires_at,
            )
            for sesion in _sesiones_abiertas_usuario(
                conn, id_usuario, admin.id_organizacion
            )
        ]


def cerrar_sesiones_usuario(
    id_usuario: int, admin: Usuario, actor: int, ip: str, *, huella: str | None = None
) -> None:
    """Invalida solo sesiones de la organización autenticada, con auditoría durable."""
    if not admin.id_organizacion:
        raise problema(403, "SIN_ORGANIZACION", "No hay una organización activa.")
    with _workos("cerrar_sesiones_usuario"):
        with get_engine("seguridad").begin() as conn:
            if not repository.bloquear_ingreso(conn, id_usuario):
                raise problema(409, "USUARIO_OCUPADO", "Hay un ingreso en curso.")
            sesiones = [
                sesion.id
                for sesion in _sesiones_abiertas_usuario(
                    conn, id_usuario, admin.id_organizacion
                )
                if huella is None
                or hashlib.sha256(sesion.id.encode()).hexdigest() == huella
            ]
            if huella is not None and not sesiones:
                raise problema(
                    404, "SESION_NO_ENCONTRADA", "La sesión ya no está abierta."
                )
            for sid in sesiones:
                repository.invalidar_sesion(
                    conn, hashlib.sha256(sid.encode()).digest(), "Administrador"
                )
                audit.registrar_en_transaccion(
                    conn,
                    audit.EventoAuditoria(
                        accion="SEG_SESION_CERRADA",
                        tabla=_TABLA_USUARIOS,
                        id_registro=str(id_usuario),
                        resultado="Exitoso",
                        usuario=actor,
                        ip=ip,
                        descripcion="Sesión cerrada por Administrador.",
                        sujeto=admin.id_usuario,
                        sesion=admin.id_sesion,
                    ),
                )
        for sid in sesiones:
            revocar_sesion_local(sid)
            _descartar(sid)


def _serializar_cambios_administrativos(conn: Connection) -> None:
    if not repository.bloquear_cambios_administrativos(conn):
        raise problema(
            409,
            "USUARIOS_OCUPADOS",
            "Hay otro cambio de acceso en curso. Intente nuevamente.",
        )


def impedir_edicion_durante_recuperacion(
    conn: Connection,
    usuario: int,
    *,
    solo_baja: bool = False,
    quita_roles: bool = False,
) -> None:
    """solo_baja: quitar el acceso nunca espera por una solicitud de roles.
    quita_roles: retirar roles no espera por una de Administrador, que al reintentarse
    se cierra sin efecto; una de otros roles sí."""
    if get_settings().e104_recuperar_correo and repository.sincronizacion_pendiente(
        conn, usuario
    ):
        raise problema(
            409,
            "USUARIO_EN_CONCILIACION",
            "El usuario tiene una sincronización pendiente.",
        )
    if (
        not solo_baja
        and not organizacion_sin_configurar()
        and repository.cambio_roles_en_recuperacion(
            conn, usuario, get_organizacion_id(), quita_roles
        )
    ):
        raise problema(
            409,
            "USUARIO_EN_CONCILIACION",
            "Hay un cambio de roles aprobado en recuperación.",
        )


def impedir_solicitud_duplicada(conn: Connection, tipo: str, objetivo: str) -> None:
    """Roles y altas se piden por el directorio o por su operación propia, no por ambas."""
    if repository.solicitud_pendiente(conn, get_organizacion_id(), tipo, objetivo):
        raise problema(
            409,
            "SOLICITUD_YA_PENDIENTE",
            "Ya existe una solicitud en curso para ese objetivo.",
        )


def tiene_administrador(fila: repository.Fila, key: str | None) -> bool:
    """En la copia local o en la membresía del proveedor."""
    if "ADMIN" in _roles(fila):
        return True
    membresia = _membresia(key) if key else None
    return membresia is not None and _SLUG_ADMIN in _slugs(membresia)


def _validar_ultimo_admin(conn: Connection, fila: repository.Fila) -> None:
    """Cuenta como ADMIN real: Activo, vinculado y con membresía activa org-admin."""
    if fila["Estado"] != "Activo" or not fila["KeyUsuario"]:
        return
    with _workos("list_organization_memberships"):
        ids = {
            m.user_id
            for m in get_workos().user_management.list_organization_memberships(
                organization_id=get_organizacion_id(), statuses=["active"]
            )
            if _SLUG_ADMIN in _slugs(m)
        }
    if fila["KeyUsuario"] not in ids:
        return
    otros = sorted(ids - {fila["KeyUsuario"]})
    if repository.contar_activos_vinculados(conn, otros, fila["UsuarioID"]) == 0:
        raise problema(
            409, "ULTIMO_ADMIN", "No se puede quitar el último administrador activo."
        )


def _estado_invitacion(email: str) -> EstadoInvitacion | None:
    """Estado de la última invitación. Si WorkOS no responde, el detalle sale igual."""
    try:
        with _workos("list_invitations"):
            invitaciones = get_workos().user_management.list_invitations(
                email=email, organization_id=get_organizacion_id()
            )
            ultima = next(iter(invitaciones), None)
    except HTTPException:
        return None
    if ultima is None or ultima.state not in _ESTADOS_INVITACION:
        return None
    return ultima.state  # type: ignore[return-value]


# --- AUT-05 ------------------------------------------------------------------------


def orden_listado(sort: str | None, *, incluir_correo: bool = True) -> str:
    orden = sort or _ORDEN_POR_DEFECTO
    if orden not in _ORDENES or (not incluir_correo and orden.startswith("email,")):
        raise problema(400, "SORT_INVALIDO", "El ordenamiento solicitado no es válido.")
    return orden


def listar_usuarios(
    conn: Connection,
    *,
    q: str | None,
    estado: str | None,
    id_agencia: str | None,
    rol: str | None,
    vinculado: bool | None,
    page: int,
    page_size: int,
    sort: str | None,
    id_usuario: int | None = None,
    nombre: str | None = None,
    incluir_correo: bool = True,
) -> PageUsuario:
    filas, total = repository.listar_usuarios(
        conn,
        q=q.strip() if q else None,
        estado=estado,
        agencia_id=int(id_agencia) if id_agencia else None,
        rol=rol,
        vinculado=vinculado,
        orden=orden_listado(sort, incluir_correo=incluir_correo),
        page=page,
        page_size=page_size,
        id_usuario=id_usuario,
        nombre=nombre.strip() if nombre else None,
        incluir_correo=incluir_correo,
    )
    return PageUsuario(
        items=[_resumen(f) for f in filas], page=page, page_size=page_size, total=total
    )


# --- AUT-06 ------------------------------------------------------------------------


def crear_usuario(
    conn: Connection,
    conn_coop: Connection,
    datos: UsuarioCreate,
    usuario: Usuario,
    ip: str,
) -> UsuarioDetalle:
    """Inserta el usuario (sin KeyUsuario) e invita a EnquoCoop con su rol.

    WorkOS falla → se revierte (503). Falla el commit después de invitar → se revoca
    la invitación.
    """
    asignadas = (
        datos.id_agencias if datos.id_agencias is not None else [datos.id_agencia]
    )
    bloquear_corte_caja(conn_coop)
    _validar_cambio_directo_roles(
        politica_roles.para_operaciones(), usuario.roles, (), (datos.rol,)
    )
    multiagencia.validar_matriz((datos.rol,), asignadas, datos.id_agencia)
    for id_agencia in asignadas:
        _validar_agencia(conn_coop, id_agencia)
    with auditar(
        "CREAR", _TABLA_USUARIOS, usuario, ip, f"AUT-06 rol={datos.rol}"
    ) as registro:
        invitacion: Invitation | None = None
        try:
            with conn.begin():
                comprobar_alta_disponible(conn, datos)
                id_nuevo = insertar_alta(conn, datos, usuario)
                registro.id_registro = str(id_nuevo)
                invitacion = _invitar(datos.email, datos.rol, usuario)
        except SQLAlchemyError as exc:
            if invitacion is not None:
                id_invitacion = invitacion.id
                _deshacer([lambda: _revocar_invitacion(id_invitacion)])
            if isinstance(exc, IntegrityError):
                raise _duplicado() from None
            raise
        return _detalle(conn, _cargar(conn, id_nuevo), estado_invitacion="pending")


def comprobar_alta_disponible(conn: Connection, datos: UsuarioCreate) -> None:
    if repository.existe_duplicado(
        conn, username=datos.username, email=datos.email, cedula=datos.cedula
    ):
        raise _duplicado()


def insertar_alta(
    conn: Connection,
    datos: UsuarioCreate,
    actor: Usuario,
    *,
    autoasignado: bool = False,
) -> int:
    """`autoasignado`: el autor de las asignaciones es el propio usuario nuevo (primer
    administrador de una entidad, sin nadie más en ella)."""
    if segregacion.activa() and datos.rol != "ADMIN":
        _serializar_cambios_administrativos(conn)
        segregacion.validar_asignacion(conn, (datos.rol,))
    id_nuevo = repository.insertar_usuario(
        conn,
        username=datos.username,
        nombres=datos.nombres,
        apellidos=datos.apellidos,
        email=datos.email,
        cedula=datos.cedula,
        agencia_id=int(datos.id_agencia),
        rol=datos.rol,
    )
    asignadas = (
        datos.id_agencias if datos.id_agencias is not None else [datos.id_agencia]
    )
    if autoasignado:
        actor = replace(
            actor,
            id_interno=id_nuevo,
            cargar_interno=None,
            id_agencia=None,
            cargar_agencia=None,
        )
    multiagencia.inicializar(conn, id_nuevo, asignadas, datos.id_agencia, actor)
    return id_nuevo


# --- AUT-07 ------------------------------------------------------------------------


def obtener_usuario(conn: Connection, id_usuario: int) -> UsuarioDetalle:
    fila = _cargar(conn, id_usuario)
    estado = None if fila["KeyUsuario"] else _estado_invitacion(fila["Email"])
    return _detalle(conn, fila, estado_invitacion=estado)


# --- AUT-08 ------------------------------------------------------------------------


def _sincronizar_vinculado(
    key: str,
    fila: repository.Fila,
    nuevo_estado: str | None,
    nuevo_email: str | None,
    cambios: UsuarioUpdate,
    deshacer: Deshacer,
) -> None:
    """Usuario de WorkOS miembro de EnquoCoop: se cambia el usuario y la membresía."""
    gestion = get_workos().user_management
    if nuevo_email or cambios.nombres or cambios.apellidos:
        with _mutacion_compensable(
            "update_user",
            deshacer,
            lambda: gestion.update_user(
                user_id=key,
                email=fila["Email"] if nuevo_email else None,
                first_name=fila["Nombres"] if cambios.nombres else None,
                last_name=fila["Apellidos"] if cambios.apellidos else None,
            ),
        ):
            gestion.update_user(
                user_id=key,
                email=nuevo_email,
                first_name=cambios.nombres,
                last_name=cambios.apellidos,
            )
    if nuevo_estado is None:
        return
    membresia = _membresia(key)
    if membresia is None:
        return
    id_membresia = membresia.id
    if nuevo_estado == "Activo" and membresia.status != "active":
        with _workos("reactivate_organization_membership"):
            gestion.reactivate_organization_membership(id_membresia)
        deshacer.append(
            lambda: gestion.deactivate_organization_membership(id_membresia)
        )
    elif nuevo_estado != "Activo" and membresia.status == "active":
        # Antes de desactivar: WorkOS cierra las sesiones al hacerlo y ya no
        # habría qué guardar
        _revocar_sesiones(key)
        with _workos("deactivate_organization_membership"):
            gestion.deactivate_organization_membership(id_membresia)
        deshacer.append(
            lambda: gestion.reactivate_organization_membership(id_membresia)
        )


def _sincronizar_pendiente(
    fila: repository.Fila,
    nuevo_estado: str | None,
    nuevo_email: str | None,
    usuario: Usuario,
    deshacer: Deshacer,
) -> None:
    """Sin usuario en WorkOS, lo único que hay es la invitación: se revoca y, si el
    usuario queda Activo, se envía otra (al email nuevo, si cambió).
    """
    if not nuevo_estado and not nuevo_email:
        return
    _revocar_invitacion_pendiente(fila, usuario, deshacer)
    rol = _rol(fila)
    if (nuevo_estado or fila["Estado"]) == "Activo" and rol is not None:
        nueva = _invitar(nuevo_email or fila["Email"], rol, usuario)
        id_nueva = nueva.id
        deshacer.append(lambda: _revocar_invitacion(id_nueva))


def actualizar_usuario(
    conn: Connection,
    conn_coop: Connection,
    id_usuario: int,
    cambios: UsuarioUpdate,
    usuario: Usuario,
    id_admin: int,
    ip: str,
) -> UsuarioDetalle:
    from app.modules.auth import recuperacion_correo

    campos = ",".join(sorted(cambios.model_dump(exclude_none=True)))
    autogestion = id_usuario == id_admin and (
        cambios.estado is not None or cambios.id_agencia is not None
    )
    with auditar(
        "SEG_AUTOGESTION_INTENTO" if autogestion else "ACTUALIZAR",
        _TABLA_USUARIOS,
        usuario,
        ip,
        f"AUT-08 campos={campos}",
        str(id_usuario),
    ):
        if autogestion:
            raise problema(
                403,
                "AUTOGESTION_NO_PERMITIDA",
                "No puede cambiar su propia agencia ni su estado.",
            )
        deshacer: Deshacer = []
        try:
            with conn.begin():
                bloquear_corte_caja(conn_coop)
                if cambios.estado is not None or get_settings().e104_recuperar_correo:
                    _serializar_cambios_administrativos(conn)
                fila = _cargar(conn, id_usuario, bloquear=True)
                impedir_edicion_durante_recuperacion(
                    conn,
                    id_usuario,
                    solo_baja=cambios.estado in ("Inactivo", "Bloqueado")
                    and all(
                        valor is None
                        for valor in (
                            cambios.email,
                            cambios.nombres,
                            cambios.apellidos,
                            cambios.id_agencia,
                        )
                    ),
                )
                nuevo_estado = (
                    cambios.estado if cambios.estado != fila["Estado"] else None
                )
                if (
                    cambios.estado == "Activo"
                    and fila.get("BajaPersonalUTC") is not None
                ):
                    raise problema(
                        409,
                        "BAJA_PERSONAL_REGISTRADA",
                        "La baja laboral impide la reactivación administrativa.",
                    )
                if fila["Estado"] == "Invitado" and nuevo_estado == "Activo":
                    raise problema(
                        409,
                        "INVITACION_PENDIENTE",
                        "El usuario invitado se activa al completar su primer ingreso.",
                    )
                nuevo_email = (
                    cambios.email
                    if cambios.email and cambios.email != fila["Email"].lower()
                    else None
                )
                exigir(
                    {
                        "email": nuevo_email,
                        "nombres": cambios.nombres
                        if cambios.nombres != fila["Nombres"]
                        else None,
                        "apellidos": cambios.apellidos
                        if cambios.apellidos != fila["Apellidos"]
                        else None,
                    },
                    email=DE_CORREO,
                    nombres=DE_NOMBRE,
                    apellidos=DE_NOMBRE,
                )
                if nuevo_email or nuevo_estado:
                    impedir_cambio_de_administrador(id_usuario, id_admin)
                agencia = (
                    cambios.id_agencia
                    if cambios.id_agencia != codigo_agencia(fila["AgenciaID"])
                    else None
                )

                if nuevo_estado and nuevo_estado != "Activo":
                    _validar_ultimo_admin(conn, fila)
                if nuevo_email and repository.existe_duplicado(
                    conn,
                    username=None,
                    email=nuevo_email,
                    cedula=None,
                    excluir_id=id_usuario,
                ):
                    raise _duplicado()
                if agencia:
                    from app.modules.caja import repository as caja_repo

                    if caja_repo.jornada_abierta_de_usuario(
                        conn_coop, id_usuario, bloquear=False
                    ):
                        raise problema(
                            409,
                            "USUARIO_CON_JORNADA_ABIERTA",
                            "Cierre la jornada antes de cambiar la agencia.",
                        )
                    _validar_agencia(conn_coop, agencia)
                    multiagencia.sincronizar_traslado(
                        conn,
                        id_usuario,
                        codigo_agencia(fila["AgenciaID"]),
                        agencia,
                        usuario,
                    )
                key = fila["KeyUsuario"]
                if not key and (
                    nuevo_estado or nuevo_email or cambios.nombres or cambios.apellidos
                ):
                    key = _resolver_sin_vinculo(conn, fila)
                # Administrador no pasa a otro correo ni vuelve por una sola persona:
                # se quita, se hace el cambio y se solicita de nuevo
                if (
                    nuevo_email
                    and id_usuario != id_admin
                    and tiene_administrador(fila, key)
                ):
                    raise problema(
                        409,
                        "CORREO_DE_ADMINISTRADOR",
                        "Quite el rol Administrador, cambie el correo y solicítelo de nuevo.",
                    )
                if nuevo_estado == "Activo" and tiene_administrador(fila, key):
                    raise problema(
                        409,
                        "REACTIVACION_DE_ADMINISTRADOR",
                        "Quite el rol Administrador, reactive al usuario y solicítelo de nuevo.",
                    )

                diario = None
                if nuevo_email and get_settings().e104_recuperar_correo:
                    if key and not fila["KeyUsuario"]:
                        raise problema(
                            409,
                            "USUARIO_PENDIENTE_DE_VINCULO",
                            "Confirme primero el vínculo institucional.",
                        )
                    if key:
                        if (
                            nuevo_estado
                            or agencia
                            or cambios.nombres
                            or cambios.apellidos
                        ):
                            raise problema(
                                422,
                                "CORREO_REQUIERE_CAMBIO_SEPARADO",
                                "Envíe el correo en una solicitud separada.",
                            )
                        diario = recuperacion_correo.registrar(
                            conn.engine, id_usuario, key
                        )
                if (
                    not key
                    and (nuevo_estado or nuevo_email)
                    and get_settings().e104_recuperar_correo
                ):
                    previa = _invitacion_pendiente(fila["Email"])
                    diario = recuperacion_correo.registrar(
                        conn.engine,
                        id_usuario,
                        previa.id if previa else "",
                        "Invitar",
                        correo_alterno=nuevo_email,
                    )

                from app.modules.auth import acceso_personal

                repository.actualizar_usuario(
                    conn,
                    id_usuario,
                    nombres=cambios.nombres,
                    apellidos=cambios.apellidos,
                    email=nuevo_email,
                    estado=nuevo_estado,
                    agencia_id=int(agencia) if agencia else None,
                )
                if nuevo_estado:
                    if fila["Estado"] == "Bloqueado":
                        repository.cerrar_bloqueos(conn, id_usuario, id_admin)
                    if nuevo_estado == "Bloqueado":
                        repository.abrir_bloqueo(
                            conn,
                            id_usuario,
                            motivo=cambios.motivo or "",
                            observaciones=cambios.observaciones,
                            bloqueado_por=id_admin,
                        )
                if key:
                    _sincronizar_vinculado(
                        key,
                        fila,
                        nuevo_estado,
                        nuevo_email,
                        cambios,
                        [] if diario is not None else deshacer,
                    )
                    if diario is not None and nuevo_email:
                        recuperacion_correo.confirmar(key, nuevo_email)
                        recuperacion_correo.completar(conn, diario)
                else:
                    _sincronizar_pendiente(
                        fila,
                        nuevo_estado,
                        nuevo_email,
                        usuario,
                        [] if diario is not None else deshacer,
                    )
                    if diario is not None:
                        recuperacion_correo.completar(conn, diario)
                # Después de sincronizar: _revocar_sesiones guarda las mismas huellas
                # por otra conexión y esperaría para siempre a esta transacción.
                acceso_personal.evento(
                    conn,
                    id_usuario,
                    nuevo_estado or "Datos",
                    nuevo_estado in ("Bloqueado", "Inactivo"),
                )
        except IntegrityError:
            _deshacer(deshacer)
            raise _duplicado() from None
        except Exception:
            _deshacer(deshacer)
            raise
        acceso_personal.despachar()
        return _detalle(conn, _cargar(conn, id_usuario))


# --- AUT-09 ------------------------------------------------------------------------


class _RolesWorkOS(TypedDict, total=False):
    role_slug: str
    role_slugs: list[str]


def _parametros_roles_workos(slugs: list[str]) -> _RolesWorkOS:
    if len(slugs) == 1:
        return {"role_slug": slugs[0]}
    return {"role_slugs": slugs}


def _aplicar_rol_en_workos(
    fila: repository.Fila,
    key: str | None,
    roles: tuple[str, ...],
    usuario: Usuario,
    deshacer: Deshacer,
) -> None:
    gestion = get_workos().user_management
    seleccion = _parametros_roles_workos([slug_rol(rol) for rol in roles])
    if key:
        membresia = _membresia(key)
        if membresia is None:
            with _workos("create_organization_membership"):
                creada = gestion.create_organization_membership(
                    user_id=key,
                    organization_id=get_organizacion_id(),
                    **seleccion,
                )
            deshacer.append(lambda: gestion.delete_organization_membership(creada.id))
            return
        id_membresia = membresia.id
        restaurar = _parametros_roles_workos(sorted(_slugs(membresia)))
        with _mutacion_compensable(
            "update_organization_membership",
            deshacer,
            lambda: gestion.update_organization_membership(
                organization_membership_id=id_membresia, **restaurar
            ),
        ):
            gestion.update_organization_membership(
                organization_membership_id=id_membresia, **seleccion
            )
    elif fila["Estado"] in ("Activo", "Invitado"):
        # Sin usuario en WorkOS: la invitación lleva el rol, así que se reemplaza
        _revocar_invitacion_pendiente(fila, usuario, deshacer)
        nueva = _invitar(fila["Email"], roles[0], usuario)
        id_nueva = nueva.id
        deshacer.append(lambda: _revocar_invitacion(id_nueva))


def _validar_cambio_directo_roles(
    politica: politica_roles.PoliticaRoles | None,
    actor: tuple[str, ...],
    actuales: tuple[str, ...],
    nuevos: tuple[str, ...],
) -> None:
    # Primero la política: sus niveles e incompatibilidades rechazan sin solicitud
    requiere = politica is not None and politica.requiere_aprobacion(
        actor, actuales, nuevos
    )
    otorga_admin = "ADMIN" in nuevos and "ADMIN" not in actuales
    if not (requiere or otorga_admin):
        return
    error = AdministradorRequiereAprobacion if otorga_admin else HTTPException
    raise error(
        status_code=409,
        detail={
            "code": "APROBACION_REQUERIDA",
            "message": "El cambio requiere aprobación de otra persona.",
        },
    )


class AdministradorRequiereAprobacion(HTTPException):
    """El cambio otorga Administrador: solo lo aplica la cola de aprobaciones."""


class CambioPorDirectorio(HTTPException):
    """Cambio de roles válido que solo aplica el directorio, tras su aprobación."""


def _exigir_administrador_en_proveedor(
    key: str | None, nuevos: tuple[str, ...]
) -> None:
    """La copia local no basta: conservar Administrador no lo otorga a una membresía
    que no lo tiene."""
    if key and "ADMIN" in nuevos:
        membresia = _membresia(key)
        if membresia is None or _SLUG_ADMIN not in _slugs(membresia):
            raise problema(
                409,
                "ROLES_DESINCRONIZADOS",
                "La membresía no tiene el rol Administrador. Quítelo y solicítelo de nuevo.",
            )


def cambiar_rol(
    conn: Connection,
    conn_coop: Connection,
    id_usuario: int,
    datos: RolUpdate,
    usuario: Usuario,
    id_admin: int,
    ip: str,
) -> UsuarioDetalle:
    """Valida el conjunto pedido. Nunca escribe roles: todo cambio termina en una
    excepción que indica qué solicitud de aprobación corresponde. Sin cambios,
    devuelve el detalle."""
    nuevos = normalizar_roles(datos.roles, datos.rol)
    with auditar(
        "SEG_AUTOGESTION_INTENTO" if id_usuario == id_admin else "CAMBIAR_ROL",
        _TABLA_USUARIOS,
        usuario,
        ip,
        f"AUT-09 roles={','.join(nuevos)}",
        str(id_usuario),
    ):
        if id_usuario == id_admin:
            raise problema(
                403, "AUTOGESTION_NO_PERMITIDA", "No puede cambiar su propio rol."
            )
        with conn.begin():
            bloquear_corte_caja(conn_coop)
            _serializar_cambios_administrativos(conn)
            fila = _cargar(conn, id_usuario, bloquear=True)
            actuales = _roles(fila)
            impedir_edicion_durante_recuperacion(
                conn, id_usuario, quita_roles=set(nuevos) < set(actuales)
            )
            if len(actuales) > 1 and datos.roles is None:
                raise problema(
                    409,
                    "USUARIO_CON_MULTIPLES_ROLES",
                    "La edición de un solo rol no puede reemplazar varios roles asignados.",
                )
            hay_cambios = set(actuales) != set(nuevos)
            if not hay_cambios and fila["KeyUsuario"]:
                membresia = _membresia(fila["KeyUsuario"])
                if membresia is None or _slugs(membresia) != {
                    slug_rol(rol) for rol in nuevos
                }:
                    raise problema(
                        409,
                        "ROLES_DESINCRONIZADOS",
                        "Los roles de WorkOS difieren del registro local. Revise los accesos antes de guardar.",
                    )
            if hay_cambios:
                from app.modules.caja import repository as caja_repo

                if caja_repo.jornada_abierta_de_usuario(
                    conn_coop, id_usuario, bloquear=False
                ):
                    raise problema(
                        409,
                        "CAJERO_CON_JORNADA_ABIERTA",
                        "Cierre la jornada antes de cambiar el rol.",
                    )
                if "ADMIN" not in nuevos:
                    _validar_ultimo_admin(conn, fila)
                politica = politica_roles.para_operaciones()
                _validar_cambio_directo_roles(politica, usuario.roles, actuales, nuevos)
                segregacion.validar_asignacion(conn, nuevos)
                key = fila["KeyUsuario"] or _resolver_sin_vinculo(conn, fila)
                if len(nuevos) > 1 and not key:
                    raise problema(
                        409,
                        "USUARIO_PENDIENTE_DE_VINCULO",
                        "El usuario debe aceptar su invitación antes de recibir varios roles.",
                    )
                _exigir_administrador_en_proveedor(key, nuevos)
                ids = agencias_repo.asignaciones(conn, id_usuario)
                multiagencia.validar_matriz(
                    nuevos, ids, codigo_agencia(fila["AgenciaID"])
                )
                raise CambioPorDirectorio(
                    status_code=409,
                    detail={
                        "code": "APROBACION_REQUERIDA",
                        "message": "El cambio requiere aprobación de otra persona.",
                    },
                )
        return _detalle(conn, _cargar(conn, id_usuario))
