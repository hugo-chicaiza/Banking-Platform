"""Segregación estática de funciones. Las aprobaciones conservan su propia custodia."""

from collections.abc import Collection, Iterable

from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.database.entidad import id_actual
from app.core.security.auth import normalizar_roles
from app.modules.seguridad.funciones_catalogo import POR_ID
from app.modules.seguridad.funciones_repository import Ajustes

Par = tuple[str, str]


def activa() -> bool:
    return get_settings().segregacion_funciones_activa


def _pares(conn: Connection) -> list[Par]:
    try:
        filas = conn.execute(
            text("""
                SELECT PermisoA, PermisoB FROM Seguridad.PermisoIncompatible
                WHERE IdEntidad = :entidad ORDER BY PermisoA, PermisoB
            """),
            {"entidad": id_actual()},
        )
        pares = [(a, b) for a, b in filas]
    except SQLAlchemyError:
        raise problema(
            503,
            "SEGREGACION_NO_DISPONIBLE",
            "No pudimos verificar las incompatibilidades.",
        ) from None
    if any(a not in POR_ID or b not in POR_ID for a, b in pares):
        raise problema(
            503,
            "SEGREGACION_NO_CONFIGURADA",
            "La política contiene permisos sin una función reconocida.",
        )
    return pares


def _conflictos(
    pares: Iterable[Par], ajustes: Ajustes, roles: Collection[str]
) -> set[Par]:
    from app.modules.seguridad.funciones import habilitadas_por_roles

    habilitadas = habilitadas_por_roles(ajustes, roles)
    return {(a, b) for a, b in pares if a in habilitadas and b in habilitadas}


def _rechazar(pares: set[Par]) -> None:
    if pares:
        a, b = min(pares)
        raise problema(
            422,
            "PERMISOS_INCOMPATIBLES",
            f"El perfil combina funciones incompatibles: {a} y {b}.",
        )


def validar_asignacion(conn: Connection, roles: Collection[str]) -> None:
    if not activa() or "ADMIN" in roles:
        return
    from app.modules.seguridad import funciones

    pares = _pares(conn)
    if pares:
        ajustes = funciones._leer(conn) if funciones.activa() else {}
        _rechazar(_conflictos(pares, ajustes, roles))


def validar_edicion(
    conn: Connection, anteriores: Ajustes, nuevas: Ajustes, roles: set[str]
) -> None:
    if not activa() or anteriores == nuevas:
        return
    pares = _pares(conn)
    if not pares:
        return
    perfiles: set[tuple[str, ...]] = {(rol,) for rol in roles}
    filas = conn.execute(
        text("""
            SELECT DISTINCT RolesWorkOS FROM Organizacion.Usuarios
            WHERE IdEntidad = :entidad AND Estado = 'Activo' AND RolesWorkOS IS NOT NULL
        """),
        {"entidad": id_actual()},
    ).scalars()
    perfiles.update(normalizar_roles(texto.split(","), None) for texto in filas)
    for perfil in sorted(perfiles):
        if "ADMIN" in perfil or roles.isdisjoint(perfil):
            continue
        antes = _conflictos(pares, anteriores, perfil)
        despues = _conflictos(pares, nuevas, perfil)
        # Detectar una concesión nueva sin bloquear las correcciones parciales de
        # una configuración existente. El reporte identificará lo que falta retirar.
        _rechazar(despues - antes)
