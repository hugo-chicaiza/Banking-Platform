"""AUT-01..04 y core/security.py (patrón BFF) sin red: WorkOS simulado."""

import base64
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt as pyjwt
import pytest
from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient
from jwt.exceptions import PyJWKClientConnectionError
from workos.exceptions import AuthenticationException
from workos.types.user_management import User
from workos.types.user_management.session import (
    AuthenticateWithSessionCookieErrorResponse,
    AuthenticateWithSessionCookieFailureReason,
    AuthenticateWithSessionCookieSuccessResponse,
    RefreshWithSessionCookieErrorResponse,
    RefreshWithSessionCookieSuccessResponse,
)

from app.core.api.errors import ProblemDetailsRoute
from app.core.config.settings import get_settings
from app.core.security import auth as security
from app.core.security import modulos
from app.core.security.auth import (
    COOKIE_CIERRE,
    COOKIE_SESION,
    require_permiso,
    require_roles,
)
from app.integrations import workos_client
from app.main import app
from app.modules.auth import service
from app.modules.auth.acceso_personal import registrar_ingreso as registrar_ingreso_real
from app.modules.auth.router import COOKIE_STATE
from tests.niveles_credito import fijar

BASE = "/api/v1/auth"
FRONT = "http://localhost:5173"
CALLBACK = f"{FRONT}/api/v1/auth/callback"
AUTHORIZE = "https://api.workos.com/user_management/authorize"


def _usuario(**cambios: Any) -> User:
    datos: dict[str, Any] = {
        "object": "user",
        "id": "user_1",
        "email": "maria.lopez@correo.ec",
        "first_name": "María",
        "last_name": "López",
        "email_verified": True,
        "created_at": "2026-11-01T00:00:00Z",
        "updated_at": "2026-11-01T00:00:00Z",
        "metadata": {"idAgencia": "001"},
    }
    return User(**{**datos, **cambios})


class _Sesion:
    """Imita workos.session.Session sobre el registro de sesiones del falso."""

    def __init__(self, workos: "_UserManagement", sellada: str) -> None:
        self._workos = workos
        self._sellada = sellada

    def _claims(self) -> dict[str, Any]:
        return {
            "session_id": self._workos.sids.get(self._sellada, "session_1"),
            "organization_id": "org_1",
            "role": self._workos.roles[0] if self._workos.roles else None,
            "roles": self._workos.roles,
            "permissions": self._workos.permisos,
            # Como en WorkOS real: la copia del usuario en la cookie no trae metadatos
            "user": self._workos.usuario.model_copy(update={"metadata": {}}),
        }

    def authenticate(self) -> Any:
        if self._workos.error_jwks:
            raise self._workos.error_jwks
        estado = self._workos.sesiones.get(self._sellada)
        if estado == "vigente":
            return AuthenticateWithSessionCookieSuccessResponse(
                authenticated=True, **self._claims()
            )
        motivo = (
            AuthenticateWithSessionCookieFailureReason.INVALID_JWT
            # "usada": la cookie se descifra igual y su access token sigue vencido;
            # lo que ya no sirve es su refresh token
            if estado in ("vencida", "usada")
            else AuthenticateWithSessionCookieFailureReason.INVALID_SESSION_COOKIE
        )
        return AuthenticateWithSessionCookieErrorResponse(
            authenticated=False, reason=motivo
        )

    def refresh(self) -> Any:
        self._workos.renovaciones += 1
        if self._workos.sesiones.get(self._sellada) not in ("vigente", "vencida"):
            return RefreshWithSessionCookieErrorResponse(
                authenticated=False, reason="invalid_grant"
            )
        # El refresh token es de un solo uso
        self._workos.sesiones[self._sellada] = "usada"
        nueva = f"sellada-renovada-{self._workos.renovaciones}"
        self._workos.sesiones[nueva] = "vigente"
        return RefreshWithSessionCookieSuccessResponse(
            authenticated=True, sealed_session=nueva, **self._claims()
        )


class _UserManagement:
    """Imita los métodos de workos.user_management que usa el backend."""

    def __init__(self) -> None:
        from app.modules.auth.personal import verificar

        self.verificar_personal = verificar
        self.usuario = _usuario()
        self.roles: list[str] = ["org-cajero"]
        self.permisos: list[str] = ["caja:operar"]
        self.sesiones: dict[str, str] = {
            "sellada-vigente": "vigente",
            "sellada-vencida": "vencida",
        }
        # sid de cada cookie; sin entrada aquí, session_1
        self.sids: dict[str, str] = {}
        self.error: Exception | None = None
        self.error_jwks: Exception | None = None
        self.renovaciones = 0
        # Vínculos guardados en la base (KeyUsuario): AgenciaID y UsuarioID
        self.agencias: dict[str, str] = {"user_1": "001"}
        # user_1 es un usuario interno Activo; sin entrada aquí, no registrado
        self.internos: dict[str, int] = {"user_1": 1}
        self.consultas_base = 0
        self.roles_registrados: dict[str, str | None] = {}
        self.llamadas: list[tuple[str, dict[str, Any]]] = []
        # Sesiones del usuario en WorkOS (list_sessions); session_1 es la del login
        self.sesiones_usuario = [
            SimpleNamespace(id="session_1", status="active", organization_id="org_1")
        ]
        self.error_sesiones: Exception | None = None
        # Cookie que entrega authenticate_with_code (una real con _sellar si el test
        # necesita leer su sid)
        self.sellada_login: str | None = None

    def get_authorization_url(self, **kwargs: Any) -> str:
        self.llamadas.append(("authorize", kwargs))
        return f"{AUTHORIZE}?state={kwargs['state']}"

    def authenticate_with_code(self, **kwargs: Any) -> SimpleNamespace:
        self.llamadas.append(("code", kwargs))
        if self.error:
            raise self.error
        sellada = self.sellada_login or "sellada-nueva"
        self.sesiones[sellada] = "vigente"
        return SimpleNamespace(sealed_session=sellada, user=self.usuario)

    def load_sealed_session(self, *, sealed_session: str, cookie_password: str):
        clave = get_settings().workos_cookie_password.get_secret_value()
        assert cookie_password == clave
        return _Sesion(self, sealed_session)

    def list_sessions(self, *, user_id: str) -> list[Any]:
        self.llamadas.append(("list_sessions", {"user_id": user_id}))
        if self.error_sesiones:
            raise self.error_sesiones
        return list(self.sesiones_usuario)

    def revoke_session(self, *, session_id: str) -> None:
        self.llamadas.append(("revoke_session", {"session_id": session_id}))

    def get_logout_url(self, session_id: str, return_to: str) -> str:
        self.llamadas.append(("logout", {"session_id": session_id}))
        return (
            "https://api.workos.com/logout"
            f"?session_id={session_id}&return_to={return_to}"
        )


@pytest.fixture(autouse=True)
def _configuracion(monkeypatch):
    monkeypatch.setenv("WORKOS_COOKIE_PASSWORD", Fernet.generate_key().decode())
    monkeypatch.setenv("WORKOS_REDIRECT_URI", CALLBACK)
    monkeypatch.setenv("FRONTEND_URL", FRONT + "/")
    monkeypatch.setenv("WORKOS_ORGANIZATION_ID", "org_1")
    get_settings.cache_clear()
    workos_client.get_cookie_password.cache_clear()
    security._renovaciones.clear()
    security._revocadas.clear()
    yield
    get_settings.cache_clear()
    workos_client.get_cookie_password.cache_clear()
    security._revocadas.clear()


@pytest.fixture()
def workos(monkeypatch) -> _UserManagement:
    falso = _UserManagement()
    monkeypatch.setattr("app.modules.auth.personal.verificar", lambda *_: True)
    monkeypatch.setattr(
        "app.modules.auth.acceso_personal.registrar_ingreso", lambda *_: True
    )
    cliente = SimpleNamespace(user_management=falso)
    monkeypatch.setattr(security, "get_workos", lambda: cliente)
    monkeypatch.setattr(service, "get_workos", lambda: cliente)
    monkeypatch.setattr(service, "_vincular", lambda *args: None)
    monkeypatch.setattr(service, "_nombre_agencia", lambda agencia: None)
    monkeypatch.setattr(service, "_ultima_conexion", lambda usuario: None)
    monkeypatch.setattr(security, "sesion_invalidada", lambda sid: False)
    monkeypatch.setattr(security, "_recordar_cierre", lambda _sid: None)
    monkeypatch.setattr(
        "app.modules.auth.sesiones.comprobar_actividad", lambda sid: None
    )
    monkeypatch.setattr(service, "sesion_invalidada", lambda sid, **_: False)
    from contextlib import nullcontext

    monkeypatch.setattr(
        service,
        "get_engine",
        lambda _base: SimpleNamespace(begin=lambda: nullcontext()),
    )
    monkeypatch.setattr(service.repository, "bloquear_ingreso", lambda *_: True)
    monkeypatch.setattr(service.repository, "invalidar_sesion", lambda *_: None)
    monkeypatch.setattr(
        "app.modules.auth.acceso_personal.encolar_cierre", lambda *_: True
    )

    def registrar(_conn, evento):
        service.audit.registrar(evento)

    monkeypatch.setattr(service.audit, "registrar_en_transaccion", registrar)

    def agencia(id_workos: str) -> str | None:
        falso.consultas_base += 1
        return falso.agencias.get(id_workos)

    def interno(
        id_workos: str, roles: str | None, *, sid: str | None = None
    ) -> int | None:
        falso.consultas_base += 1
        falso.roles_registrados[id_workos] = roles
        return falso.internos.get(id_workos)

    monkeypatch.setattr(security, "_agencia_db", agencia)
    monkeypatch.setattr(
        security, "_agencia_operativa_db", lambda llave, sid, roles: agencia(llave)
    )
    monkeypatch.setattr(
        security,
        "_agencias_permitidas_db",
        lambda llave, roles: (
            (falso.agencias[llave],) if llave in falso.agencias else ()
        ),
    )
    monkeypatch.setattr(security, "_id_interno_db", interno)
    return falso


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False, follow_redirects=False)


