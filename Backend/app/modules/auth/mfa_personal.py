"""Señales de Hosted AuthKit. Ninguna de ellas concede acceso por sí sola."""

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256

from sqlalchemy import text
from workos.session import Session
from workos.types.user_management.authentication_response import AuthenticationResponse

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.security import mfa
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
            for r in get_settings().personal_roles_excepcion_totp.split(",")
            if r.strip()
        )
    if not roles or "ADMIN" in roles or not roles <= habilitados:
        return False
    if not get_settings().e104_politica_roles_activa:
        return False
    politica = politica_roles.vigente()
    return (
        roles <= politica.excepcion_totp
        and not roles.intersection(politica.privilegiados)
        and roles <= set(politica.niveles)
    )


def excepcion_totp_vigente(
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
              AND p.HashContenido=a.HashContenido AND p.CodigoTransaccion=a.CodigoTransaccion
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
        if solicitud and decision is not None:
            decision.solicitud = int(solicitud)
        return bool(solicitud)


@dataclass(frozen=True, repr=False)
class Confirmacion:
    solicitud: int
    factor: str
    desafio: str
    comprobante: str
    codigo: str


class RequiereTotp(Exception):
    def __init__(self, pendiente: str):
        super().__init__("MFA_PENDIENTE")
        self.pendiente = pendiente


def _recurso(u: Usuario, solicitud: int, factor: str) -> str:
    return f"{get_settings().workos_client_id}:{entidad.id_actual()}:{u.id_organizacion}:{solicitud}:{factor}"


def _iniciar(u: Usuario, sellada: str, solicitud: int) -> None:
    from app.modules.auth.acceso_personal import vigente

    inicio = personal._token(sellada)["auth_time"]
    if not vigente(u, inicio):
        return
    factores = mfa.factores_totp(u)
    if len(factores) != 1:
        return
    factor = factores[0]
    reto = mfa.pedir_desafio(u, "SEG009", _recurso(u, solicitud, factor))
    clave = get_cookie_password()
    pendiente = Session.seal_data(
        {
            "pendiente": Session.unseal_data(sellada, clave),
            "s": solicitud,
            "f": factor,
            "d": reto.id_desafio,
            "c": reto.comprobante,
        },
        clave,
    )
    if len(pendiente) > 3950:
        raise problema(503, "MFA_NO_DISPONIBLE", "No se pudo iniciar la verificación.")
    raise RequiereTotp(pendiente)


def _vinculo(token: dict) -> str:
    import json

    return sha256(
        json.dumps(
            [token[k] for k in ("sub", "sid", "org_id", "client_id", "auth_time")]
        ).encode()
    ).hexdigest()


def marcar(sellada: str, factor: str | None) -> str:
    clave = get_cookie_password()
    datos = Session.unseal_data(sellada, clave)
    datos["seg009"] = [factor or "Passkey", _vinculo(personal._token(sellada))]
    return Session.seal_data(datos, clave)


def renovar(anterior: str, nueva: str) -> str | None:
    import jwt
    from cryptography.fernet import InvalidToken

    try:
        original = Session.unseal_data(anterior, get_cookie_password())
        metodo, vinculo = original["seg009"]
        if (
            not metodo
            or not isinstance(metodo, str)
            or vinculo != _vinculo(personal._token(nueva))
        ):
            return None
        return marcar(nueva, metodo)
    except (InvalidToken, ValueError, TypeError, KeyError, jwt.PyJWTError):
        return None


def permite(
    u: Usuario,
    inicio: int,
    sellada: str,
    ingreso: AuthenticationResponse | Confirmacion | None,
    token: dict,
    decision: personal.DecisionMfa | None,
) -> bool:
    if not (u.id_usuario and u.id_organizacion and u.id_sesion and sellada and u.roles):
        return False
    if ingreso is None:
        metodo, vinculo = Session.unseal_data(sellada, get_cookie_password())["seg009"]
        if vinculo != _vinculo(token):
            return False
        if metodo == "Passkey":
            return True
        return bool(
            isinstance(metodo, str)
            and metodo
            and excepcion_totp_vigente(u, inicio, False)
            and metodo in mfa.factores_totp(u)
        )
    if not isinstance(ingreso, Confirmacion):
        if canje_reciente(u, sellada, ingreso):
            return True
        if not canje_reciente(u, sellada, ingreso, "Password"):
            return False
    if (
        decision is None
        or not 0 <= time.time() - inicio <= 300
        or not excepcion_totp_vigente(u, inicio, True, decision=decision)
    ):
        return False
    if not decision.solicitud:
        return False
    if not isinstance(ingreso, Confirmacion):
        _iniciar(u, sellada, decision.solicitud)
        return False
    return ingreso.solicitud == decision.solicitud and mfa.verificar(
        u,
        "SEG009",
        _recurso(u, ingreso.solicitud, ingreso.factor),
        ingreso.desafio,
        ingreso.comprobante,
        ingreso.codigo,
        factor_esperado=ingreso.factor,
    )
