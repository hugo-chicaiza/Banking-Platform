"""SEG-011/012. El bloqueo temporal es independiente del estado administrativo."""

from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

import httpx
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError
from workos.exceptions import BaseRequestException

from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.security.auth import Usuario, revocar_sesion_local
from app.core.tareas.ejecutor import Conteo
from app.integrations.workos_client import get_workos
from app.modules.auth import repository


def vigente(u: Usuario, inicio: int) -> bool:
    with get_engine("seguridad").connect() as conn:
        roles = conn.scalar(
            text(
                """
            SELECT RolesWorkOS FROM Organizacion.Usuarios WHERE IdEntidad=:e
              AND ((KeyUsuario=:k AND Estado='Activo') OR
                   (KeyUsuario IS NULL AND Email=:correo AND Estado IN ('Activo','Invitado')))
              AND (CortePersonalUTC IS NULL OR CortePersonalUTC<:inicio)
              AND BajaPersonalUTC IS NULL
              AND (BloqueoPersonalHasta IS NULL OR BloqueoPersonalHasta<=SYSUTCDATETIME())
              AND (VigenteDesdeUTC IS NULL OR VigenteDesdeUTC<=SYSUTCDATETIME())
              AND (VigenteHastaUTC IS NULL OR VigenteHastaUTC>SYSUTCDATETIME())
              AND (SoporteTemporal=0 OR (VigenteDesdeUTC IS NOT NULL AND VigenteHastaUTC IS NOT NULL))
              AND COALESCE(UltimoAcceso,FechaCreacion)>DATEADD(day,-DiasSinUso,GETDATE())
        """
            ),
            {
                "e": entidad.id_actual(),
                "k": u.id_usuario,
                "correo": u.email,
                "inicio": datetime.fromtimestamp(inicio, UTC).replace(tzinfo=None),
            },
        )
        return bool(roles) and set(roles.split(",")) == set(u.roles)


def registrar_ingreso(u: Usuario) -> bool:
    try:
        with get_engine("seguridad").begin() as conn:
            params = {
                "e": entidad.id_actual(),
                "k": u.id_usuario,
                "h": sha256(u.id_sesion.encode()).digest(),
            }
            usuario = conn.scalar(
                text(
                    """
                UPDATE Organizacion.Usuarios SET IntentosFallidos=0,BloqueoPersonalHasta=NULL,UltimoAcceso=GETDATE()
                OUTPUT INSERTED.UsuarioID WHERE IdEntidad=:e AND KeyUsuario=:k AND Estado='Activo'
                  AND BajaPersonalUTC IS NULL
                  AND (BloqueoPersonalHasta IS NULL OR BloqueoPersonalHasta<=SYSUTCDATETIME())
                  AND (VigenteDesdeUTC IS NULL OR VigenteDesdeUTC<=SYSUTCDATETIME())
                  AND (VigenteHastaUTC IS NULL OR VigenteHastaUTC>SYSUTCDATETIME())
                  AND (SoporteTemporal=0 OR (VigenteDesdeUTC IS NOT NULL AND VigenteHastaUTC IS NOT NULL))
                  AND COALESCE(UltimoAcceso,FechaCreacion)>DATEADD(day,-DiasSinUso,GETDATE())
            """
                ),
                params,
            )
            if usuario is None:
                return False
            conn.execute(
                text("""
                IF NOT EXISTS(SELECT 1 FROM Seguridad.SesionPersonal WITH(UPDLOCK,HOLDLOCK)
                    WHERE IdEntidad=:e AND Huella=:h)
                INSERT Seguridad.SesionPersonal(IdEntidad,UsuarioID,Huella) VALUES(:e,:u,:h)
            """),
                {**params, "u": usuario},
            )
            return True
    except SQLAlchemyError:
        return False


def evento(
    conn: Connection, usuario: int, tipo: str, revocar: bool, clave: str | None = None
) -> None:
    params = {
        "e": entidad.id_actual(),
        "u": usuario,
        "t": tipo,
        "r": int(revocar),
        "id": clave or uuid4().hex,
    }
    conn.execute(
        text("""
        INSERT Seguridad.EventoPersonal(IdEntidad,UsuarioID,Evento,Tipo,Revocar)
        VALUES(:e,:u,:id,:t,:r)
    """),
        params,
    )
    if revocar:
        conn.execute(
            text("""
            UPDATE Organizacion.Usuarios SET CortePersonalUTC=SYSUTCDATETIME()
            WHERE IdEntidad=:e AND UsuarioID=:u
        """),
            params,
        )
        for huella in conn.scalars(
            text("""
            DELETE Seguridad.SesionPersonal OUTPUT deleted.Huella WHERE IdEntidad=:e AND UsuarioID=:u
        """),
            params,
        ).all():
            repository.invalidar_sesion(conn, huella, "Administrador")