def _ruta(destino: str) -> str:
    """Decodifica la ruta guardada en la cookie de state (base64 sin relleno)."""
    return base64.urlsafe_b64decode(destino + "=" * (-len(destino) % 4)).decode()


def _cookies(response: httpx.Response) -> dict[str, str]:
    """Set-Cookie de la respuesta, por nombre."""
    return {
        valor.split("=", 1)[0]: valor
        for valor in response.headers.get_list("set-cookie")
    }


def _con_sesion(sellada: str = "sellada-vigente", **extra: str) -> dict[str, str]:
    return {"Cookie": f"{COOKIE_SESION}={sellada}", **extra}


def _sellar(
    workos: "_UserManagement",
    estado: str,
    *,
    sid: str = "session_1",
    hace: float = 60,
) -> str:
    """Cookie cifrada como la de WorkOS: un access token con sid e iat (emitido hace
    `hace` segundos). Así motivo_rechazo puede leerla; el falso decide si sirve.
    """
    token = pyjwt.encode(
        {"sid": sid, "iat": int(time.time() - hace)}, "x" * 32, algorithm="HS256"
    )
    clave = get_settings().workos_cookie_password.get_secret_value()
    sellada = Fernet(clave).encrypt(json.dumps({"access_token": token}).encode())
    workos.sesiones[sellada.decode()] = estado
    return sellada.decode()


def _iniciar(
    client: TestClient, return_to: str = "/clientes", **extra: str
) -> tuple[str, str]:
    """GET /login: devuelve el state de la URL y el valor de la cookie de state."""
    r = client.get(f"{BASE}/login", params={"return_to": return_to, **extra})
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    cookie = _cookies(r)[COOKIE_STATE].split(";")[0].split("=", 1)[1]
    return state, cookie


def _callback(
    client: TestClient,
    cookie_state: str | None,
    sesion: str | None = None,
    **params: str,
):
    """`sesion`: la cookie de sesión que ya tenía el navegador."""
    cookies = [f"{COOKIE_STATE}={cookie_state}"] if cookie_state else []
    if sesion:
        cookies.append(f"{COOKIE_SESION}={sesion}")
    cabeceras = {"Cookie": "; ".join(cookies)} if cookies else {}
    return client.get(f"{BASE}/callback", params=params, headers=cabeceras)


# --- AUT-01 GET /auth/login --------------------------------------------------------


def test_login_redirige_al_hosted_ui_con_state_y_pkce(client, workos):
    r = client.get(f"{BASE}/login", params={"return_to": "/clientes?page=2"})

    assert r.status_code == 302
    assert r.headers["location"].startswith(AUTHORIZE)
    # AuthKit pide credenciales siempre, aunque su sesión del navegador siga viva
    assert parse_qs(urlsplit(r.headers["location"]).query)["max_age"] == ["0"]
    assert r.headers["cache-control"] == "no-store"
    argumentos = workos.llamadas[0][1]
    assert argumentos["provider"] == "authkit"
    assert argumentos["redirect_uri"] == CALLBACK
    cookie = _cookies(r)[COOKIE_STATE]
    for atributo in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=600"):
        assert atributo in cookie
    state, verificador, destino, intento = (
        cookie.split(";")[0].split("=", 1)[1].split(".")
    )
    assert intento == ""
    assert state == argumentos["state"] and len(state) >= 43
    assert len(verificador) == 43
    assert verificador != state
    resumen = hashlib.sha256(verificador.encode("ascii")).digest()
    assert argumentos["code_challenge"] == base64.urlsafe_b64encode(
        resumen
    ).decode().rstrip("=")
    assert verificador not in r.headers["location"]
    assert _ruta(destino) == "/clientes?page=2"


@pytest.mark.parametrize(
    "return_to",
    ["//evil.com", "/\\evil.com", "https://evil.com", "clientes", "/a b", ""],
)
def test_login_return_to_externo_vuelve_al_inicio(client, workos, return_to):
    _, cookie = _iniciar(client, return_to)

    assert _ruta(cookie.split(".")[2]) == "/"


# --- AUT-01 GET /auth/callback -----------------------------------------------------


def test_callback_crea_la_sesion_y_vuelve_a_return_to(
    client, workos, eventos_auditados
):
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.status_code == 302
    assert r.headers["location"] == f"{FRONT}/clientes"
    cookies = _cookies(r)
    sesion = cookies[COOKIE_SESION]
    assert sesion.startswith(f"{COOKIE_SESION}=sellada-nueva;")
    for atributo in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
        assert atributo in sesion
    assert "Domain" not in sesion
    # Cookie de sesión del navegador: la duración la impone WorkOS
    assert "Max-Age" not in sesion and "expires" not in sesion.lower()
    assert "Max-Age=0" in cookies[COOKIE_STATE]
    argumentos = dict(workos.llamadas)["code"]
    assert argumentos["code"] == "code-1"
    assert argumentos["code_verifier"] == cookie.split(".")[1]
    assert argumentos["session"]["seal_session"] is True
    assert eventos_auditados[-1].resultado == "Exitoso"
    assert eventos_auditados[-1].sesion == "session_1"


@pytest.mark.parametrize("completa", [True, False])
def test_reinicio_contador_solo_tras_callback_completo(
    client, workos, monkeypatch, completa
):
    from unittest.mock import MagicMock

    from app.modules.auth import acceso_personal as acceso

    motor = MagicMock()
    conn = motor.begin.return_value.__enter__.return_value
    conn.scalar.return_value = 7
    monkeypatch.setattr(acceso, "registrar_ingreso", registrar_ingreso_real)
    monkeypatch.setattr(acceso, "get_engine", lambda _: motor)
    monkeypatch.setattr(acceso.politica, "leer", lambda *_: (90,))
    if not completa:
        workos.internos.clear()
    state, cookie = _iniciar(client)
    respuesta = _callback(client, cookie, code="code-1", state=state)
    assert (COOKIE_SESION in _cookies(respuesta)) == completa
    if not completa:
        motor.begin.assert_not_called()
        return
    sql, params = conn.scalar.call_args.args
    assert "IntentosFallidos=0,BloqueoPersonalHasta=NULL" in str(sql)
    assert "IngresoPersonalUTC=SYSUTCDATETIME()" in str(sql)
    assert "IdEntidad=:e AND KeyUsuario=:k" in str(sql)
    assert params["e"] == 1 and params["k"] == workos.usuario.id
    assert "Seguridad.SesionPersonal" in str(conn.execute.call_args.args[0])
    assert motor.begin.return_value.__exit__.call_args.args[0] is None


def _revocadas(workos: "_UserManagement") -> list[str]:
    return [d["session_id"] for n, d in workos.llamadas if n == "revoke_session"]


def test_callback_reemplaza_otra_sesion_y_audita_ambas(
    client, workos, eventos_auditados
):
    workos.sesiones_usuario += [
        SimpleNamespace(id="session_celular", status="active", organization_id="org_1"),
    ]
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/clientes"
    assert COOKIE_SESION in _cookies(r)
    assert _revocadas(workos) == ["session_celular"]
    assert security.motivo_revocacion("session_celular") == "SESION_REVOCADA"
    cierre, ingreso = eventos_auditados[-2:]
    assert cierre.accion == "SEG_SESION_CERRADA" and "Reemplazada" in cierre.descripcion
    assert cierre.sesion == "session_celular"
    assert ingreso.accion == "LOGIN" and ingreso.resultado == "Exitoso"


def test_callback_ignora_sesiones_cerradas_o_vencidas(client, workos):
    workos.sesiones_usuario += [
        SimpleNamespace(id="session_vieja", status="revoked", organization_id="org_1"),
        SimpleNamespace(
            id="session_vencida",
            status="active",
            expires_at="2026-01-01T00:00:00Z",
            organization_id="org_1",
        ),
    ]
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/clientes"
    assert COOKIE_SESION in _cookies(r)
    assert _revocadas(workos) == []


def test_callback_no_entrega_cookie_si_otro_ingreso_ya_reemplazo_al_candidato(
    client, workos, monkeypatch
):
    monkeypatch.setattr(
        service, "sesion_invalidada", lambda sid, **_: sid == "session_1"
    )
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/login?error=AUTENTICACION_NO_DISPONIBLE"
    assert COOKIE_SESION not in _cookies(r)
    assert _revocadas(workos) == ["session_1"]


def test_me_rechaza_cookie_reemplazada_en_otra_instancia(client, workos, monkeypatch):
    monkeypatch.setattr(security, "sesion_invalidada", lambda sid: sid == "session_1")
    assert security.motivo_revocacion("session_1") is None
    sellada = _sellar(workos, "vigente", sid="session_1")
    respuesta = client.get(
        "/api/v1/auth/me", headers={"Cookie": f"{COOKIE_SESION}={sellada}"}
    )
    assert respuesta.status_code == 401
    assert respuesta.json()["code"] == "SESION_REVOCADA"


