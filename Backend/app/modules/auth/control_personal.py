"""Política y desbloqueo temporal. El bloqueo administrativo es independiente."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from pydantic import ConfigDict, Field
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.database.db import get_engine
from app.core.database.entidad import id_actual
from app.core.security import audit
from app.core.security.auth import Usuario
from app.modules.aprobaciones.identidad import Actor
from app.modules.parametros import personal as politica

PERMISO = "seg:personal:desbloquear"


class PoliticaPersonal(CamelModel):
    intentos: int = Field(ge=1, le=politica.LIMITES[politica.INTENTOS][1])
    minutos_bloqueo: int = Field(ge=30, le=32767)
    dias_sin_uso: int = Field(ge=1, le=90)
    minutos_inactividad: int = Field(ge=5, le=15)


class EstadoPersonal(CamelModel):
    id_usuario: int
    estado: str
    vigente_desde: datetime | None
    vigente_hasta: datetime | None
    baja: datetime | None
    soporte_temporal: bool
    intentos_fallidos: int
    bloqueo_hasta: datetime | None
    bloqueo_temporal: bool
    identidad_verificada: bool
    fuera_de_vigencia: bool
    inactivo_por_desuso: bool
    politica: PoliticaPersonal


class DesbloqueoPersonal(CamelModel):
    model_config = ConfigDict(extra="forbid")
    referencia: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{3,59}$")]


CLAVES = (politica.INTENTOS, politica.BLOQUEO, politica.DESUSO, politica.INACTIVIDAD)


def limites() -> PoliticaPersonal:
    return _limites(politica.leer(*CLAVES))


def _limites(valores: tuple[int | None, ...], fila=None) -> PoliticaPersonal:
    heredados = (
        (fila.UmbralPersonal, fila.MinutosBloqueo, fila.DiasSinUso, 15)
        if fila is not None
        else tuple(politica.LIMITES[k][2] for k in CLAVES)
    )
    i, m, d, s = (
        v if v is not None else anterior
        for anterior, v in zip(heredados, valores, strict=True)
    )
    return PoliticaPersonal(
        intentos=i, minutos_bloqueo=m, dias_sin_uso=d, minutos_inactividad=s
    )


def _utc(dato: datetime | None) -> datetime | None:
    return dato.replace(tzinfo=UTC) if dato is not None else None


def consultar(conn: Connection, usuario: int) -> EstadoPersonal:
    valores = politica.leer(*CLAVES)
    dias = valores[2]
    f = conn.execute(
        text("""
        SELECT UmbralPersonal,MinutosBloqueo,DiasSinUso,Estado,VigenteDesdeUTC,VigenteHastaUTC,BajaPersonalUTC,SoporteTemporal,
               IntentosFallidos,BloqueoPersonalHasta,
               CASE WHEN BloqueoPersonalHasta>SYSUTCDATETIME() THEN 1 ELSE 0 END AS Temporal,
               CASE WHEN IdentidadPersonalUTC>CortePersonalUTC AND IdentidadPersonalUTC
                    BETWEEN DATEADD(minute,-5,SYSUTCDATETIME()) AND SYSUTCDATETIME() THEN 1 ELSE 0 END AS Verificada,
               CASE WHEN VigenteDesdeUTC>SYSUTCDATETIME() OR VigenteHastaUTC<=SYSUTCDATETIME()
                 OR BajaPersonalUTC IS NOT NULL OR (SoporteTemporal=1 AND
                 (VigenteDesdeUTC IS NULL OR VigenteHastaUTC IS NULL)) THEN 1 ELSE 0 END AS Vencido,
               CASE WHEN COALESCE(UltimoAcceso,FechaCreacion)<=DATEADD(day,-COALESCE(:dias,DiasSinUso),GETDATE())
                    THEN 1 ELSE 0 END AS SinUso
        FROM Organizacion.Usuarios WHERE IdEntidad=:e AND UsuarioID=:u AND ISNULL(KeyUsuario,'')<>'sys'
    """),
        {"e": id_actual(), "u": usuario, "dias": dias},
    ).one_or_none()
    if f is None:
        raise problema(404, "USUARIO_NO_ENCONTRADO", "El usuario no existe.")
    return EstadoPersonal(
        id_usuario=usuario,
        estado=f.Estado,
        vigente_desde=_utc(f.VigenteDesdeUTC),
        vigente_hasta=_utc(f.VigenteHastaUTC),
        baja=_utc(f.BajaPersonalUTC),
        soporte_temporal=bool(f.SoporteTemporal),
        intentos_fallidos=f.IntentosFallidos or 0,
        bloqueo_hasta=_utc(f.BloqueoPersonalHasta),
        bloqueo_temporal=bool(f.Temporal),
        identidad_verificada=bool(f.Temporal and f.Verificada),
        fuera_de_vigencia=bool(f.Vencido),
        inactivo_por_desuso=bool(f.SinUso),
        politica=_limites(valores, f),
    )


@dataclass
class BloqueoLogin:
    hasta: datetime | None = None


_bloqueo_login: ContextVar[BloqueoLogin | None] = ContextVar(
    "bloqueo_login", default=None
)


@contextmanager
def bloqueo_del_callback() -> Iterator[BloqueoLogin]:
    """Limita el aviso al canje actual, sin compartirlo con otras sesiones."""
    bloqueo = BloqueoLogin()
    token = _bloqueo_login.set(bloqueo)
    try:
        yield bloqueo
    finally:
        _bloqueo_login.reset(token)


def en_callback() -> bool:
    return _bloqueo_login.get() is not None


def anotar_bloqueo(u: Usuario, inicio: int) -> None:
    """Solo dentro del callback y con la identidad ya acreditada."""
    from app.modules.auth.acceso_personal import bloqueo_temporal

    bloqueo = _bloqueo_login.get()
    if bloqueo is not None:
        bloqueo.hasta = bloqueo_temporal(u, inicio)


def acreditar(u: Usuario, inicio: int) -> None:
    """Solo tras validar firma, emisor, sesión, usuario, organización y auth_time."""
    with get_engine("seguridad").begin() as conn:
        conn.execute(
            text("""
            UPDATE Organizacion.Usuarios SET IdentidadPersonalUTC=:inicio
            WHERE IdEntidad=:e AND KeyUsuario COLLATE Latin1_General_100_BIN2=:k AND Estado='Activo' AND BajaPersonalUTC IS NULL
              AND BloqueoPersonalHasta>SYSUTCDATETIME() AND CortePersonalUTC<:inicio
              AND :inicio BETWEEN DATEADD(minute,-5,SYSUTCDATETIME()) AND SYSUTCDATETIME()
              AND (IdentidadPersonalUTC IS NULL OR IdentidadPersonalUTC<:inicio)
        """),
            {
                "e": id_actual(),
                "k": u.id_usuario,
                "inicio": datetime.fromtimestamp(inicio, UTC).replace(tzinfo=None),
            },
        )


def desbloquear(
    actor: Actor, usuario: int, datos: DesbloqueoPersonal, ip: str | None
) -> None:
    if (
        not actor.global_admin
        or PERMISO not in actor.permisos
        or actor.id_interno == usuario
    ):
        raise problema(
            403,
            "SIN_PERMISO",
            "Se requiere otro administrador de seguridad autorizado.",
        )
    with get_engine("seguridad").begin() as conn:
        fila = conn.execute(
            text("""
            UPDATE Organizacion.Usuarios SET IntentosFallidos=0,BloqueoPersonalHasta=NULL,
                IdentidadPersonalUTC=NULL,CortePersonalUTC=SYSUTCDATETIME(),IngresoPersonalUTC=SYSUTCDATETIME()
            OUTPUT deleted.BloqueoPersonalHasta,deleted.IdentidadPersonalUTC
            WHERE IdEntidad=:e AND UsuarioID=:u AND Estado='Activo' AND BajaPersonalUTC IS NULL
              AND KeyUsuario<>:actor AND KeyUsuario<>'sys' AND BloqueoPersonalHasta>SYSUTCDATETIME()
              AND IdentidadPersonalUTC>CortePersonalUTC
              AND IdentidadPersonalUTC BETWEEN DATEADD(minute,-5,SYSUTCDATETIME()) AND SYSUTCDATETIME()
        """),
            {"e": id_actual(), "u": usuario, "actor": actor.sujeto},
        ).one_or_none()
        if fila is None:
            raise problema(
                409,
                "DESBLOQUEO_NO_DISPONIBLE",
                "Verifique el bloqueo temporal y la identidad reciente del titular.",
            )
        audit.registrar_en_transaccion(
            conn,
            audit.EventoAuditoria(
                accion="SEG_DESBLOQUEO",
                tabla="Organizacion.Usuarios",
                id_registro=str(usuario),
                resultado="Exitoso",
                usuario=actor.id_interno,
                ip=ip,
                descripcion="Desbloqueo temporal con identidad verificada",
                cambios={
                    "referencia": datos.referencia,
                    "bloqueoAnteriorUTC": fila[0].isoformat(),
                    "verificacionUTC": fila[1].isoformat(),
                },
            ),
        )
