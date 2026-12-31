"""Aplica el retiro de un rol aprobado por su jefatura de certificación."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.security.auth import Usuario, codigo_agencia, slug_rol
from app.modules.auth import (
    agencias,
    agencias_repository,
    politica_roles,
    repository,
    service,
)
from app.modules.caja import repository as caja
from app.modules.seguridad import segregacion


@contextmanager
def compensar_si_falla() -> Iterator[service.Deshacer]:
    pasos: service.Deshacer = []
    try:
        yield pasos
    except Exception:
        service._deshacer(pasos)
        raise


def bloquear(conn: Connection, coop: Connection) -> None:
    service.bloquear_corte_caja(coop)
    service._serializar_cambios_administrativos(conn)


def aplicar(
    conn: Connection,
    coop: Connection,
    id_usuario: int,
    rol: str,
    responsable: Usuario,
    compensar: service.Deshacer,
) -> None:
    fila = service._cargar(conn, id_usuario, bloquear=True)
    actuales = service._roles(fila)
    key = fila["KeyUsuario"]
    if fila["Estado"] != "Activo" or not key or rol not in actuales:
        raise problema(
            409, "ACCESO_DESACTUALIZADO", "El acceso cambió. Revise el inventario."
        )
    service.impedir_edicion_durante_recuperacion(conn, id_usuario)
    if caja.jornada_abierta_de_usuario(coop, id_usuario, bloquear=False):
        raise problema(
            409,
            "CAJERO_CON_JORNADA_ABIERTA",
            "Cierre la jornada antes de retirar el rol.",
        )
    if rol == "ADMIN":
        if "ADMIN" not in responsable.roles:
            raise problema(
                403,
                "RETIRO_ROL_ADMIN_RESTRINGIDO",
                "El retiro de ADMIN requiere un administrador autorizado.",
            )
        service._validar_ultimo_admin(conn, fila)

    restantes = tuple(r for r in actuales if r != rol)
    service._validar_cambio_directo_roles(
        politica_roles.para_operaciones(), responsable.roles, actuales, restantes
    )
    if restantes:
        segregacion.validar_asignacion(conn, restantes)
        agencias.validar_matriz(
            restantes,
            agencias_repository.asignaciones(conn, id_usuario),
            codigo_agencia(fila["AgenciaID"]),
        )

    anteriores = {slug_rol(r) for r in actuales}
    deseados = {slug_rol(r) for r in restantes}
    miembro = service._membresia(key)
    if miembro is not None:
        remoto = service._slugs(miembro)
        if miembro.status != "active" or remoto not in (anteriores, deseados):
            raise problema(
                409, "ROLES_DESINCRONIZADOS", "Los roles del proveedor cambiaron."
            )
    elif restantes:
        raise problema(409, "USUARIO_NO_HABILITADO", "La membresía no está activa.")

    if not restantes:
        # WorkOS puede cerrar las sesiones al borrar la membresía.
        service._revocar_sesiones(key)
    if miembro is not None and service._slugs(miembro) != deseados:
        gestion = service.get_workos().user_management
        id_membresia = miembro.id
        restaurar = service._parametros_roles_workos(sorted(anteriores))
        if restantes:
            seleccion = service._parametros_roles_workos(sorted(deseados))
            with service._mutacion_compensable(
                "update_organization_membership",
                compensar,
                lambda: gestion.update_organization_membership(
                    organization_membership_id=id_membresia, **restaurar
                ),
            ):
                gestion.update_organization_membership(
                    organization_membership_id=id_membresia, **seleccion
                )
        else:
            organizacion = service.get_organizacion_id()

            def restaurar_membresia() -> None:
                if service._membresia(key) is None:
                    gestion.create_organization_membership(
                        user_id=key, organization_id=organizacion, **restaurar
                    )

            with service._mutacion_compensable(
                "delete_organization_membership", compensar, restaurar_membresia
            ):
                gestion.delete_organization_membership(id_membresia)
    confirmado = service._membresia(key)
    if (
        restantes
        and (
            confirmado is None
            or confirmado.status != "active"
            or service._slugs(confirmado) != deseados
        )
    ) or (not restantes and confirmado is not None):
        raise problema(
            503,
            "ROLES_PENDIENTES_CONFIRMACION",
            "El proveedor aún no confirma el retiro.",
        )
    if restantes:
        service._revocar_sesiones(key)
    repository.actualizar_rol(conn, id_usuario, ",".join(restantes))
    if not restantes:
        repository.actualizar_usuario(
            conn,
            id_usuario,
            nombres=None,
            apellidos=None,
            email=None,
            estado="Inactivo",
            agencia_id=None,
        )