def test_callback_desde_el_mismo_navegador_reemplaza_su_sesion(client, workos):
    # Volvió a iniciar sesión en el navegador donde ya tenía la sesión "session_previa"
    previa = _sellar(workos, "usada", sid="session_previa")
    workos.sesiones_usuario += [
        SimpleNamespace(id="session_previa", status="active", organization_id="org_1"),
    ]
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, sesion=previa, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/clientes"
    assert _cookies(r)[COOKIE_SESION].startswith(f"{COOKIE_SESION}=sellada-nueva;")
    assert _revocadas(workos) == ["session_previa"]


def test_callback_no_revoca_sesion_de_otra_organizacion(client, workos):
    # La cookie del navegador es de una sesión distinta a la que está abierta
    previa = _sellar(workos, "usada", sid="session_otra")
    workos.sesiones_usuario += [
        SimpleNamespace(id="session_celular", status="active", organization_id="org_2"),
    ]
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, sesion=previa, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/clientes"
    assert _revocadas(workos) == []


def test_callback_sin_poder_cerrar_otras_sesiones_no_entra(client, workos):
    cuerpo = {"code": "error_de_prueba", "message": "x"}
    workos.error_sesiones = AuthenticationException(
        httpx.Response(401, json=cuerpo), cuerpo
    )
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/login?error=AUTENTICACION_NO_DISPONIBLE"
    assert COOKIE_SESION not in _cookies(r)
    # La sesión nueva no queda viva en WorkOS
    assert ("revoke_session", {"session_id": "session_1"}) in workos.llamadas


@pytest.mark.parametrize("faltante", ["usuario", "rol", "agencia"])
def test_callback_usuario_no_habilitado_no_crea_sesion_y_la_revoca(
    client, workos, eventos_auditados, faltante
):
    # Bloqueado, Inactivo o sin vínculo: no hay fila Activa con su KeyUsuario
    if faltante == "usuario":
        workos.internos.clear()
    elif faltante == "rol":
        workos.roles = []
        workos.role = None
    else:
        workos.agencias.clear()
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/login?error=USUARIO_NO_HABILITADO"
    assert COOKIE_SESION not in _cookies(r)
    assert ("revoke_session", {"session_id": "session_1"}) in workos.llamadas
    assert eventos_auditados[-1].resultado == "Fallido"
    assert eventos_auditados[-1].sesion is None


def test_callback_sesion_sin_organizacion_no_crea_sesion(client, workos, monkeypatch):
    # Membresía inactiva: WorkOS entrega la sesión sin organización
    monkeypatch.setenv("WORKOS_ORGANIZATION_ID", "org_enquocoop")
    get_settings.cache_clear()

    def vincular_prohibido(*args):
        pytest.fail("Una organizacion ajena no debe alcanzar SQL")

    monkeypatch.setattr(service, "_vincular", vincular_prohibido)
    workos.sellada_login = _sellar(workos, "vigente", sid="session_9")
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/login?error=USUARIO_NO_HABILITADO"
    assert COOKIE_SESION not in _cookies(r)
    # Se rechaza antes de tocar la base, pero la sesión que creó WorkOS no queda viva
    assert _revocadas(workos) == ["session_9"]


def test_callback_sin_llaves_de_workos_no_crea_sesion(client, workos):
    state, cookie = _iniciar(client)
    workos.error_jwks = PyJWKClientConnectionError("sin red")

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/login?error=AUTENTICACION_NO_DISPONIBLE"
    assert COOKIE_SESION not in _cookies(r)


def test_me_usuario_bloqueado_con_sesion_viva_403(client, workos):
    workos.internos.clear()

    r = client.get(f"{BASE}/me", headers=_con_sesion())

    assert r.status_code == 403
    assert r.json()["code"] == "USUARIO_NO_REGISTRADO"


@pytest.mark.parametrize("cookie_state", [None, "otro-state.Lw", "sin-punto", "x.%%"])
def test_callback_state_invalido_no_crea_sesion(
    client, workos, eventos_auditados, cookie_state
):
    state, _ = _iniciar(client)

    r = _callback(client, cookie_state, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/login?error=SOLICITUD_INVALIDA"
    assert COOKIE_SESION not in _cookies(r)
    assert [metodo for metodo, _ in workos.llamadas] == ["authorize"]
    assert eventos_auditados[-1].resultado == "Fallido"


@pytest.mark.parametrize("verificador", [None, "", "invalido"])
def test_callback_sin_verificador_valido_no_canjea_el_codigo(
    client, workos, verificador
):
    state, cookie = _iniciar(client)
    destino = cookie.split(".")[2]
    cookie = (
        f"{state}.{destino}"
        if verificador is None
        else f"{state}.{verificador}.{destino}"
    )

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/login?error=SOLICITUD_INVALIDA"
    assert COOKIE_SESION not in _cookies(r)
    assert [metodo for metodo, _ in workos.llamadas] == ["authorize"]


def test_callback_usuario_cancelo(client, workos):
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, state=state, error="access_denied")

    assert r.headers["location"] == f"{FRONT}/login?error=LOGIN_CANCELADO"


def test_callback_code_rechazado(client, workos):
    cuerpo = {"code": "invalid_grant", "message": "rechazado"}
    workos.error = AuthenticationException(httpx.Response(400, json=cuerpo), cuerpo)
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.headers["location"] == f"{FRONT}/login?error=CREDENCIALES_INVALIDAS"
    assert COOKIE_SESION not in _cookies(r)


INTENTO = "3f0c2a52-7d5e-4c0c-9b0e-1f2a3b4c5d6e"


@pytest.fixture()
def bloqueada(workos, monkeypatch):
    """Identidad verificada y sin acceso. Devuelve quién consultó el fin del bloqueo."""
    from app.modules.auth import acceso_personal, control_personal, personal

    monkeypatch.setattr(personal, "verificar", workos.verificar_personal)
    claims = {
        "sub": workos.usuario.id,
        "sid": "session_1",
        "org_id": "org_1",
        "client_id": get_settings().workos_client_id,
        "auth_time": int(time.time()),
    }
    monkeypatch.setattr(personal, "_token", lambda _: claims)
    monkeypatch.setattr(acceso_personal, "vigente", lambda *_: False)
    orden = MagicMock()
    orden.claims = claims
    monkeypatch.setattr(control_personal, "acreditar", orden.acreditar)
    monkeypatch.setattr(acceso_personal, "bloqueo_temporal", orden.consultar)
    return orden


def _aviso(r) -> dict[str, list[str]]:
    assert COOKIE_SESION not in _cookies(r)
    return parse_qs(urlsplit(r.headers["location"]).query)


@pytest.mark.parametrize("minutos", [None, -1, 30])
def test_callback_bloqueo_confirmado(client, bloqueada, minutos):
    hasta = datetime.now(UTC) + timedelta(minutes=minutos) if minutos else None
    bloqueada.consultar.return_value = hasta
    state, cookie = _iniciar(client, intento=INTENTO)
    aviso = _aviso(_callback(client, cookie, code="code-1", state=state))
    # Primero se acredita la identidad y solo después se consulta el vencimiento
    assert [c[0] for c in bloqueada.mock_calls] == ["acreditar", "consultar"]
    if hasta is None or minutos < 0:
        assert aviso == {"error": ["CREDENCIALES_INVALIDAS"]}
        return
    assert aviso.pop("error") == ["BLOQUEO_TEMPORAL"]
    assert aviso.pop("intento") == [INTENTO]
    [mostrado] = aviso.pop("bloqueoHasta")
    assert not aviso
    fin = datetime.fromisoformat(mostrado)
    assert fin.utcoffset() == timedelta(0) and fin.microsecond == 0
    assert timedelta(0) <= fin - hasta < timedelta(seconds=1)


@pytest.mark.parametrize(
    "intento", [None, "", "corto", "x" * 23 + "&error=OTRO", "a.b" * 10, "é" * 30]
)
def test_bloqueo_sin_intento_valido_no_lo_devuelve(client, bloqueada, intento):
    bloqueada.consultar.return_value = datetime.now(UTC) + timedelta(minutes=30)
    extra = {} if intento is None else {"intento": intento}
    state, cookie = _iniciar(client, **extra)
    aviso = _aviso(_callback(client, cookie, code="code-1", state=state))
    assert set(aviso) == {"error", "bloqueoHasta"}
    assert aviso["error"] == ["BLOQUEO_TEMPORAL"]


def test_intento_del_callback_no_sustituye_al_de_la_cookie(client, bloqueada):
    bloqueada.consultar.return_value = datetime.now(UTC) + timedelta(minutes=30)
    state, cookie = _iniciar(client, intento=INTENTO)
    r = _callback(client, cookie, code="code-1", state=state, intento="z" * 36)
    assert _aviso(r)["intento"] == [INTENTO]


def test_cookie_de_ingreso_anterior_al_intento_sigue_valida(client, workos):
    state, cookie = _iniciar(client)
    r = _callback(client, cookie.rsplit(".", 1)[0], code="code-1", state=state)
    assert COOKIE_SESION in _cookies(r)


@pytest.mark.parametrize(
    "cambio", [{"sub": "user_otro"}, {"org_id": "org_2"}, {"auth_time": 0}]
)
def test_sin_identidad_verificada_no_se_consulta_el_bloqueo(client, bloqueada, cambio):
    bloqueada.claims.update(cambio)
    state, cookie = _iniciar(client, intento=INTENTO)
    aviso = _aviso(_callback(client, cookie, code="code-1", state=state))
    assert aviso == {"error": ["CREDENCIALES_INVALIDAS"]}
    assert not bloqueada.mock_calls


