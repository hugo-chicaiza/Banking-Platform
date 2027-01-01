"""SEG-011/012. El bloqueo temporal es independiente del estado administrativo."""

import logging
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
from app.core.trazabilidad import en_traza_vigente, log_evento
from app.integrations.workos_client import get_workos
from app.modules.auth import repository
from app.modules.parametros import personal as politica

_logger = logging.getLogger(__name__)


def _acceso(u: Usuario, inicio: int) -> tuple[bool, datetime | None]:
    """Si cumple todo salvo el bloqueo por intentos, y hasta cuándo dura este."""
    with get_engine("seguridad").connect() as conn:
        resultado = conn.execute(
            text(
                """
            SELECT RolesWorkOS,CASE WHEN BloqueoPersonalHasta>SYSUTCDATETIME()
                THEN BloqueoPersonalHasta END AS BloqueadoHasta
            FROM Organizacion.Usuarios WHERE IdEntidad=:e
              AND ((KeyUsuario=:k AND Estado='Activo') OR
                   (KeyUsuario IS NULL AND Email=:correo AND Estado IN ('Activo','Invitado')))
              AND (CortePersonalUTC IS NULL OR CortePersonalUTC<:inicio)
              AND BajaPersonalUTC IS NULL
              AND (VigenteDesdeUTC IS NULL OR VigenteDesdeUTC<=SYSUTCDATETIME())
              AND (VigenteHastaUTC IS NULL OR VigenteHastaUTC>SYSUTCDATETIME())
              AND (SoporteTemporal=0 OR (VigenteDesdeUTC IS NOT NULL AND VigenteHastaUTC IS NOT NULL))
              AND COALESCE(UltimoAcceso,FechaCreacion)>DATEADD(day,-COALESCE(:dias,DiasSinUso),GETDATE())
        """
            ),
            {
                "e": entidad.id_actual(),
                "k": u.id_usuario,
                "correo": u.email,
                "dias": politica.leer(politica.DESUSO)[0],
                "inicio": datetime.fromtimestamp(inicio, UTC).replace(tzinfo=None),
            },
        )
        fila = resultado.mappings().first()
    if fila is None or not fila["RolesWorkOS"]:
        return False, None
    hasta = fila["BloqueadoHasta"]
    return (
        set(fila["RolesWorkOS"].split(",")) == set(u.roles),
        hasta.replace(tzinfo=UTC) if hasta is not None else None,
    )


def vigente(u: Usuario, inicio: int) -> bool:
    habilitado, bloqueado_hasta = _acceso(u, inicio)
    return habilitado and bloqueado_hasta is None


def bloqueo_temporal(u: Usuario, inicio: int) -> datetime | None:
    """Fin UTC del bloqueo, solo si es la única causa que impide el ingreso.

    Llamar con la identidad ya verificada: una baja, una vigencia terminada o un
    cambio de roles no se anuncian como un bloqueo que se levanta solo.
    """
    habilitado, bloqueado_hasta = _acceso(u, inicio)
    return bloqueado_hasta if habilitado else None


