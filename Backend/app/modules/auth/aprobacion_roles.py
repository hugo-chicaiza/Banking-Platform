"""Cambio de roles con decisión persistida y reconciliación sobre la misma solicitud."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.database.db import get_engine
from app.core.security.auth import codigo_agencia, normalizar_roles, slug_rol
from app.integrations.workos_client import get_organizacion_id, get_workos
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.congelacion import congelar
from app.modules.aprobaciones.registro import TIPO_DIRECTORIO, Objetivo, Operacion, Plan
from app.modules.auth import (
    agencias,
    agencias_repository,
    politica_roles,
    repository,
    service,
)
from app.modules.auth.schemas import RolUpdate
from app.modules.caja.repository import jornada_abierta_de_usuario
from app.modules.seguridad import segregacion

CODIGO = "SEG-USUARIO-ROLES"
# Otorgar Administrador exige un segundo administrador, con o sin política institucional
CODIGO_ADMINISTRADOR = "SEG-ADMIN-ROL"
PERMISO_ADMINISTRADOR = "seg:admin:aprobar"
TIPO = "UsuarioRoles"


@contextmanager
def corte_protegido() -> Iterator[None]:
    with get_engine("cooperativa").connect() as coop:
        service.bloquear_corte_caja(coop)
        yield


def validar_aprobador(objetivo: Objetivo, id_aprobador: int) -> None:
    if int(objetivo.id) == id_aprobador:
        raise problema(
            403, "AUTOGESTION_NO_PERMITIDA", "No puede aprobar sus propios roles."
        )


def exigir_alta_de_administrador(
    anteriores: tuple[str, ...], nuevos: tuple[str, ...]
) -> None:
    if "ADMIN" not in nuevos or "ADMIN" in anteriores:
        raise problema(
            409,
            "ROLES_DESINCRONIZADOS",
            "La solicitud ya no agrega el rol Administrador.",
        )
    politica = politica_roles.para_operaciones()
    if politica is not None and politica.privilegiados & (
        set(nuevos) - set(anteriores) - {"ADMIN"}
    ):
        raise problema(
            422,
            "ADMIN_POR_SEPARADO",
            "Solicite el rol Administrador por separado de otros roles privilegiados.",
        )


def confirmar_sin_efecto(
    conn: Connection, objetivo: Objetivo, contenido: dict[str, Any]
) -> bool:
    """True solo si SQL y WorkOS conservan los roles anteriores al cambio aprobado.

    Un intento previo pudo actualizar WorkOS y fallar antes de guardar SQL; en ese caso
    (o si WorkOS no responde) el resultado es incierto y la solicitud no se cierra.
    """
    fila = service._cargar(conn, int(objetivo.id), bloquear=True)
    anteriores = set(contenido["anteriores"])
    if set(service._roles(fila)) != anteriores or not fila["KeyUsuario"]:
        return False
    miembro = service._membresia(fila["KeyUsuario"])
    return miembro is not None and service._slugs(miembro) == {
        slug_rol(rol) for rol in anteriores
    }


def confirmar_sin_administrador(
    conn: Connection, objetivo: Objetivo, contenido: dict[str, Any]
) -> bool:
    """La solicitud solo agrega Administrador: si ni SQL ni WorkOS lo tienen, no
    hubo efecto, aunque los demás roles hayan cambiado desde que se pidió."""
    fila = service._cargar(conn, int(objetivo.id), bloquear=True)
    return not service.tiene_administrador(fila, fila["KeyUsuario"])


class CambioRoles:
    def __init__(self, administrador: bool = False) -> None:
        self.administrador = administrador

    def _fila(self, conn: Connection, objetivo: Objetivo) -> repository.Fila:
        service._serializar_cambios_administrativos(conn)
        fila = service._cargar(conn, int(objetivo.id), bloquear=True)
        if get_settings().e104_recuperar_correo and repository.sincronizacion_pendiente(
            conn, int(objetivo.id)
        ):
            raise problema(
                409,
                "USUARIO_EN_CONCILIACION",
                "El usuario tiene una sincronización pendiente.",
            )
        if fila["Estado"] != "Activo" or not fila["KeyUsuario"]:
            raise problema(
                409,
                "USUARIO_NO_HABILITADO",
                "El usuario debe estar activo y vinculado.",
            )
        return fila

    def _version(self, fila: repository.Fila) -> str:
        datos = {
            "vinculo": fila["KeyUsuario"],
            "agencia": fila["AgenciaID"],
            "estado": fila["Estado"],
        }
        # Quien aprueba Administrador aprueba también a qué correo se le entrega
        if self.administrador:
            datos["correo"] = (fila["Email"] or "").strip().lower()
        return congelar(datos).huella.hex()

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return self._version(self._fila(conn, objetivo))

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        fila = self._fila(conn, objetivo)
        service.impedir_solicitud_duplicada(conn, TIPO_DIRECTORIO, objetivo.id)
        datos = RolUpdate.model_validate(contenido)
        nuevos = normalizar_roles(datos.roles, datos.rol)
        if self.administrador:
            exigir_alta_de_administrador(service._roles(fila), nuevos)
        segregacion.validar_asignacion(conn, nuevos)
        membresia = service._membresia(fila["KeyUsuario"])
        anteriores = service._roles(fila)
        if (
            membresia is None
            or membresia.status != "active"
            or service._slugs(membresia) != {slug_rol(rol) for rol in anteriores}
        ):
            raise problema(
                409, "ROLES_DESINCRONIZADOS", "La membresía no coincide con SQL."
            )
        antes = {"roles": list(anteriores)}
        despues = {"roles": list(nuevos)}
        return Plan(
            {"anteriores": antes["roles"], "roles": despues["roles"]},
            antes,
            despues,
            self._version(fila),
        )

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        if not self.administrador and not get_settings().e104_politica_roles_activa:
            raise problema(
                503,
                "OPERACION_NO_CONFIGURADA",
                "La aprobación institucional de roles está suspendida.",
            )
        fila = self._fila(conn, objetivo)
        id_usuario = int(objetivo.id)
        actor = identidad.vigente(solicitante, get_organizacion_id())
        # Administrador lo pide cualquier administrador, también el que opera en caja
        autorizado = (
            "ADMIN" in actor.roles if self.administrador else actor.global_admin
        )
        if not autorizado or actor.id_interno == id_usuario:
            raise problema(
                403, "SIN_PERMISO", "El solicitante carece de autorización vigente."
            )
        anteriores = tuple(contenido["anteriores"])
        nuevos = normalizar_roles(contenido["roles"], None)
        segregacion.validar_asignacion(conn, nuevos)
        if self.administrador:
            exigir_alta_de_administrador(anteriores, nuevos)
            politica = politica_roles.para_operaciones()
            if politica is not None:
                politica.requiere_aprobacion(actor.roles, anteriores, nuevos)
        elif not politica_roles.vigente().requiere_aprobacion(
            actor.roles, anteriores, nuevos
        ):
            raise problema(409, "POLITICA_ROLES_CAMBIO", "La política de roles cambió.")
        agencias.validar_matriz(
            nuevos,
            agencias_repository.asignaciones(conn, id_usuario),
            codigo_agencia(fila["AgenciaID"]),
        )
        with get_engine("cooperativa").connect() as coop:
            if jornada_abierta_de_usuario(coop, id_usuario, bloquear=False):
                raise problema(
                    409, "CAJERO_CON_JORNADA_ABIERTA", "Cierre primero la jornada."
                )
        if "ADMIN" not in nuevos:
            service._validar_ultimo_admin(conn, fila)
        antes = {slug_rol(rol) for rol in anteriores}
        despues = {slug_rol(rol) for rol in nuevos}
        if set(service._roles(fila)) not in (set(anteriores), set(nuevos)):
            raise problema(
                409, "ROLES_DESINCRONIZADOS", "Los roles institucionales cambiaron."
            )
        key = fila["KeyUsuario"]
        miembro = service._membresia(key)
        if miembro is None or miembro.status != "active":
            raise problema(409, "USUARIO_NO_HABILITADO", "La membresía no está activa.")
        remoto = service._slugs(miembro)
        if remoto not in (antes, despues):
            raise problema(
                409, "ROLES_DESINCRONIZADOS", "Los roles del proveedor cambiaron."
            )
        if remoto != despues:
            with service._workos("update_organization_membership"):
                get_workos().user_management.update_organization_membership(
                    organization_membership_id=miembro.id,
                    **service._parametros_roles_workos(sorted(despues)),
                )
        confirmado = service._membresia(key)
        if (
            confirmado is None
            or confirmado.status != "active"
            or service._slugs(confirmado) != despues
        ):
            raise problema(
                503,
                "ROLES_PENDIENTES_CONFIRMACION",
                "WorkOS aún no confirma los roles.",
            )
        service._revocar_sesiones(key)
        repository.actualizar_rol(conn, id_usuario, ",".join(nuevos))


def _operacion(codigo: str, permiso: str, manejador: CambioRoles) -> Operacion:
    return Operacion(
        codigo,
        TIPO,
        "seguridad",
        frozenset({"ADMIN"}),
        permiso,
        manejador,
        solicitud_directa=False,
        aplicar_diferido=True,
        validar_aprobador=validar_aprobador,
        contexto_aplicacion=corte_protegido,
        # La sincronizacion pendiente la resuelve la conciliacion de E1-04.
        rechazos_transitorios=frozenset({"USUARIO_EN_CONCILIACION"}),
        confirmar_sin_efecto=(
            confirmar_sin_administrador
            if codigo == CODIGO_ADMINISTRADOR
            else confirmar_sin_efecto
        ),
        codigos_excluyentes=frozenset({CODIGO, CODIGO_ADMINISTRADOR}) - {codigo},
        # Cualquier otro administrador aprueba; nadie sin ese rol
        roles_aprobacion=(
            frozenset({"ADMIN"}) if codigo == CODIGO_ADMINISTRADOR else None
        ),
    )


def operacion_administrador() -> Operacion:
    return _operacion(
        CODIGO_ADMINISTRADOR, PERMISO_ADMINISTRADOR, CambioRoles(administrador=True)
    )


def operacion() -> Operacion | None:
    settings = get_settings()
    permiso = settings.e104_permiso_aprobar_roles.strip()
    if not settings.e104_politica_roles_activa or not permiso:
        return None
    return _operacion(CODIGO, permiso, CambioRoles())