@pytest.mark.parametrize("bloquea", [True, False])
def test_callback_cuenta_los_fallos_pendientes(client, bloqueada, monkeypatch, bloquea):
    """Acertar antes de la siguiente pasada de la tarea no evita el bloqueo."""
    from app.modules.auth import acceso_personal, fallos_personal

    vigencias = iter([True, not bloquea])
    monkeypatch.setattr(acceso_personal, "vigente", lambda *_: next(vigencias))
    comprobar = MagicMock(return_value=True)
    monkeypatch.setattr(fallos_personal, "comprobar_ingreso", comprobar)
    bloqueada.consultar.return_value = datetime.now(UTC) + timedelta(minutes=30)
    state, cookie = _iniciar(client, intento=INTENTO)
    r = _callback(client, cookie, code="code-1", state=state)
    comprobar.assert_called_once_with("user_1")
    if bloquea:
        assert _aviso(r)["error"] == ["BLOQUEO_TEMPORAL"]
    else:
        assert COOKIE_SESION in _cookies(r)


def test_peticion_con_sesion_no_consulta_eventos(client, bloqueada, monkeypatch):
    from app.modules.auth import acceso_personal, fallos_personal

    monkeypatch.setattr(acceso_personal, "vigente", lambda *_: True)
    comprobar = MagicMock()
    monkeypatch.setattr(fallos_personal, "comprobar_ingreso", comprobar)
    assert client.get(f"{BASE}/me", headers=_con_sesion()).status_code == 200
    comprobar.assert_not_called()


def test_login_correcto_y_otros_errores_no_devuelven_el_intento(client, workos):
    state, cookie = _iniciar(client, intento=INTENTO)
    ok = _callback(client, cookie, code="code-1", state=state)
    cancelado = _callback(client, cookie, error="access_denied", state=state)
    assert INTENTO not in ok.headers["location"]
    assert INTENTO not in cancelado.headers["location"]


def test_callback_workos_caido(client, workos):
    workos.error = httpx.ConnectError("sin red")
    state, cookie = _iniciar(client)

    r = _callback(client, cookie, code="code-1", state=state)

    assert r.headers["location"] == (f"{FRONT}/login?error=AUTENTICACION_NO_DISPONIBLE")


# --- AUT-04 GET /auth/me -----------------------------------------------------------


def test_me_usuario_con_un_rol(client, workos):
    r = client.get(f"{BASE}/me", headers=_con_sesion())

    assert r.status_code == 200
    assert r.json() == {
        "idUsuario": "user_1",
        "nombre": "María López",
        "email": "maria.lopez@correo.ec",
        "idOrganizacion": "org_1",
        "roles": ["CAJERO"],
        "permisos": ["caja:operar"],
        "idAgencia": "001",
        "nombreAgencia": None,
        "ultimaConexion": None,
        "modulos": list(modulos.POR_CODIGO),
    }
    assert "set-cookie" not in r.headers


def test_me_proyecta_agencia_e_ingreso_anterior(client, workos, monkeypatch):
    monkeypatch.setattr(service, "_nombre_agencia", {"001": "Matriz"}.__getitem__)
    monkeypatch.setattr(
        service, "_ultima_conexion", lambda _: datetime(2026, 12, 11, 17, tzinfo=UTC)
    )
    r = client.get(f"{BASE}/me", headers=_con_sesion())
    assert r.status_code == 200
    assert r.json()["nombreAgencia"] == "Matriz"
    assert r.json()["ultimaConexion"] == "2026-12-11T17:00:00Z"


def test_me_usuario_con_varios_roles(client, workos):
    # "member" y "admin" son roles propios de WorkOS: no cuentan
    workos.roles = [
        "org-asesor",
        "org-supervisor",
        "org-aprobador-credito",
        "member",
        "admin",
    ]

    r = client.get(f"{BASE}/me", headers=_con_sesion())

    assert r.json()["roles"] == ["ASESOR", "SUPERVISOR", "APROBADOR_CREDITO"]


def test_roles_de_organizacion_con_prefijo_org(client, workos):
    # Slugs que se crean en WorkOS (C-05): org-<rol>
    workos.roles = ["org-aprobador-credito"]

    r = client.get(f"{BASE}/me", headers=_con_sesion())

    assert r.json()["roles"] == ["APROBADOR_CREDITO"]


def test_slug_rol_es_el_inverso_de_normalizar():
    for rol in security.ROLES:
        assert security.normalizar_roles([security.slug_rol(rol)], None) == (rol,)
    with pytest.raises(ValueError):
        security.slug_rol("MEMBER")


def test_sesion_de_otra_organizacion_es_rechazada(client, workos, monkeypatch):
    monkeypatch.setenv("WORKOS_ORGANIZATION_ID", "org_enquocoop")
    get_settings.cache_clear()
    r = client.get(f"{BASE}/me", headers=_con_sesion())
    assert r.status_code == 403
    assert r.json()["code"] == "ORGANIZACION_NO_AUTORIZADA"


def test_me_sin_agencia_vigente(client, workos):
    workos.usuario = _usuario(first_name=None, last_name=None)
    workos.agencias.clear()

    cuerpo = client.get(f"{BASE}/me", headers=_con_sesion()).json()

    assert cuerpo["idAgencia"] is None
    assert cuerpo["nombre"] == "maria.lopez@correo.ec"


def test_agencia_sale_de_agencia_id_del_usuario(client, workos):
    cuerpo = client.get(f"{BASE}/me", headers=_con_sesion()).json()

    # Organizacion.Usuarios.AgenciaID del usuario vinculado (KeyUsuario = user_1)
    assert cuerpo["idAgencia"] == "001"
    # Una para require_auth (vínculo Activo) y otra para la agencia
    assert workos.consultas_base == 2


def test_cambio_de_vinculo_aplica_sin_volver_a_iniciar_sesion(client, workos):
    client.get(f"{BASE}/me", headers=_con_sesion())
    workos.agencias["user_1"] = "002"

    cuerpo = client.get(f"{BASE}/me", headers=_con_sesion()).json()

    # Sin caché entre peticiones
    assert cuerpo["idAgencia"] == "002"


def test_usuario_sin_agencia_no_tiene_agencia(client, workos):
    workos.agencias.clear()

    assert client.get(f"{BASE}/me", headers=_con_sesion()).json()["idAgencia"] is None


def test_vinculos_solo_se_consultan_si_se_usan(workos):
    sesion = security.validar_sesion("sellada-vigente")
    assert sesion is not None
    assert workos.consultas_base == 0

    assert sesion.usuario.interno(solo_si_leido=True) is None
    assert workos.consultas_base == 0

    assert sesion.usuario.agencia() == "001"
    assert sesion.usuario.agencia() == "001"
    assert sesion.usuario.interno() == 1
    assert sesion.usuario.interno() == 1
    # Una consulta por dato y por petición
    assert workos.consultas_base == 2


def test_id_interno_sale_de_key_usuario(workos):
    workos.internos["user_1"] = 8
    sesion = security.validar_sesion("sellada-vigente")
    assert sesion is not None

    assert security.id_usuario_auditoria(sesion.usuario) == 8
    # Los roles que dio WorkOS se envían para guardarlos en RolesWorkOS
    assert workos.roles_registrados["user_1"] == "CAJERO"


def test_usuario_no_registrado_se_rechaza_antes_de_la_ruta(client, workos):
    router = APIRouter(
        route_class=ProblemDetailsRoute, dependencies=[Depends(security.require_auth)]
    )
    ejecutada: list[bool] = []

    @router.get("/protegida")
    def protegida() -> dict[str, bool]:
        ejecutada.append(True)
        return {"ok": True}

    prueba = FastAPI()
    prueba.include_router(router)
    cliente = TestClient(prueba, raise_server_exceptions=False)
    workos.internos.clear()

    r = cliente.get("/protegida", headers=_con_sesion())
    assert r.status_code == 403
    assert r.json()["code"] == "USUARIO_NO_REGISTRADO"
    assert ejecutada == []

    workos.internos["user_1"] = 8
    assert cliente.get("/protegida", headers=_con_sesion()).status_code == 200
    assert ejecutada == [True]


def test_vinculo_falla_cerrado_si_la_base_falla(monkeypatch):
    from sqlalchemy.exc import OperationalError

    def caida(_base):
        raise OperationalError("SELECT", {}, Exception("sin red"))

    monkeypatch.setattr(security, "get_engine", caida)

    assert security._id_interno_db("user_1", "ADMIN") is None
    assert security._agencia_db("user_1") is None


def test_me_con_token_vencido_renueva_la_cookie(client, workos):
    r = client.get(f"{BASE}/me", headers=_con_sesion("sellada-vencida"))

    assert r.status_code == 200
    assert _cookies(r)[COOKIE_SESION].startswith(f"{COOKIE_SESION}=sellada-renovada-1;")


def test_peticiones_paralelas_comparten_una_renovacion(workos):
    primera = security.validar_sesion("sellada-vencida")
    segunda = security.validar_sesion("sellada-vencida")

    assert workos.renovaciones == 1
    assert primera is not None and segunda is not None
    assert primera.sellada_nueva == segunda.sellada_nueva