def procesar(
    conn: Connection, clave: str, key: str, fallo: bool, factor: bool = False
) -> bool:
    params = {"e": entidad.id_actual(), "k": key, "id": clave}
    fila = conn.execute(
        text("""
        SELECT UsuarioID,Estado FROM Organizacion.Usuarios WITH(UPDLOCK,HOLDLOCK)
        WHERE IdEntidad=:e AND KeyUsuario=:k
    """),
        params,
    ).one_or_none()
    if not fila or conn.scalar(
        text(
            "SELECT 1 FROM Seguridad.EventoPersonal WHERE IdEntidad=:e AND Evento=:id"
        ),
        params,
    ):
        return False
    bloquear = False
    if fallo:
        bloquear = bool(
            conn.scalar(
                text("""
            UPDATE Organizacion.Usuarios SET
              IntentosFallidos=CASE WHEN BloqueoPersonalHasta IS NOT NULL THEN 1 ELSE ISNULL(IntentosFallidos,0)+1 END,
              BloqueoPersonalHasta=CASE WHEN (CASE WHEN BloqueoPersonalHasta IS NOT NULL THEN 1
                  ELSE ISNULL(IntentosFallidos,0)+1 END)>=UmbralPersonal
                  THEN DATEADD(minute,MinutosBloqueo,SYSUTCDATETIME()) END
            OUTPUT INSERTED.BloqueoPersonalHasta
            WHERE IdEntidad=:e AND KeyUsuario=:k AND Estado='Activo'
              AND (BloqueoPersonalHasta IS NULL OR BloqueoPersonalHasta<=SYSUTCDATETIME())
        """),
                params,
            )
        )
    tipo = (
        ("Bloqueo" if bloquear else "Intento")
        if fallo
        else ("Factor" if factor else "Datos")
    )
    evento(conn, fila.UsuarioID, tipo, bloquear or factor, clave)
    return True


def despachar() -> int:
    """Confirmar cada efecto tras el commit local. El canal deduplica por evento."""
    cfg = get_settings()
    e = entidad.id_actual()
    org = next((x.organizacion for x in entidad.entidades_activas() if x.id == e), None)
    if e == 1 and not org:
        org = cfg.workos_organization_id
    with get_engine("seguridad").connect() as conn:
        filas = conn.execute(
            text("""
            SELECT TOP(100) p.Evento,p.Tipo,p.UsuarioID,p.Revocar,p.Avisado,p.HuellaObjetivo,u.KeyUsuario
            FROM Seguridad.EventoPersonal p JOIN Organizacion.Usuarios u
            ON u.IdEntidad=p.IdEntidad AND u.UsuarioID=p.UsuarioID
            WHERE p.IdEntidad=:e AND (p.Revocar=1 OR p.Avisado=0)
            ORDER BY p.Revocar DESC,p.CreadoUTC
        """),
            {"e": e},
        ).all()
    errores = 0
    for f in filas:
        revocar = bool(f.Revocar and f.KeyUsuario)
        avisado = bool(f.Avisado)
        if revocar and org:
            try:
                gestion = get_workos().user_management
                for sesion in gestion.list_sessions(user_id=f.KeyUsuario):
                    if (
                        f.HuellaObjetivo is not None
                        and sha256(sesion.id.encode()).digest() != f.HuellaObjetivo
                    ):
                        continue
                    if sesion.organization_id == org and sesion.status == "active":
                        gestion.revoke_session(session_id=sesion.id)
                        revocar_sesion_local(sesion.id)
                revocar = False
            except (RuntimeError, BaseRequestException, httpx.HTTPError):
                revocar = True
        secreto = cfg.personal_avisos_secret.get_secret_value()
        if not avisado and cfg.personal_avisos_url.startswith("https://") and secreto:
            try:
                httpx.post(
                    cfg.personal_avisos_url,
                    json={
                        "entidad": e,
                        "usuario": f.UsuarioID,
                        "tipo": f.Tipo,
                        "evento": f.Evento,
                    },
                    headers={"Authorization": "Bearer " + secreto},
                    timeout=3,
                ).raise_for_status()
                avisado = True
            except httpx.HTTPError:
                avisado = False
        errores += int(revocar or not avisado)
        with get_engine("seguridad").begin() as conn:
            conn.execute(
                text("""
                UPDATE Seguridad.EventoPersonal SET Revocar=CASE WHEN :r=0 THEN 0 ELSE Revocar END,
                    Avisado=CASE WHEN :a=1 THEN 1 ELSE Avisado END WHERE IdEntidad=:e AND Evento=:id
            """),
                {"e": e, "id": f.Evento, "r": int(revocar), "a": int(avisado)},
            )
    return errores


