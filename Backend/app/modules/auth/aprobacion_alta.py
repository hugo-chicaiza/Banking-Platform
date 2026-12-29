"""Alta privilegiada mediante decisión independiente y comprobante E0-08."""

from base64 import urlsafe_b64encode
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.database.db import get_engine
from app.core.security.auth import Usuario
from app.integrations.workos_client import get_organizacion_id
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.auth import agencias, politica_roles, service
from app.modules.auth.aprobacion_roles import PERMISO_ADMINISTRADOR
from app.modules.auth.schemas import UsuarioCreate

CODIGO = "SEG-USUARIO-ALTA"
CODIGO_ADMINISTRADOR = "SEG-ADMIN-ALTA"
TIPO = "AltaUsuario"
VERSION = "1"


@dataclass
class InvitacionAplicada:
    solicitud: int
    organizacion: str
    invitacion: str


_invitacion: ContextVar[InvitacionAplicada | None] = ContextVar(
    "alta_usuario_invitacion", default=None
)


@contextmanager
def contexto_aplicacion() -> Iterator[None]:
    token = _invitacion.set(None)
    try:
        with get_engine("cooperativa").connect() as coop:
            service.bloquear_corte_caja(coop)
            yield
    except Exception:
        efecto = _invitacion.get()
        if efecto is not None:
            try:
                with get_engine("seguridad").connect() as seg:
                    aplicado = seg.execute(
                        text("""
                            SELECT 1 FROM Seguridad.AprobacionAplicada
                            WHERE IdSolicitud=:id AND IdOrganizacion=:org
                              AND CodigoTransaccion=:codigo
                        """),
                        {
                            "id": efecto.solicitud,
                            "org": efecto.organizacion,
                            "codigo": CODIGO,
                        },
                    ).scalar()
            except SQLAlchemyError:
                # Si el commit es incierto, la cola conserva la solicitud en recuperación.
                pass
            else:
                if aplicado is None:
                    service._deshacer(
                        [lambda: service._revocar_invitacion(efecto.invitacion)]
                    )
        raise
    finally:
        _invitacion.reset(token)


def objetivo(datos: UsuarioCreate) -> Objetivo:
    huella = (
        urlsafe_b64encode(sha256(datos.email.lower().encode()).digest())
        .decode()
        .rstrip("=")
    )
    return Objetivo(TIPO, huella, None)


def requiere_aprobacion(datos: UsuarioCreate, roles: tuple[str, ...]) -> bool:
    politica = politica_roles.para_operaciones()
    return politica is not None and politica.requiere_aprobacion(
        roles, (), (datos.rol,)
    )


def _validar_alta(conn: Connection, datos: UsuarioCreate, destino: Objetivo) -> None:
    if destino != objetivo(datos):
        raise problema(409, "OBJETIVO_INVALIDO", "El objetivo no coincide con el alta.")
    asignadas = (
        datos.id_agencias if datos.id_agencias is not None else [datos.id_agencia]
    )
    agencias.validar_matriz((datos.rol,), asignadas, datos.id_agencia)
    with get_engine("cooperativa").connect() as coop:
        for agencia in asignadas:
            service._validar_agencia(coop, agencia)
    service.comprobar_alta_disponible(conn, datos)


def _confirmar_sin_efecto(
    conn: Connection, destino: Objetivo, contenido: dict[str, Any]
) -> bool:
    datos = UsuarioCreate.model_validate(contenido)
    return destino == objetivo(datos) and not service._invitaciones_pendientes(
        datos.email
    )


class AltaUsuario:
    def __init__(self, administrador: bool = False) -> None:
        self.administrador = administrador

    def _autorizada(self, datos: UsuarioCreate, roles: tuple[str, ...]) -> bool:
        if not self.administrador:
            return requiere_aprobacion(datos, roles)
        # Con política activa, sus niveles e incompatibilidades siguen valiendo
        requiere_aprobacion(datos, roles)
        return datos.rol == "ADMIN"

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return VERSION

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = UsuarioCreate.model_validate(contenido)
        if self.administrador and datos.rol != "ADMIN":
            raise problema(422, "DATOS_INVALIDOS", "El alta no es de Administrador.")
        _validar_alta(conn, datos, objetivo)
        return Plan(
            datos.model_dump(mode="json", by_alias=True),
            {},
            {"rol": datos.rol, "agencia": datos.id_agencia, "estado": "Invitado"},
            VERSION,
        )

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        organizacion = get_organizacion_id()
        actor = identidad.vigente(solicitante, organizacion)
        datos = UsuarioCreate.model_validate(contenido)
        # Administrador lo pide cualquier administrador, también el que opera en caja
        autorizado = (
            "ADMIN" in actor.roles if self.administrador else actor.global_admin
        )
        if not autorizado or not self._autorizada(datos, actor.roles):
            raise problema(403, "SIN_PERMISO", "El alta ya no está autorizada.")
        service._serializar_cambios_administrativos(conn)
        _validar_alta(conn, datos, objetivo)
        if service._invitaciones_pendientes(datos.email):
            raise problema(
                503,
                "INVITACION_PENDIENTE_CONCILIACION",
                "Existe una invitación previa. Revise su origen antes de repetir el alta.",
            )
        usuario = Usuario(
            actor.sujeto,
            "",
            actor.organizacion,
            actor.nombre or "",
            "",
            actor.roles,
            tuple(actor.permisos),
            id_interno=actor.id_interno,
        )
        service.insertar_alta(conn, datos, usuario)
        invitacion = service._invitar(datos.email, datos.rol, usuario)
        _invitacion.set(InvitacionAplicada(id_solicitud, organizacion, invitacion.id))


def _operacion(codigo: str, permiso: str, manejador: AltaUsuario) -> Operacion:
    return Operacion(
        codigo,
        TIPO,
        "seguridad",
        frozenset({"ADMIN"}),
        permiso,
        manejador,
        solicitud_directa=False,
        aplicar_diferido=True,
        contexto_aplicacion=contexto_aplicacion,
        confirmar_sin_efecto=_confirmar_sin_efecto,
        codigos_excluyentes=frozenset({CODIGO, CODIGO_ADMINISTRADOR}) - {codigo},
        roles_aprobacion=(
            frozenset({"ADMIN"}) if codigo == CODIGO_ADMINISTRADOR else None
        ),
    )


def operacion_administrador() -> Operacion:
    return _operacion(
        CODIGO_ADMINISTRADOR, PERMISO_ADMINISTRADOR, AltaUsuario(administrador=True)
    )


def operacion() -> Operacion | None:
    settings = get_settings()
    permiso = settings.e104_permiso_aprobar_roles.strip()
    if not settings.e104_politica_roles_activa or not permiso:
        return None
    return _operacion(CODIGO, permiso, AltaUsuario())