def test_cookie_vieja_ya_renovada_no_sirve_despues_del_margen(workos):
    assert security.validar_sesion("sellada-vencida") is not None
    security._renovaciones.clear()  # como si hubieran pasado los 30 s

    assert security.validar_sesion("sellada-vencida") is None


def test_me_sin_cookie_401(client, workos):
    r = client.get(f"{BASE}/me")

    assert r.status_code == 401
    assert r.json()["code"] == "NO_AUTENTICADO"


def test_me_cookie_invalida_401_y_la_borra(client, workos):
    r = client.get(f"{BASE}/me", headers=_con_sesion("basura"))

    assert r.status_code == 401
    assert "Max-Age=0" in _cookies(r)[COOKIE_SESION]


def test_me_sesion_revocada_401_al_instante(client, workos):
    # El access token sigue vigente, pero el sid está en la caché de revocadas
    sellada = _sellar(workos, "vigente")
    security.revocar_sesion_local("session_1")

    r = client.get(f"{BASE}/me", headers=_con_sesion(sellada))

    assert r.status_code == 401
    assert r.json()["code"] == "SESION_REVOCADA"
    assert "Max-Age=0" in _cookies(r)[COOKIE_SESION]


def test_me_sesion_revocada_tambien_al_renovar(client, workos):
    sellada = _sellar(workos, "vencida")
    security.revocar_sesion_local("session_1")

    r = client.get(f"{BASE}/me", headers=_con_sesion(sellada))

    assert r.status_code == 401
    assert r.json()["code"] == "SESION_REVOCADA"
    assert COOKIE_SESION in _cookies(r)
    assert "Max-Age=0" in _cookies(r)[COOKIE_SESION]


def test_me_sin_renovar_hace_mas_de_15_min_es_inactiva(client, workos):
    # WorkOS rechaza la renovación; el último access token es de hace 16 min
    sellada = _sellar(workos, "usada", hace=16 * 60)

    r = client.get(f"{BASE}/me", headers=_con_sesion(sellada))

    assert r.status_code == 401
    assert r.json()["code"] == "SESION_INACTIVA"
    assert "inactividad" in r.json()["detail"]


def test_me_con_uso_reciente_que_no_renueva_es_expirada(client, workos):
    # Renovó hace 2 min y WorkOS rechaza: alcanzó las 8 h
    sellada = _sellar(workos, "usada", hace=2 * 60)

    r = client.get(f"{BASE}/me", headers=_con_sesion(sellada))

    assert r.status_code == 401
    assert r.json()["code"] == "SESION_EXPIRADA"


def test_me_cookie_ilegible_es_no_autenticado(client, workos):
    r = client.get(f"{BASE}/me", headers=_con_sesion("basura"))

    assert r.json()["code"] == "NO_AUTENTICADO"


def test_la_revocacion_vence_con_su_ttl():
    security.revocar_sesion_local("session_x")
    vence, motivo = security._revocadas["session_x"]
    assert motivo == "SESION_REVOCADA"
    assert vence - time.monotonic() >= security.DURACION_ACCESS_TOKEN

    security._revocadas["session_x"] = (time.monotonic() - 1, motivo)

    assert security.motivo_revocacion("session_x") is None
    assert "session_x" not in security._revocadas


def test_me_llaves_de_workos_inaccesibles_503(client, workos):
    workos.error_jwks = PyJWKClientConnectionError("sin red")

    r = client.get(f"{BASE}/me", headers=_con_sesion())

    assert r.status_code == 503
    assert r.json()["code"] == "AUTENTICACION_NO_DISPONIBLE"


# --- AUT-02 POST /auth/refresh -----------------------------------------------------


def test_refresh_reescribe_la_cookie(client, workos):
    r = client.post(f"{BASE}/refresh", headers=_con_sesion(origin=FRONT))

    assert r.status_code == 204
    assert _cookies(r)[COOKIE_SESION].startswith(f"{COOKIE_SESION}=sellada-renovada-1;")


def test_refresh_sin_sesion_401(client, workos):
    r = client.post(f"{BASE}/refresh")

    assert r.status_code == 401
    assert r.json()["code"] == "NO_AUTENTICADO"


def test_refresh_de_sesion_revocada_401_con_motivo(client, workos):
    sellada = _sellar(workos, "vigente")
    security.revocar_sesion_local("session_1")

    r = client.post(f"{BASE}/refresh", headers=_con_sesion(sellada, origin=FRONT))

    assert r.status_code == 401
    assert r.json()["code"] == "SESION_REVOCADA"


def test_refresh_desde_otro_origen_403(client, workos):
    r = client.post(
        f"{BASE}/refresh", headers=_con_sesion(origin="https://evil.example")
    )

    assert r.status_code == 403
    assert r.json()["code"] == "ORIGEN_NO_PERMITIDO"
    assert workos.renovaciones == 0


# --- AUT-03 POST /auth/logout ------------------------------------------------------


def test_logout_devuelve_logout_url_y_borra_la_cookie(
    client, workos, eventos_auditados
):
    r = client.post(f"{BASE}/logout", headers=_con_sesion(origin=FRONT))

    assert r.status_code == 200
    url = r.json()["logoutUrl"]
    assert "session_id=session_1" in url and f"return_to={FRONT}/login" in url
    assert "Max-Age=0" in _cookies(r)[COOKIE_SESION]
    assert eventos_auditados[-1].accion == "LOGOUT"
    assert eventos_auditados[-1].resultado == "Exitoso"


def test_logout_con_token_vencido_igual_cierra_en_workos(client, workos):
    r = client.post(f"{BASE}/logout", headers=_con_sesion("sellada-vencida"))

    assert "session_id=session_1" in r.json()["logoutUrl"]


# REQ asvs 7.4.1
def test_logout_invalida_la_cookie_aunque_la_peticion_llegue_a_otro_worker(
    client, workos, monkeypatch
):
    import hashlib

    revocadas = {}
    encoladas = []
    monkeypatch.setattr(
        "app.modules.auth.acceso_personal.encolar_cierre",
        lambda _conn, huella: encoladas.append(huella) or True,
    )
    monkeypatch.setattr(
        service.repository,
        "invalidar_sesion",
        lambda _conn, huella, motivo: revocadas.update({huella: motivo}),
    )
    monkeypatch.setattr(
        security,
        "sesion_invalidada",
        lambda sid: hashlib.sha256(sid.encode()).digest() in revocadas,
    )
    sellada = _sellar(workos, "vigente", sid="session_1")
    headers = _con_sesion(sellada, origin=FRONT)
    assert client.post(f"{BASE}/logout", headers=headers).status_code == 200
    assert revocadas == {hashlib.sha256(b"session_1").digest(): "Logout"}
    # En WorkOS la cierra el navegador; si no llega, la revoca la tarea con lo encolado
    assert encoladas == list(revocadas)
    assert _revocadas(workos) == []
    security._revocadas.clear()
    siguiente = client.get(f"{BASE}/me", headers=headers)
    assert siguiente.status_code == 401
    assert siguiente.json()["code"] == "SESION_REVOCADA"


def test_logout_sin_sesion_es_idempotente(client, workos):
    r = client.post(f"{BASE}/logout")

    assert r.status_code == 200
    assert r.json() == {"logoutUrl": f"{FRONT}/login"}


class _Navegador:
    """Navegador con la sesión de AuthKit: como en WorkOS, autenticarse otra vez con
    max_age=0 conserva el sid, y solo su logout hace que se olvide."""

    def __init__(self, workos: "_UserManagement", monkeypatch) -> None:
        self.http = TestClient(
            app,
            base_url="https://testserver",
            raise_server_exceptions=False,
            follow_redirects=False,
        )
        self.workos = workos
        self.sid: str | None = None
        self.creadas = 0
        self.invalidadas: set[bytes] = set()

        def invalida(sid: str, **_: Any) -> bool:
            return hashlib.sha256(sid.encode()).digest() in self.invalidadas

        monkeypatch.setattr(
            service.repository,
            "invalidar_sesion",
            lambda _conn, huella, _motivo: self.invalidadas.add(huella),
        )
        monkeypatch.setattr(security, "sesion_invalidada", invalida)
        monkeypatch.setattr(service, "sesion_invalidada", invalida)

    def navegar(self, url: str) -> None:
        if url.startswith("https://api.workos.com/logout"):
            assert parse_qs(urlsplit(url).query)["session_id"] == [self.sid]
            self.sid = None

    def pulsar_ingresar(self, usuario: str) -> str:
        """Una pulsación de «Iniciar sesión». Devuelve dónde termina."""
        r = self.http.get(f"{BASE}/login", params={"return_to": "/clientes"})
        destino = r.headers["location"]
        if not destino.startswith(AUTHORIZE):
            self.navegar(destino)
            return "/login"
        assert "max_age=0" in destino
        if self.sid is None:
            self.creadas += 1
            self.sid = f"session_n{self.creadas}"
        w = self.workos
        w.usuario = _usuario(id=usuario)
        w.internos[usuario], w.agencias[usuario] = 7, "001"
        w.sellada_login = _sellar(w, "vigente", sid=self.sid)
        w.sids[w.sellada_login] = self.sid
        w.sesiones_usuario = [
            SimpleNamespace(id=self.sid, status="active", organization_id="org_1")
        ]
        r = self.http.get(
            f"{BASE}/callback",
            params={"code": "c", "state": parse_qs(urlsplit(destino).query)["state"]},
        )
        return r.headers["location"].removeprefix(FRONT)

    def quien(self) -> str:
        r = self.http.get(f"{BASE}/me")
        return r.json().get("idUsuario") or r.json()["code"]

    def salir(self) -> None:
        r = self.http.post(f"{BASE}/logout")
        assert r.status_code == 200
        assert COOKIE_SESION not in self.http.cookies
        self.navegar(r.json()["logoutUrl"])