def ejecutar() -> Conteo:
    with get_engine("seguridad").begin() as conn:
        ids = conn.scalars(
            text("""
            UPDATE Organizacion.Usuarios SET Estado='Inactivo'
            OUTPUT inserted.UsuarioID WHERE IdEntidad=:e AND Estado IN ('Activo','Invitado')
              AND (KeyUsuario IS NULL OR KeyUsuario<>'sys') AND (
                VigenteHastaUTC<=SYSUTCDATETIME() OR BajaPersonalUTC IS NOT NULL
                OR (SoporteTemporal=1 AND (VigenteDesdeUTC IS NULL OR VigenteHastaUTC IS NULL))
                OR COALESCE(UltimoAcceso,FechaCreacion)<=DATEADD(day,-DiasSinUso,GETDATE()))
        """),
            {"e": entidad.id_actual()},
        ).all()
        for usuario in ids:
            evento(conn, usuario, "InactividadOVencimiento", True)
        # SES_CIERRE_VENCIDAS y comprobar_actividad invalidan localmente. Solo
        # reenviar a WorkOS el cierre de ese sid, incluso tras un nuevo ingreso.
        conn.execute(
            text("""
            INSERT Seguridad.EventoPersonal
                (IdEntidad,UsuarioID,Evento,Tipo,Revocar,Avisado,HuellaObjetivo)
            SELECT s.IdEntidad,s.UsuarioID,CONCAT('cierre-',CONVERT(varchar(64),s.Huella,2)),
                i.Motivo,1,1,s.Huella
            FROM Seguridad.SesionPersonal s
            JOIN Seguridad.SesionInvalidada i ON i.HuellaSesion=s.Huella
            WHERE s.IdEntidad=:e AND i.Motivo IN ('Inactividad','Maximo')
            AND NOT EXISTS (SELECT 1 FROM Seguridad.EventoPersonal p WITH (UPDLOCK,HOLDLOCK)
                WHERE p.IdEntidad=s.IdEntidad AND p.Evento=CONCAT('cierre-',CONVERT(varchar(64),s.Huella,2)))
        """),
            {"e": entidad.id_actual()},
        )
    return Conteo(len(ids), len(ids), despachar())


FALLOS = frozenset(
    "authentication." + metodo + "_failed"
    for metodo in (
        "password",
        "mfa",
        "passkey",
        "sso",
        "oauth",
        "email_verification",
        "magic_auth",
    )
)


def recibir(cuerpo: bytes, firma: str) -> None:
    import json

    from workos.webhooks import Webhooks

    from app.core.api.errors import problema

    secreto = get_settings().workos_eventos_secret.get_secret_value()
    if not secreto:
        raise problema(
            503, "EVENTOS_NO_CONFIGURADOS", "Falta configuración del proveedor."
        )
    try:
        Webhooks().verify_header(
            event_body=cuerpo, event_signature=firma, secret=secreto, tolerance=300
        )
        mensaje = json.loads(cuerpo)
        clave, tipo, datos = mensaje["id"], mensaje["event"], mensaje["data"]
        if (
            not isinstance(clave, str)
            or not 1 <= len(clave) <= 100
            or not isinstance(datos, dict)
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise problema(400, "EVENTO_INVALIDO", "Evento no verificable.") from None
    if tipo not in FALLOS and tipo not in (
        "user.updated",
        "authentication_factor.deleted",
        "authentication_factor.created",
        "authentication_factor.verified",
    ):
        return
    key = datos.get("id" if tipo == "user.updated" else "user_id")
    if not isinstance(key, str) or not key.startswith("user_"):
        return
    org = datos.get("organization_id")
    # Un fallo previo a elegir organización solo es atribuible si hay un vínculo único.
    candidatas = []
    for actual in entidad.entidades_activas():
        if (
            org
            and (
                actual.organizacion
                or (get_settings().workos_organization_id if actual.id == 1 else None)
            )
            != org
        ):
            continue
        with entidad.en_entidad(actual), get_engine("seguridad").connect() as conn:
            if conn.scalar(
                text(
                    "SELECT 1 FROM Organizacion.Usuarios WHERE IdEntidad=:e AND KeyUsuario=:k"
                ),
                {"e": actual.id, "k": key},
            ):
                candidatas.append(actual)
    if len(candidatas) > 1:
        raise problema(409, "ENTIDAD_AMBIGUA", "Se requiere organización verificable.")
    if candidatas:
        with entidad.en_entidad(candidatas[0]):
            with get_engine("seguridad").begin() as conn:
                nuevo = procesar(
                    conn,
                    clave,
                    key,
                    tipo in FALLOS,
                    tipo.startswith("authentication_factor."),
                )
            if nuevo:
                despachar()
