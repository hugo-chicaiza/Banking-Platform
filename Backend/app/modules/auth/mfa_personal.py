"""Señales de Hosted AuthKit. Ninguna de ellas concede acceso por sí sola."""

import time
from datetime import UTC, datetime
from hashlib import sha256

from sqlalchemy import text
from workos.types.user_management.authentication_response import AuthenticationResponse

from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.security.auth import Usuario
from app.modules.auth import personal, politica_roles


def ingreso_con_passkey(
    u: Usuario, sellada: str, ingreso: AuthenticationResponse
) -> bool:
    """Solo en el canje del servidor. No acredita hardware ni sustituye la política."""
    if not (
        sellada
        and u.id_sesion
        and u.id_usuario
        and u.id_organizacion
        and ingreso.sealed_session == sellada
        and ingreso.authentication_method == "Passkey"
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
            for r in get_settings().personal_roles_excepcion_passkey.split(",")
            if r.strip()
        )
    if not roles or "ADMIN" in roles or not roles <= habilitados:
        return False
    politica = politica_roles.vigente()
    return not roles.intersection(politica.privilegiados) and roles <= set(
        politica.niveles
    )


def excepcion_hardware_vigente(
    u: Usuario,
    inicio: int,
    sellada: str,
    ingreso: AuthenticationResponse | None,
    *,
    roles_habilitados: frozenset[str] | None = None,
) -> bool:
    """Consultar solo tras acreditar MFA y verificar el esquema de la entidad."""
    if not admite_excepcion(set(u.roles), roles_habilitados):
        return False
    if ingreso is not None and not ingreso_con_passkey(u, sellada, ingreso):
        return False
    with get_engine("seguridad").connect() as conn:
        return bool(
            conn.scalar(
                text("""
            SELECT 1 FROM Organizacion.Usuarios u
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
                    "nuevo": int(ingreso is not None),
                    "h": sha256(u.id_sesion.encode()).digest(),
                },
            )
        )


def permite(
    u: Usuario, inicio: int, sellada: str, ingreso: AuthenticationResponse | None
) -> bool:
    """La excepción cubre solo el hardware. El alta de sesión requiere passkey."""
    if not (u.id_usuario and u.id_organizacion and u.id_sesion and sellada):
        return False
    # AuthKit no acredita aquí que la clave sea física y no exportable.
    return excepcion_hardware_vigente(u, inicio, sellada, ingreso)