@pytest.fixture()
def navegador(workos, monkeypatch) -> _Navegador:
    nav = _Navegador(workos, monkeypatch)
    assert nav.pulsar_ingresar("user_ana") == "/clientes"
    assert nav.quien() == "user_ana"
    return nav


def _caducar(nav: _Navegador, causa: str, monkeypatch) -> None:
    if causa == "revocada":
        assert nav.sid
        nav.invalidadas.add(hashlib.sha256(nav.sid.encode()).digest())
    elif causa == "vencida":
        sellada = nav.http.cookies[COOKIE_SESION]
        nav.workos.sesiones[sellada] = "usada"
        assert nav.sid
        nav.invalidadas.add(hashlib.sha256(nav.sid.encode()).digest())
    elif causa == "inactiva":
        from app.modules.auth import sesiones

        anterior = nav.sid
        monkeypatch.setattr(
            sesiones,
            "comprobar_actividad",
            lambda sid: "Inactividad" if sid == anterior else None,
        )
    elif causa == "llaves_no_disponibles":
        nav.workos.error_jwks = PyJWKClientConnectionError("sin red")


CAUSAS = ["ninguna", "revocada", "vencida", "inactiva", "llaves_no_disponibles"]


@pytest.mark.parametrize("causa", CAUSAS)
def test_cerrar_sesion_y_entrar_con_otra_cuenta(navegador, monkeypatch, causa):
    anterior = navegador.sid
    _caducar(navegador, causa, monkeypatch)
    navegador.salir()
    navegador.workos.error_jwks = None

    assert navegador.sid is None  # AuthKit también la olvidó
    assert hashlib.sha256(anterior.encode()).digest() in navegador.invalidadas
    assert navegador.pulsar_ingresar("user_beto") == "/clientes"
    assert navegador.quien() == "user_beto"
    assert navegador.sid != anterior


@pytest.mark.parametrize("causa", ["revocada", "vencida", "inactiva"])
@pytest.mark.parametrize("ruta", ["/me", "/refresh"])
def test_tras_un_401_el_ingreso_cierra_antes_authkit(
    navegador, monkeypatch, causa, ruta
):
    _caducar(navegador, causa, monkeypatch)
    r = navegador.http.request("GET" if ruta == "/me" else "POST", f"{BASE}{ruta}")
    assert r.status_code == 401
    assert "Max-Age=0" in _cookies(r)[COOKIE_SESION]
    cierre = _cookies(r)[COOKIE_CIERRE]
    for atributo in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
        assert atributo in cierre
    assert navegador.sid not in cierre

    # La primera pulsación cierra AuthKit y vuelve a /login; la segunda entra
    assert navegador.pulsar_ingresar("user_beto") == "/login"
    assert navegador.pulsar_ingresar("user_beto") == "/clientes"
    assert navegador.quien() == "user_beto"


def test_tras_un_401_el_logout_tambien_cierra_authkit(navegador, monkeypatch):
    _caducar(navegador, "revocada", monkeypatch)
    assert navegador.quien() == "SESION_REVOCADA"
    navegador.salir()
    assert navegador.sid is None
    assert COOKIE_CIERRE not in navegador.http.cookies
    assert navegador.pulsar_ingresar("user_beto") == "/clientes"


def test_un_sid_invalidado_nunca_vuelve_a_entrar(navegador, monkeypatch):
    """AuthKit lo repite (navegador reabierto): se rechaza y el siguiente se recupera."""
    _caducar(navegador, "revocada", monkeypatch)
    navegador.http.cookies.clear()

    destino = navegador.pulsar_ingresar("user_ana")
    assert destino == "/login?error=CREDENCIALES_INVALIDAS"
    assert COOKIE_SESION not in navegador.http.cookies
    assert navegador.pulsar_ingresar("user_beto") == "/login"
    assert navegador.pulsar_ingresar("user_beto") == "/clientes"


def test_si_authkit_no_olvida_la_sesion_no_hay_bucle(navegador, monkeypatch):
    _caducar(navegador, "revocada", monkeypatch)
    navegador.quien()
    monkeypatch.setattr(navegador, "navegar", lambda _url: None)
    for _ in range(2):
        assert navegador.pulsar_ingresar("user_ana") == "/login"
        assert navegador.pulsar_ingresar("user_ana").endswith("CREDENCIALES_INVALIDAS")
    assert COOKIE_SESION not in navegador.http.cookies


def test_logout_sin_validar_y_sin_base_revoca_en_workos(
    navegador, monkeypatch, eventos_auditados
):
    """Si la base no guarda el cierre, la sesión se corta al menos en WorkOS."""
    from sqlalchemy.exc import OperationalError

    sid = navegador.sid
    _caducar(navegador, "llaves_no_disponibles", monkeypatch)

    def sin_base(*_: Any) -> None:
        raise OperationalError("x", {}, Exception())

    monkeypatch.setattr(service.repository, "invalidar_sesion", sin_base)
    navegador.salir()
    assert sid in _revocadas(navegador.workos)
    assert security.motivo_revocacion(sid) == "SESION_REVOCADA"
    evento = eventos_auditados[-1]
    assert (evento.accion, evento.resultado) == ("LOGOUT", "Fallido")
    assert (evento.sesion, evento.sujeto) == (sid, None)


def test_cierre_sin_validar_se_audita_en_la_entidad_de_la_sesion(workos, monkeypatch):
    fijadas = []
    monkeypatch.setattr(service.entidad, "resolver", lambda org: f"entidad de {org}")
    monkeypatch.setattr(service.entidad, "fijar", fijadas.append)
    monkeypatch.setattr(service, "_auditar", lambda *a, **k: None)
    clave = get_settings().workos_cookie_password.get_secret_value()
    token = pyjwt.encode({"sid": "session_b", "org_id": "org_b"}, "x" * 32)
    sellada = Fernet(clave).encrypt(json.dumps({"access_token": token}).encode())
    url = service._cerrar_sin_validar(sellada.decode(), None, FRONT)
    assert url is not None and "session_id=session_b" in url
    assert fijadas == ["entidad de org_b"]


@pytest.mark.parametrize("caso", ["ajena", "de_sesion", "vencida", "basura"])
def test_cookie_de_cierre_manipulada_no_hace_nada(client, workos, monkeypatch, caso):
    clave = get_settings().workos_cookie_password.get_secret_value()
    datos = json.dumps({"cierre": "session_1"}).encode()
    valor = {
        "ajena": Fernet(Fernet.generate_key()).encrypt(datos).decode(),
        "de_sesion": _sellar(workos, "vigente"),
        "vencida": Fernet(clave)
        .encrypt_at_time(datos, int(time.time()) - 86_401)
        .decode(),
        "basura": "x.y",
    }[caso]
    cabeceras = {"Cookie": f"{COOKIE_CIERRE}={valor}"}
    r = client.get(f"{BASE}/login", headers=cabeceras)
    assert r.headers["location"].startswith(AUTHORIZE)
    r = client.post(f"{BASE}/logout", headers=cabeceras)
    assert r.json() == {"logoutUrl": f"{FRONT}/login"}


def test_cookie_de_cierre_no_da_acceso(client, workos):
    from fastapi import Response

    respuesta = Response()
    security.guardar_cookie_cierre(respuesta, "session_1")
    valor = respuesta.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    assert security.sid_de_cierre(valor) == "session_1"
    r = client.get(f"{BASE}/me", headers=_con_sesion(valor))
    assert (r.status_code, r.json()["code"]) == (401, "NO_AUTENTICADO")


def test_workos_caido_en_el_canje_no_deja_cierre_pendiente(client, workos):
    workos.error = httpx.ConnectError("sin red")
    state, cookie = _iniciar(client)
    r = _callback(client, cookie, code="code-1", state=state)
    assert r.headers["location"].endswith("error=AUTENTICACION_NO_DISPONIBLE")
    assert not {COOKIE_SESION, COOKIE_CIERRE} & _cookies(r).keys()


def test_logout_desde_otro_sitio_403(client, workos):
    cabeceras = _con_sesion(**{"sec-fetch-site": "cross-site"})

    r = client.post(f"{BASE}/logout", headers=cabeceras)

    assert r.status_code == 403


# --- Previews de PR de Cloudflare (FRONTEND_ORIGIN_REGEX, solo backend-dev) --------

FRONT_DEV = "https://banking-platform-front.diegosebastia94.workers.dev"
CALLBACK_DEV = f"{FRONT_DEV}/api/v1/auth/callback"
PREVIEW_HOST = "pr-12-banking-platform-front.diegosebastia94.workers.dev"
PREVIEW = f"https://{PREVIEW_HOST}"
DESDE_PREVIEW = {"x-forwarded-host": PREVIEW_HOST}


@pytest.fixture()
def preview(monkeypatch):
    """Configuración de backend-dev: WorkOS Staging y regex de previews."""
    monkeypatch.setenv("FRONTEND_URL", FRONT_DEV)
    monkeypatch.setenv("WORKOS_REDIRECT_URI", CALLBACK_DEV)
    monkeypatch.setenv("WORKOS_API_KEY", "sk_test_prueba")
    monkeypatch.setenv(
        "FRONTEND_ORIGIN_REGEX",
        r"^https://[a-z0-9-]+-banking-platform-front\.diegosebastia94\.workers\.dev$",
    )
    get_settings.cache_clear()


