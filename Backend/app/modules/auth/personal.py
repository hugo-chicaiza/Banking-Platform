"""SEG-012. Antigüedad y vigencia de la sesión validada por AuthKit."""

import json
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.security.auth import Usuario
from app.integrations.workos_client import get_cookie_password, get_workos


@lru_cache(maxsize=4)
def _llaves(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, timeout=5)


_cache: dict[str, tuple[float, str]] = {}
_guardia = Lock()


def _emisor(cliente: str, configurado: str) -> str:
    """El origen de discovery y de las JWKS nunca procede de la cookie."""
    try:
        if configurado:
            return _https(configurado)
        if not re.fullmatch(r"client_[a-zA-Z0-9_-]{1,128}", cliente):
            raise ValueError
        with _guardia:
            ahora = time.monotonic()
            hasta, valor = _cache.get(cliente, (0, ""))
            if ahora < hasta:
                return valor
            respuesta = httpx.get(
                f"https://api.workos.com/user_management/{cliente}/.well-known/openid-configuration",
                timeout=4,
                follow_redirects=False,
            )
            respuesta.raise_for_status()
            valor = _https(respuesta.json()["issuer"])
            _cache[cliente] = (ahora + 3600, valor)
            return valor
    except (ValueError, TypeError, KeyError, httpx.HTTPError):
        raise problema(
            503,
            "AUTENTICACION_NO_DISPONIBLE",
            "No se pudo verificar el emisor de AuthKit.",
        ) from None


def _https(valor: str) -> str:
    if not isinstance(valor, str) or any(c.isspace() for c in valor):
        raise ValueError
    url = urlsplit(valor)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or url.port not in (443, None)
    ):
        raise ValueError
    return valor


def _token(sellada: str) -> dict[str, Any]:
    cfg = get_settings()
    token = json.loads(Fernet(get_cookie_password()).decrypt(sellada.encode()))[
        "access_token"
    ]
    llave = _llaves(
        get_workos().user_management.get_jwks_url()
    ).get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token,
        llave.key,
        algorithms=["RS256"],
        issuer=_emisor(cfg.workos_client_id, cfg.workos_issuer),
        audience=cfg.workos_client_id,
        options={
            "require": [
                "iss",
                "exp",
                "iat",
                "auth_time",
                "client_id",
                "sid",
                "sub",
                "org_id",
            ],
            "verify_aud": False,
        },
    )
    if "aud" in claims and claims["aud"] != cfg.workos_client_id:
        raise jwt.InvalidAudienceError()
    return claims


@dataclass
class DecisionMfa:
    solicitud: int | None = None


def _bloqueado_al_ingresar(u: Usuario, inicio: int) -> bool:
    """Solo en el callback: una petición con sesión no consulta los eventos de WorkOS."""
    from app.modules.auth.acceso_personal import vigente
    from app.modules.auth.control_personal import anotar_bloqueo, en_callback
    from app.modules.auth.fallos_personal import comprobar_ingreso

    if not en_callback() or not comprobar_ingreso(u.id_usuario) or vigente(u, inicio):
        return False
    # Hasta aquí todo lo demás era válido. El corte lo puso este mismo bloqueo, así que
    # el aviso se consulta con la hora actual y no con la del ingreso.
    anotar_bloqueo(u, int(time.time()) + 1)
    return True


def verificar(
    u: Usuario,
    sellada: str,
    ingreso: Any = None,
    *,
    decision: DecisionMfa | None = None,
) -> bool:
    """No inferir factores a partir de la fecha ni del método de acceso."""
    from app.modules.auth.acceso_personal import vigente

    try:
        token = _token(sellada)
        inicio = token["auth_time"]
        coincide = (
            token["sub"] == u.id_usuario
            and token["sid"] == u.id_sesion
            and token["org_id"] == u.id_organizacion
            and token["client_id"] == get_settings().workos_client_id
            and type(inicio) is int
            and 0 <= time.time() - inicio < 43200
        )
        if not coincide:
            return False
        if get_settings().personal_mfa_obligatorio:
            from app.modules.auth.mfa_personal import permite

            if not permite(u, inicio, sellada, ingreso, token, decision):
                return False
        if vigente(u, inicio):
            return not _bloqueado_al_ingresar(u, inicio)
        if u.id_organizacion and time.time() - inicio <= 300:
            from app.modules.auth.control_personal import acreditar, anotar_bloqueo

            acreditar(u, inicio)
            anotar_bloqueo(u, inicio)
        return False
    except (jwt.PyJWKClientConnectionError, SQLAlchemyError):
        raise problema(
            503, "AUTENTICACION_NO_DISPONIBLE", "No se pudo verificar la sesión."
        ) from None
    except (InvalidToken, ValueError, TypeError, KeyError, jwt.PyJWTError):
        return False
