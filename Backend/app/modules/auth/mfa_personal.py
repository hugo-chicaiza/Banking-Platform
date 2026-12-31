"""Señales de Hosted AuthKit. Ninguna de ellas concede acceso por sí sola."""

import time
from datetime import UTC, datetime
from hashlib import sha256

from sqlalchemy import text
from workos.session import Session
from workos.types.user_management.authentication_response import AuthenticationResponse

from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.security.auth import Usuario
from app.integrations.workos_client import get_cookie_password
from app.modules.auth import personal, politica_roles


def canje_reciente(
    u: Usuario, sellada: str, ingreso: AuthenticationResponse, metodo: str = "Passkey"
) -> bool:
    """Solo en el canje del servidor. No acredita hardware ni sustituye la política."""
    if not (
        sellada
        and u.id_sesion
        and u.id_usuario
        and u.id_organizacion
        and ingreso.sealed_session == sellada
        and ingreso.authentication_method == metodo
        and ingreso.impersonator is None
        and ingreso.user.id == u.id_usuario
        and ingreso.organization_id == u.id_organizacion
    ):
        return False
    claims = personal._token(sellada)
    inicio = claims.get("auth_time")
    return (
        claims.get("sid") == u.id_sesion
        and claims.get("sub") == u.id_usuario
        and claims.get("org_id") == u.id_organizacion
        and claims.get("client_id") == get_settings().workos_client_id
        and type(inicio) is int
        and 0 <= time.time() - inicio <= 300
    )


def admite_excepcion(
    roles: set[str], habilitados: frozenset[str] | None = None
) -> bool:
    if habilitados is None:
        habilitados = frozenset(
            r.strip()
            for r in get_settings().personal_roles_excepcion_authkit.split(",")
            if r.strip()
        )
    if not roles or "ADMIN" in roles or not roles <= habilitados:
        return False
    config = politica_roles.institucional()
    politica = config.politica
    if not config.activa or politica is None:
        return False
    return (
        roles <= politica.excepcion_authkit
        and not roles.intersection(politica.privilegiados)
        and roles <= set(politica.niveles)
    )


def excepcion_authkit_vigente(
    u: Usuario,
    inicio: int,
    nuevo: bool,
    *,
    decision: personal.DecisionMfa | None = None,
    roles_habilitados: frozenset[str] | None = None,
) -> bool:
    """La autorización temporal no sustituye la verificación del código."""
    if not admite_excepcion(set(u.roles), roles_habilitados):
        return False
    with get_engine("seguridad").connect() as conn:
        solicitud = conn.scalar(
            text("""
            SELECT u.SolicitudMfa FROM Organizacion.Usuarios u
            JOIN Seguridad.SolicitudAprobacion a ON a.IdEntidad=u.IdEntidad
              AND a.IdSolicitud=u.SolicitudMfa AND a.IdOrganizacion=:org
              AND a.CodigoTransaccion='SEG-MFA-EXCEPCION' AND a.Estado='Ejecutada'
              AND a.IdObjetivo=CONVERT(varchar(60),u.UsuarioID)
              AND a.IdEncargo IS NULL AND a.SolicitadoPor<>a.ResueltoPor
              AND a.IdInternoSolicitante<>a.IdInternoResolutor
              AND u.UsuarioID NOT IN (a.IdInternoSolicitante,a.IdInternoResolutor)
            JOIN Seguridad.AprobacionAplicada p ON p.IdEntidad=a.IdEntidad
              AND p.IdSolicitud=a.IdSolicitud AND p.IdOrganizacion=a.IdOrganizacion
              AND p.HashContenido=a.HashContenido AND p.CodigoTransaccion COLLATE Latin1_General_100_BIN2=a.CodigoTransaccion
            WHERE u.IdEntidad=:e AND u.KeyUsuario=:k AND u.Estado='Activo'
              AND u.SolicitudMfa IS NOT NULL AND LEN(u.ControlesMfa)>=20
              AND u.ExcepcionMfaDesdeUTC<=:fecha AND u.ExcepcionMfaHasta>SYSUTCDATETIME()
              AND u.ExcepcionMfaHasta<=DATEADD(hour,24,u.ExcepcionMfaDesdeUTC)
              AND (u.CortePersonalUTC IS NULL OR u.CortePersonalUTC<u.ExcepcionMfaDesdeUTC)
              AND (:nuevo=1 OR EXISTS (
                SELECT 1 FROM Seguridad.SesionPersonal s WHERE s.IdEntidad=u.IdEntidad
                  AND s.UsuarioID=u.UsuarioID AND s.Huella=:h
                  AND s.SolicitudMfa=u.SolicitudMfa))
        """),
            {
                "e": entidad.id_actual(),
                "org": u.id_organizacion,
                "k": u.id_usuario,
                "fecha": datetime.fromtimestamp(inicio, UTC).replace(tzinfo=None),
                "nuevo": int(nuevo),
                "h": sha256(u.id_sesion.encode()).digest(),
            },
        )
        if type(solicitud) is not int or solicitud <= 0:
            return False
        if decision is not None:
            decision.solicitud = int(solicitud)
        return True


def _vinculo(token: dict) -> str:
    import json

    return sha256(
        json.dumps(
            [token[k] for k in ("sub", "sid", "org_id", "client_id", "auth_time")]
        ).encode()
    ).hexdigest()


def marcar(sellada: str, solicitud: int | None) -> str:
    clave = get_cookie_password()
    datos = Session.unseal_data(sellada, clave)
    datos["seg009_authkit"] = [solicitud, _vinculo(personal._token(sellada))]
    return Session.seal_data(datos, clave)


def renovar(anterior: str, nueva: str) -> str | None:
    import jwt
    from cryptography.fernet import InvalidToken

    try:
        original = Session.unseal_data(anterior, get_cookie_password())
        solicitud, vinculo = original["seg009_authkit"]
        if (
            solicitud is not None and (type(solicitud) is not int or solicitud <= 0)
        ) or vinculo != _vinculo(personal._token(nueva)):
            return None
        return marcar(nueva, solicitud)
    except (InvalidToken, ValueError, TypeError, KeyError, jwt.PyJWTError):
        return None


def permite(
    u: Usuario,
    inicio: int,
    sellada: str,
    ingreso: AuthenticationResponse | None,
    token: dict,
    decision: personal.DecisionMfa | None,
) -> bool:
    """SEG-009. La sesión conserva la decisión local, sin inferir un factor individual."""
    if not (u.id_usuario and u.id_organizacion and u.id_sesion and sellada and u.roles):
        return False
    if ingreso is not None:
        if canje_reciente(u, sellada, ingreso):
            return True
        return (
            decision is not None
            and canje_reciente(u, sellada, ingreso, "Password")
            and excepcion_authkit_vigente(u, inicio, True, decision=decision)
        )
    solicitud, vinculo = Session.unseal_data(sellada, get_cookie_password())[
        "seg009_authkit"
    ]
    if vinculo != _vinculo(token):
        return False
    if solicitud is None:
        return True
    actual = personal.DecisionMfa()
    return (
        type(solicitud) is int
        and solicitud > 0
        and excepcion_authkit_vigente(u, inicio, False, decision=actual)
        and actual.solicitud == solicitud
    )