def _iniciar_desde(client: TestClient, cabeceras: dict[str, str]) -> tuple[str, str]:
    r = client.get(
        f"{BASE}/login", params={"return_to": "/clientes"}, headers=cabeceras
    )
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    cookie = _cookies(r)[COOKIE_STATE].split(";")[0].split("=", 1)[1]
    return state, cookie


def test_login_desde_preview_vuelve_al_callback_de_la_preview(client, workos, preview):
    r = client.get(f"{BASE}/login", headers=DESDE_PREVIEW)

    assert workos.llamadas[0][1]["redirect_uri"] == f"{PREVIEW}/api/v1/auth/callback"
    cookie = _cookies(r)[COOKIE_STATE]
    for atributo in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=600"):
        assert atributo in cookie
    assert "Domain" not in cookie


@pytest.mark.parametrize(
    "cabeceras",
    [
        {},
        {"x-forwarded-host": FRONT_DEV.removeprefix("https://")},
        {"x-forwarded-host": "evil.com"},
        {"x-forwarded-host": f"{PREVIEW_HOST}.evil.com"},
    ],
)
def test_login_fuera_de_preview_usa_workos_redirect_uri(
    client, workos, preview, cabeceras
):
    client.get(f"{BASE}/login", headers=cabeceras)

    assert workos.llamadas[0][1]["redirect_uri"] == CALLBACK_DEV


def test_sin_regex_se_ignora_x_forwarded_host(client, workos):
    client.get(f"{BASE}/login", headers=DESDE_PREVIEW)
    r = _callback(client, None, code="code-1", state="x")

    assert workos.llamadas[0][1]["redirect_uri"] == CALLBACK
    assert r.headers["location"] == f"{FRONT}/login?error=SOLICITUD_INVALIDA"


def test_callback_desde_preview_vuelve_a_la_preview(client, workos, preview):
    state, cookie = _iniciar_desde(client, DESDE_PREVIEW)

    r = client.get(
        f"{BASE}/callback",
        params={"code": "code-1", "state": state},
        headers={"Cookie": f"{COOKIE_STATE}={cookie}", **DESDE_PREVIEW},
    )

    assert r.headers["location"] == f"{PREVIEW}/clientes"
    assert _cookies(r)[COOKIE_SESION].startswith(f"{COOKIE_SESION}=sellada-nueva;")


def test_callback_con_error_desde_preview_vuelve_al_login_de_la_preview(
    client, workos, preview
):
    r = client.get(
        f"{BASE}/callback",
        params={"code": "code-1", "state": "otro"},
        headers=DESDE_PREVIEW,
    )

    assert r.headers["location"] == f"{PREVIEW}/login?error=SOLICITUD_INVALIDA"
    assert COOKIE_SESION not in _cookies(r)


def test_logout_desde_preview_vuelve_al_login_de_la_preview(client, workos, preview):
    r = client.post(
        f"{BASE}/logout", headers=_con_sesion(origin=PREVIEW, **DESDE_PREVIEW)
    )

    assert r.status_code == 200
    assert f"return_to={PREVIEW}/login" in r.json()["logoutUrl"]


def test_logout_sin_sesion_desde_preview(client, workos, preview):
    r = client.post(f"{BASE}/logout", headers=DESDE_PREVIEW)

    assert r.json() == {"logoutUrl": f"{PREVIEW}/login"}


@pytest.mark.parametrize(
    ("origin", "cabeceras", "estado"),
    [
        (PREVIEW, DESDE_PREVIEW, 204),
        (FRONT_DEV, DESDE_PREVIEW, 204),
        (PREVIEW, {}, 403),
        (
            PREVIEW,
            {
                "x-forwarded-host": "pr-13-banking-platform-front.diegosebastia94.workers.dev"
            },
            403,
        ),
        ("https://evil.com", {"x-forwarded-host": "evil.com"}, 403),
    ],
)
def test_verificar_origen_con_preview(
    client, workos, preview, origin, cabeceras, estado
):
    r = client.post(f"{BASE}/refresh", headers=_con_sesion(origin=origin, **cabeceras))

    assert r.status_code == estado


# --- core/security.py --------------------------------------------------------------


def _app_con_roles() -> TestClient:
    rutas = APIRouter(route_class=ProblemDetailsRoute)

    @rutas.get("/solo-admin", dependencies=[Depends(require_roles("ADMIN"))])
    def solo_admin() -> dict[str, bool]:
        return {"ok": True}

    prueba = FastAPI()
    prueba.include_router(rutas)
    return TestClient(prueba)


def test_require_roles_403_sin_el_rol(workos):
    r = _app_con_roles().get("/solo-admin", headers=_con_sesion())

    assert r.status_code == 403
    assert r.json()["code"] == "SIN_PERMISO"


def test_require_roles_permite_con_el_rol(workos):
    workos.roles = ["org-admin"]

    r = _app_con_roles().get("/solo-admin", headers=_con_sesion())

    assert r.status_code == 200


def _app_con_permiso() -> TestClient:
    rutas = APIRouter(route_class=ProblemDetailsRoute)

    @rutas.post("/editar", dependencies=[Depends(require_permiso("prd-editar"))])
    def editar() -> dict[str, bool]:
        return {"ok": True}

    prueba = FastAPI()
    prueba.include_router(rutas)
    return TestClient(prueba)


def test_require_permiso_lo_decide_el_permiso_no_el_rol(workos):
    # Escribir depende del permiso de WorkOS: ADMIN sin él no pasa; CAJERO con él sí
    workos.roles, workos.permisos = ["org-admin"], ["prd-exportar"]
    r = _app_con_permiso().post("/editar", headers=_con_sesion())
    assert r.status_code == 403 and r.json()["code"] == "SIN_PERMISO"

    workos.roles, workos.permisos = ["org-cajero"], ["prd-editar"]
    assert _app_con_permiso().post("/editar", headers=_con_sesion()).status_code == 200


def test_require_permiso_rechaza_permisos_desconocidos():
    # Los permisos por módulo se retiraron de WorkOS: pedirlos es un error de código
    with pytest.raises(ValueError, match="productos:editar"):
        require_permiso("productos:editar")


def test_require_roles_rechaza_roles_desconocidos():
    with pytest.raises(ValueError, match="GERENTE"):
        require_roles("GERENTE")


def test_frontend_url_con_ruta_es_invalida(monkeypatch):
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:5173/app")
    get_settings.cache_clear()

    with pytest.raises(ValueError, match="FRONTEND_URL"):
        get_settings()


@pytest.mark.parametrize("autorizado", [False, True])
def test_invitado_solo_se_activa_despues_de_autorizar(monkeypatch, autorizado):
    from contextlib import contextmanager

    conn = object()
    activaciones = []

    @contextmanager
    def transaccion():
        try:
            yield conn
        except service._InvitadoNoAutorizado:
            activaciones.clear()
            raise

    monkeypatch.setattr(
        service,
        "get_engine",
        lambda _: SimpleNamespace(begin=transaccion),
    )
    monkeypatch.setattr(service.repository, "invitado_para_ingreso", lambda *_: 123)
    monkeypatch.setattr(
        service.repository,
        "activar_invitado",
        lambda *args: not activaciones.append(args),
    )
    monkeypatch.setattr(service.repository, "registrar_acceso", lambda *_: None)
    monkeypatch.setattr(service, "_auditar", lambda *_: None)
    resultado = service._vincular(
        "user_qa",
        "Invitado@Example.com",
        True,
        None,
        lambda conexion, id_usuario: (
            autorizado and conexion is conn and id_usuario == 123
        ),
    )
    assert resultado is autorizado
    assert activaciones == (
        [(conn, "user_qa", "invitado@example.com")] if autorizado else []
    )


@pytest.mark.parametrize(
    ("minutos", "horas", "esperado"),
    [
        (14, 7, None),
        (15, 7, "Inactividad"),
        (1, 8, "Maximo"),
        (15, 8, "Maximo"),
    ],
)
def test_limites_locales_de_sesion(minutos, horas, esperado):
    from datetime import UTC, datetime, timedelta

    from app.modules.auth.sesiones import motivo_limite

    ahora = datetime(2026, 12, 15, tzinfo=UTC)
    assert (
        motivo_limite(
            ahora - timedelta(hours=horas),
            ahora - timedelta(minutes=minutos),
            ahora,
            15,
            8,
        )
        == esperado
    )


def test_cookie_password_invalida(monkeypatch):
    monkeypatch.setenv("WORKOS_COOKIE_PASSWORD", "no-es-fernet")
    get_settings.cache_clear()
    workos_client.get_cookie_password.cache_clear()

    with pytest.raises(RuntimeError, match="Fernet"):
        workos_client.get_cookie_password()


@pytest.mark.parametrize(
    "agencia,status", [(None, 403), ("001", 403), ("002", 409), ("1", 409)]
)
def test_precondicion_agencia_no_concede_permisos(client, workos, agencia, status):
    headers = _con_sesion(Origin=FRONT)
    if agencia is not None:
        headers["X-Agencia-Contexto"] = agencia
    r = client.post("/api/v1/usuarios", headers=headers, json={})
    assert r.status_code == status
    if status == 409:
        assert r.json()["code"] == "CONTEXTO_AGENCIA_DESACTUALIZADO"


