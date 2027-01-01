"""Verificación de la firma y límites de la sesión, con el SDK real de WorkOS y sin red.

Solo se simulan la llave pública (JWKS), la base de datos y la renovación.
"""

import json
import time
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWKClient
from workos import WorkOSClient
from workos.types.user_management.session import (
    RefreshWithSessionCookieErrorResponse,
)

from app.core.config.settings import get_settings
from app.core.security import auth as security
from app.modules.auth import sesiones

INICIO = int(time.time())
CLAVE = Fernet.generate_key().decode()
AHORA = datetime(2026, 12, 15, 12, tzinfo=UTC)
LLAVE_WORKOS = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTRA_LLAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def proveedor(monkeypatch):
    monkeypatch.setenv("WORKOS_ORGANIZATION_ID", "org_1")
    from app.modules.auth import personal

    monkeypatch.setenv("WORKOS_CLIENT_ID", "client_x")
    monkeypatch.setenv("WORKOS_ISSUER", "https://issuer.test")
    monkeypatch.setattr(personal, "get_cookie_password", lambda: CLAVE)
    monkeypatch.setattr(personal, "get_workos", lambda: cliente)
    monkeypatch.setattr("app.modules.auth.acceso_personal.vigente", lambda *_: True)
    get_settings.cache_clear()
    cliente = WorkOSClient(api_key="sk_test_x", client_id="client_x")
    monkeypatch.setattr(security, "get_workos", lambda: cliente)
    monkeypatch.setattr(security, "get_cookie_password", lambda: CLAVE)
    monkeypatch.setattr(
        PyJWKClient,
        "get_signing_key_from_jwt",
        lambda _self, _token: SimpleNamespace(key=LLAVE_WORKOS.public_key()),
    )
    monkeypatch.setattr(
        security,
        "_renovar",
        lambda _sellada: RefreshWithSessionCookieErrorResponse(
            authenticated=False, reason="invalid_grant"
        ),
    )
    security._revocadas.clear()
    yield
    security._revocadas.clear()
    get_settings.cache_clear()


def _cookie(llave=LLAVE_WORKOS, algoritmo="RS256", **claims):
    token = jwt.encode(
        {
            "sid": "session_firma",
            "auth_time": INICIO,
            "iss": "https://issuer.test",
            "client_id": "client_x",
            "sub": "user_1",
            "org_id": "org_1",
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
            **claims,
        },
        llave,
        algorithm=algoritmo,
    )
    usuario = {
        "object": "user",
        "id": "user_1",
        "email": "persona@example.com",
        "email_verified": True,
        "created_at": "2026-11-01T00:00:00Z",
        "updated_at": "2026-11-01T00:00:00Z",
    }
    datos = {"access_token": token, "refresh_token": "r", "user": usuario}
    return Fernet(CLAVE).encrypt(json.dumps(datos).encode()).decode()


class _Actividad:
    """Fila de Seguridad.SesionActividad en memoria."""

    def __init__(self, fila):
        self.fila = fila

    def begin(self):
        return nullcontext(self)

    def execute(self, consulta, _params=None):
        sql = str(consulta)
        if "SYSUTCDATETIME" in sql:
            return SimpleNamespace(scalar_one=lambda: AHORA)
        return SimpleNamespace(one_or_none=lambda: self.fila)


def _base(monkeypatch, *, inactivo_min, edad_h):
    """Límites configurados: 15 minutos sin actividad y 8 horas en total."""
    fila = SimpleNamespace(
        InicioUTC=AHORA - timedelta(hours=edad_h),
        UltimaActividadUTC=AHORA - timedelta(minutes=inactivo_min),
        MotivoVencimiento=None,
    )
    invalidadas = []
    parametros = {"SES_INACTIVIDAD_MIN": 15, "SES_DURACION_MAX_H": 8}
    monkeypatch.setattr(
        sesiones,
        "get_engine",
        lambda base: (
            SimpleNamespace(connect=lambda: nullcontext(None))
            if base == "cooperativa"
            else _Actividad(fila)
        ),
    )
    monkeypatch.setattr(sesiones, "valor", lambda _c, clave, _f: parametros[clave])
    monkeypatch.setattr(
        sesiones.repository,
        "invalidar_sesion",
        lambda _conn, _huella, motivo: invalidadas.append(motivo),
    )
    monkeypatch.setattr(security, "sesion_invalidada", lambda _sid: bool(invalidadas))
    monkeypatch.setattr(security, "_recordar_cierre", lambda _sid: None)
    return invalidadas


# REQ asvs 6.8.2
# REQ asvs 7.2.1
@pytest.mark.parametrize(
    ("llave", "algoritmo"),
    [(OTRA_LLAVE, "RS256"), (None, "none")],
    ids=["otra-llave", "sin-firma"],
)
def test_token_sin_firma_valida_no_abre_sesion(monkeypatch, llave, algoritmo):
    _base(monkeypatch, inactivo_min=1, edad_h=1)

    assert security.validar_sesion(_cookie()) is not None
    assert security.validar_sesion(_cookie(llave, algoritmo)) is None


# REQ asvs 7.3.1
# REQ asvs 7.3.2
# REQ asvs 7.4.1
@pytest.mark.parametrize(
    ("inactivo_min", "edad_h", "motivo"),
    [(15, 1, "Inactividad"), (1, 8, "Maximo")],
)
def test_sesion_vencida_no_vuelve_a_servir(monkeypatch, inactivo_min, edad_h, motivo):
    invalidadas = _base(monkeypatch, inactivo_min=inactivo_min, edad_h=edad_h)
    cookie = _cookie()

    assert security.validar_sesion(cookie) is None
    assert invalidadas == [motivo]
    security._revocadas.clear()
    assert security.validar_sesion(cookie) is None


# REQ asvs 9.2.1
def test_validez_temporal_token(monkeypatch):
    _base(monkeypatch, inactivo_min=1, edad_h=1)
    ahora = int(time.time())
    assert security.validar_sesion(_cookie(nbf=ahora - 60)) is not None
    assert security.validar_sesion(_cookie(nbf=ahora + 120)) is None
    assert security.validar_sesion(_cookie(exp=ahora - 120)) is None


# REQ asvs 9.2.3
def test_destinatario_y_emisor_del_token(monkeypatch):
    from app.modules.auth import personal

    _base(monkeypatch, inactivo_min=1, edad_h=1)
    assert security.validar_sesion(_cookie()) is not None
    assert security.validar_sesion(_cookie(client_id="client_otro")) is None
    assert security.validar_sesion(_cookie(iss="https://otro.test")) is None
    with pytest.raises(jwt.InvalidAudienceError):
        personal._token(_cookie(aud="client_otro"))
    assert personal._token(_cookie(aud="client_x"))["client_id"] == "client_x"


def test_acreditar_solo_con_autenticacion_reciente_firmada(monkeypatch):
    from app.modules.auth import control_personal, personal

    u = security.Usuario("user_1", "session_firma", "org_1", "", "", (), ())
    marcas = []
    monkeypatch.setattr("app.modules.auth.acceso_personal.vigente", lambda *_: False)
    monkeypatch.setattr(control_personal, "acreditar", lambda _, t: marcas.append(t))
    ahora = int(time.time())
    for cookie in (
        _cookie(llave=OTRA_LLAVE),
        _cookie(org_id="org_2"),
        _cookie(auth_time=ahora - 301),
        _cookie(auth_time=ahora),
    ):
        assert not personal.verificar(u, cookie)
    assert marcas == [ahora]
