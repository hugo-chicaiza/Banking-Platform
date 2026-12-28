"""SEG-012. Antigüedad y vigencia de la sesión validada por AuthKit."""

import json
import time
from functools import lru_cache
from typing import Any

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


def _token(sellada: str) -> dict[str, Any]:
    cfg = get_settings()
    if not cfg.workos_issuer:
        raise problema(
            503, "AUTENTICACION_NO_DISPONIBLE", "Configure el emisor de AuthKit."
        )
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
        issuer=cfg.workos_issuer,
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


def verificar(u: Usuario, sellada: str) -> bool:
    """No inferir factores a partir de la fecha ni del método de acceso."""
    from app.modules.auth.acceso_personal import vigente

    try:
        token = _token(sellada)
        inicio = token["auth_time"]
        return (
            token["sub"] == u.id_usuario
            and token["sid"] == u.id_sesion
            and token["org_id"] == u.id_organizacion
            and token["client_id"] == get_settings().workos_client_id
            and type(inicio) is int
            and 0 <= time.time() - inicio < 43200
            and vigente(u, inicio)
        )
    except (jwt.PyJWKClientConnectionError, SQLAlchemyError):
        raise problema(
            503, "AUTENTICACION_NO_DISPONIBLE", "No se pudo verificar la sesión."
        ) from None
    except (InvalidToken, ValueError, TypeError, KeyError, jwt.PyJWTError):
        return False