def test_token_recien_emitido_con_reloj_local_atrasado_es_valido(monkeypatch):
    # El reloj local va 2 s detrás de WorkOS: el iat del token queda "en el futuro"
    from cryptography.hazmat.primitives.asymmetric import rsa

    monkeypatch.setenv("WORKOS_API_KEY", "sk_test_prueba")
    monkeypatch.setenv("WORKOS_CLIENT_ID", "client_prueba")
    get_settings.cache_clear()
    workos_client.get_workos.cache_clear()
    llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ahora = int(time.time())
    token = pyjwt.encode(
        {"sid": "session_1", "iat": ahora + 2, "exp": ahora + 300},
        llave,
        algorithm="RS256",
    )
    clave = workos_client.get_cookie_password()
    usuario = _usuario().model_dump(mode="json")
    try:
        gestion = workos_client.get_workos().user_management
        sellada = gestion.load_sealed_session(
            sealed_session=Fernet(clave)
            .encrypt(json.dumps({"access_token": token, "user": usuario}).encode())
            .decode(),
            cookie_password=clave,
        )
        monkeypatch.setattr(
            sellada,
            "jwks",
            SimpleNamespace(
                get_signing_key_from_jwt=lambda _t: SimpleNamespace(
                    key=llave.public_key()
                )
            ),
        )

        resultado = sellada.authenticate()
    finally:
        workos_client.get_workos.cache_clear()

    assert workos_client.JWT_LEEWAY >= 2
    assert resultado.authenticated is True
    assert resultado.session_id == "session_1"


@pytest.mark.parametrize(
    ("sesion", "efectivos", "agencias", "codigo"),
    [
        (False, True, ("001",), "SIN_PERMISO"),
        (True, False, ("001",), "SIN_PERMISO"),
        (True, True, ("002",), "SOLICITUD_NO_ENCONTRADA"),
        (True, True, ("001",), "NIVEL_INSUFICIENTE"),
        (True, True, ("001",), "APROBADOR_IGUAL_CREADOR"),
        (True, True, ("001",), "APROBADOR_ES_DEUDOR"),
        (True, True, ("001",), "APROBADOR_ES_GARANTE"),
    ],
)
def test_e906_resolucion_autoriza_con_workos_vigente(
    client, workos, monkeypatch, sesion, efectivos, agencias, codigo
):
    from unittest.mock import MagicMock

    from app.core.database.db import cooperativa
    from app.modules.aprobaciones import identidad
    from app.modules.creditos import resolucion

    permiso = resolucion.PERMISO
    slug = "org-aprobador-credito"
    workos.roles = [slug]
    workos.permisos = [permiso] if sesion else []
    cliente = SimpleNamespace(
        user_management=SimpleNamespace(
            list_organization_memberships=lambda **_: [
                SimpleNamespace(roles=[{"slug": slug}])
            ],
        ),
        authorization=SimpleNamespace(
            get_organization_role=lambda *_: SimpleNamespace(
                permissions=[permiso] if efectivos else []
            ),
        ),
    )
    monkeypatch.setattr(identidad, "get_workos", lambda: cliente)
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.all.return_value = [
        {"UsuarioID": 1, "Estado": "Activo", "Nombres": "", "Apellidos": ""}
    ]
    monkeypatch.setattr(identidad, "motor", lambda _: conn)
    conn.connect.return_value.__enter__.return_value = conn
    monkeypatch.setattr(identidad, "asignaciones", lambda *_: agencias)
    monkeypatch.setenv("E104_PERMISO_APROBAR_ROLES", "")
    monkeypatch.setenv("E104_RECUPERAR_CORREO", "false")
    monkeypatch.setattr(
        "app.modules.auth.politica_roles.vigente",
        lambda: SimpleNamespace(niveles={"APROBADOR_CREDITO": 1}),
    )
    monkeypatch.setattr(
        resolucion,
        "solicitud_en_revision",
        lambda *_: {
            "IdSolicitud": 7,
            "CreadoPor": 1 if codigo == "APROBADOR_IGUAL_CREADOR" else 2,
            "Identificacion": "ACTOR-QA"
            if codigo == "APROBADOR_ES_DEUDOR"
            else "DEUDOR-QA",
            "IdGarante": None,
            "Monto": 100,
        },
    )
    monkeypatch.setattr(
        resolucion.expediente, "documento_operador", lambda _: "ACTOR-QA"
    )
    fijar(monkeypatch, 2, 1)
    negocio = MagicMock()
    negocio.execute.return_value.all.return_value = (
        [("ACTOR-QA", None)] if codigo == "APROBADOR_ES_GARANTE" else []
    )
    negocio.execute.return_value.mappings.return_value.one_or_none.return_value = None
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: negocio)
    respuesta = client.post(
        "/api/v1/creditos/solicitudes/7/resolucion",
        headers=_con_sesion(Origin=FRONT),
        json={"decision": "APROBAR", "observacion": "QA"},
    )
    assert respuesta.status_code == (
        404 if codigo == "SOLICITUD_NO_ENCONTRADA" else 403
    )
    assert respuesta.json()["code"] == codigo
    assert respuesta.headers["X-Request-Id"]
    assert not any(
        "INSERT" in str(llamada.args[0]) or "UPDATE" in str(llamada.args[0])
        for llamada in negocio.execute.call_args_list
    )


@pytest.mark.parametrize(
    "caso",
    [
        "passkey",
        "excepcion",
        "revocada",
        "sso",
        "expirada",
        "sin_permiso",
        "sin_mfa",
        "otra_solicitud",
    ],
)
def test_integracion_seg009(client, workos, monkeypatch, eventos_auditados, caso):
    import time
    from unittest.mock import MagicMock, Mock

    from workos.session import Session

    from app.modules.auth import acceso_personal
    from app.modules.auth import mfa_personal as politica

    monkeypatch.setenv("PERSONAL_MFA_OBLIGATORIO", "true")
    monkeypatch.setenv("PERSONAL_ROLES_EXCEPCION_AUTHKIT", "CAJERO")
    get_settings.cache_clear()
    monkeypatch.setattr(politica.personal, "verificar", workos.verificar_personal)
    monkeypatch.setattr(acceso_personal, "vigente", lambda *_: True)
    registro = Mock(return_value=True)
    monkeypatch.setattr(acceso_personal, "registrar_ingreso", registro)
    monkeypatch.setattr(politica, "admite_excepcion", lambda *_: caso != "sin_permiso")
    base = MagicMock()
    consulta = base.connect.return_value.__enter__.return_value.scalar
    consulta.side_effect = [
        None if caso == "expirada" else 71,
        {"otra_solicitud": 72, "revocada": None}.get(caso, 71),
    ]
    monkeypatch.setattr(politica, "get_engine", lambda *_: base)
    token = {
        "auth_time": int(time.time()),
        "client_id": get_settings().workos_client_id,
        "sid": "session_1",
        "sub": "user_1",
        "org_id": "org_1",
    }
    monkeypatch.setattr(politica.personal, "_token", lambda _: token)
    workos.sellada_login = Session.seal_data(
        {"access_token": "prueba"}, workos_client.get_cookie_password()
    )
    original = workos.authenticate_with_code

    def canjear(**kwargs):
        ingreso = original(**kwargs)
        ingreso.authentication_method = {
            "passkey": "Passkey",
            "sin_mfa": None,
            "sso": "SSO",
        }.get(caso, "Password")
        ingreso.organization_id = "org_1"
        ingreso.impersonator = None
        return ingreso

    monkeypatch.setattr(workos, "authenticate_with_code", canjear)

    def cargar(*, sealed_session, cookie_password):
        if (
            Session.unseal_data(sealed_session, cookie_password).get("access_token")
            == "prueba"
        ):
            workos.sesiones[sealed_session] = "vigente"
        return _Sesion(workos, sealed_session)

    monkeypatch.setattr(workos, "load_sealed_session", cargar)
    state, cookie = _iniciar(client)
    r = _callback(client, cookie, code="code-1", state=state)
    assert r.status_code == 302
    assert r.headers["x-request-id"]
    assert "__Host-seg009" not in r.cookies
    assert "mfa=totp" not in r.headers["location"]
    if caso in {"sin_permiso", "sin_mfa", "sso", "expirada"}:
        registro.assert_not_called()
        assert COOKIE_SESION not in r.cookies
        assert eventos_auditados[-1].resultado == "Fallido"
        return
    assert r.headers["location"] == f"{FRONT}/clientes"
    registro.assert_called_once()
    assert registro.call_args.kwargs["solicitud_mfa"] == (
        None if caso == "passkey" else 71
    )
    assert eventos_auditados[-1].resultado == "Exitoso"
    assert "TOTP" not in eventos_auditados[-1].descripcion
    sesion = security.validar_sesion(r.cookies[COOKIE_SESION])
    assert (sesion is not None) == (caso not in {"revocada", "otra_solicitud"})
    if caso == "passkey":
        consulta.assert_not_called()
    else:
        assert consulta.call_count == 2


@pytest.mark.parametrize("invitado", [None, 7])
def test_ingreso_solo_bloquea_filas_si_hay_invitacion_pendiente(invitado):
    from app.modules.auth import repository

    conn = MagicMock()
    conn.scalar.return_value = invitado

    assert repository.invitado_para_ingreso(conn, "user_1", "a@b.test") == invitado

    consultas = [str(c.args[0]) for c in conn.scalar.call_args_list]
    assert "UPDLOCK" not in consultas[0]
    assert len(consultas) == (1 if invitado is None else 2)
    assert all("UPDLOCK" in c for c in consultas[1:])