def registrar_ingreso(u: Usuario, *, solicitud_mfa: int | None = None) -> bool:
    try:
        with get_engine("seguridad").begin() as conn:
            params = {
                "e": entidad.id_actual(),
                "k": u.id_usuario,
                "dias": politica.leer(politica.DESUSO)[0],
                "h": sha256(u.id_sesion.encode()).digest(),
            }
            usuario = conn.scalar(
                text(
                    """
                UPDATE Organizacion.Usuarios SET IntentosFallidos=0,BloqueoPersonalHasta=NULL,UltimoAcceso=GETDATE(),IngresoPersonalUTC=SYSUTCDATETIME()
                OUTPUT INSERTED.UsuarioID WHERE IdEntidad=:e AND KeyUsuario=:k AND Estado='Activo'
                  AND BajaPersonalUTC IS NULL
                  AND (BloqueoPersonalHasta IS NULL OR BloqueoPersonalHasta<=SYSUTCDATETIME())
                  AND (VigenteDesdeUTC IS NULL OR VigenteDesdeUTC<=SYSUTCDATETIME())
                  AND (VigenteHastaUTC IS NULL OR VigenteHastaUTC>SYSUTCDATETIME())
                  AND (SoporteTemporal=0 OR (VigenteDesdeUTC IS NOT NULL AND VigenteHastaUTC IS NOT NULL))
                  AND COALESCE(UltimoAcceso,FechaCreacion)>DATEADD(day,-COALESCE(:dias,DiasSinUso),GETDATE())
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
            if solicitud_mfa is not None and (
                conn.execute(
                    text("""
                    UPDATE s SET SolicitudMfa=u.SolicitudMfa
                    FROM Seguridad.SesionPersonal s JOIN Organizacion.Usuarios u
                      ON u.IdEntidad=s.IdEntidad AND u.UsuarioID=s.UsuarioID
                    WHERE s.IdEntidad=:e AND s.UsuarioID=:u AND s.Huella=:h
                      AND u.SolicitudMfa=:aprobada
                      AND u.ExcepcionMfaHasta>SYSUTCDATETIME()
                      AND (u.CortePersonalUTC IS NULL OR u.CortePersonalUTC<u.ExcepcionMfaDesdeUTC)
                """),
                    {**params, "u": usuario, "aprobada": solicitud_mfa},
                ).rowcount
                != 1
            ):
                conn.rollback()
                return False
            return True
    except SQLAlchemyError:
        return False


def evento(
    conn: Connection,
    usuario: int,
    tipo: str,
    revocar: bool,
    clave: str | None = None,
    origen: datetime | None = None,
) -> None:
    params = {
        "e": entidad.id_actual(),
        "u": usuario,
        "t": tipo,
        "r": int(revocar),
        "id": clave or uuid4().hex,
        "origen": origen,
    }
    conn.execute(
        text("""
        INSERT Seguridad.EventoPersonal(IdEntidad,UsuarioID,Evento,Tipo,Revocar,OrigenUTC)
        VALUES(:e,:u,:id,:t,:r,:origen)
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
    conn: Connection,
    clave: str,
    key: str,
    fallo: bool,
    factor: bool = False,
    origen: datetime | None = None,
) -> bool:
    params = {"e": entidad.id_actual(), "k": key, "id": clave}
    fila = conn.execute(
        text("""
        SELECT UsuarioID,Estado,IngresoPersonalUTC FROM Organizacion.Usuarios WITH(UPDLOCK,HOLDLOCK)
        WHERE IdEntidad=:e AND KeyUsuario COLLATE Latin1_General_100_BIN2=:k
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
    if fallo and (
        origen is None
        or fila.IngresoPersonalUTC is None
        or origen > fila.IngresoPersonalUTC
    ):
        umbral, minutos = politica.leer(politica.INTENTOS, politica.BLOQUEO)
        bloquear = bool(
            conn.scalar(
                text("""
            UPDATE Organizacion.Usuarios SET
              IntentosFallidos=CASE WHEN BloqueoPersonalHasta IS NOT NULL THEN 1 ELSE ISNULL(IntentosFallidos,0)+1 END,
              BloqueoPersonalHasta=CASE WHEN (CASE WHEN BloqueoPersonalHasta IS NOT NULL THEN 1
                  ELSE ISNULL(IntentosFallidos,0)+1 END)>=COALESCE(:umbral,UmbralPersonal)
                  THEN DATEADD(minute,COALESCE(:minutos,MinutosBloqueo),SYSUTCDATETIME()) END
            OUTPUT INSERTED.BloqueoPersonalHasta
            WHERE IdEntidad=:e AND UsuarioID=:usuario AND Estado='Activo'
              AND (BloqueoPersonalHasta IS NULL OR BloqueoPersonalHasta<=SYSUTCDATETIME())
        """),
                {
                    **params,
                    "usuario": fila.UsuarioID,
                    "umbral": umbral,
                    "minutos": minutos,
                },
            )
        )
    tipo = (
        ("Bloqueo" if bloquear else "Intento")
        if fallo
        else ("Factor" if factor else "Datos")
    )
    evento(conn, fila.UsuarioID, tipo, bloquear or factor, clave, origen)
    return True


def encolar_cierre(conn: Connection, huella: bytes) -> bool:
    """Deja pendiente revocar esa sesión en WorkOS, en la transacción que la invalida.
    False si no consta en esta entidad y hay que revocarla de otra forma.

    Llamar antes de invalidar: `evento` toma las tablas en este orden. No lee Usuarios,
    que puede estar retenida por un cambio que a su vez espera las mismas huellas.
    """
    params = {"e": entidad.id_actual(), "h": huella}
    usuario = conn.scalar(
        text("""
        SELECT UsuarioID FROM Seguridad.SesionPersonal WHERE IdEntidad=:e AND Huella=:h
    """),
        params,
    )
    if usuario is None:
        return False
    conn.execute(
        text("""
        INSERT Seguridad.EventoPersonal
            (IdEntidad,UsuarioID,Evento,Tipo,Revocar,Avisado,HuellaObjetivo)
        SELECT :e,:u,c.Evento,'Logout',1,1,:h
        FROM (SELECT CONCAT('cierre-',CONVERT(varchar(64),CONVERT(binary(32),:h),2)) AS Evento) c
        WHERE NOT EXISTS (SELECT 1 FROM Seguridad.EventoPersonal p WITH (UPDLOCK,HOLDLOCK)
            WHERE p.IdEntidad=:e AND p.Evento=c.Evento)
    """),
        {**params, "u": usuario},
    )
    return True


def despachar() -> int:
    """Reintentar cierres tras el commit local."""
    cfg = get_settings()
    e = entidad.id_actual()
    org = next((x.organizacion for x in entidad.entidades_activas() if x.id == e), None)
    if e == 1 and not org:
        org = cfg.workos_organization_id
    with get_engine("seguridad").connect() as conn:
        filas = conn.execute(
            text("""
            SELECT TOP(100) p.Evento,p.Tipo,p.UsuarioID,p.Revocar,p.HuellaObjetivo,u.KeyUsuario
            FROM Seguridad.EventoPersonal p JOIN Organizacion.Usuarios u
            ON u.IdEntidad=p.IdEntidad AND u.UsuarioID=p.UsuarioID
            WHERE p.IdEntidad=:e AND p.Revocar=1
              -- Dar tiempo al navegador a pasar por el logout de AuthKit
              AND (p.Tipo<>'Logout' OR p.CreadoUTC<=DATEADD(second,-30,SYSUTCDATETIME()))
            -- Primero los cortes recientes de acceso. El resto se alterna: una revocación
            -- que falla siempre no puede dejar sin turno a las demás.
            ORDER BY CASE WHEN p.HuellaObjetivo IS NULL
                AND p.CreadoUTC>DATEADD(hour,-1,SYSUTCDATETIME()) THEN 0 ELSE 1 END,NEWID()
        """),
            {"e": e},
        ).all()
    errores = 0
    for f in filas:
        revocar = bool(f.Revocar and f.KeyUsuario)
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
            except (RuntimeError, ValueError, BaseRequestException, httpx.HTTPError):
                revocar = True
        errores += int(revocar)
        with get_engine("seguridad").begin() as conn:
            conn.execute(
                text("""
                UPDATE Seguridad.EventoPersonal SET Revocar=CASE WHEN :r=0 THEN 0 ELSE Revocar END WHERE IdEntidad=:e AND Evento=:id
            """),
                {"e": e, "id": f.Evento, "r": int(revocar)},
            )
    return errores


@en_traza_vigente()
def ejecutar() -> Conteo:
    with get_engine("seguridad").begin() as conn:
        ids = conn.scalars(
            text("""
            UPDATE Organizacion.Usuarios SET Estado='Inactivo'
            OUTPUT inserted.UsuarioID WHERE IdEntidad=:e AND Estado IN ('Activo','Invitado')
              AND (KeyUsuario IS NULL OR KeyUsuario<>'sys') AND (
                VigenteHastaUTC<=SYSUTCDATETIME() OR BajaPersonalUTC IS NOT NULL
                OR (SoporteTemporal=1 AND (VigenteDesdeUTC IS NULL OR VigenteHastaUTC IS NULL))
                OR COALESCE(UltimoAcceso,FechaCreacion)<=DATEADD(day,-COALESCE(:dias,DiasSinUso),GETDATE()))
        """),
            {"e": entidad.id_actual(), "dias": politica.leer(politica.DESUSO)[0]},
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
    from app.modules.auth.avisos_personal import enviar_pendientes
    from app.modules.auth.fallos_personal import recibir

    total = recibir()
    total.procesados += len(ids)
    total.modificados += len(ids)
    eventos = total.errores
    revocaciones = despachar()
    avisos = enviar_pendientes()
    total.errores += revocaciones + avisos
    if total.errores:
        # TAREA_PARCIAL no distingue la etapa. Solo cantidades.
        log_evento(
            _logger,
            "SEG_INACTIVAR_PERSONAL",
            nivel=logging.WARNING,
            entidad=entidad.id_actual(),
            errores_eventos=eventos,
            errores_revocaciones=revocaciones,
            errores_avisos=avisos,
        )
    return total
