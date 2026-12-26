"""Alta y administración de entidades.

El alta son dos transacciones con WorkOS en medio: primero se guarda la fila (sin
organización) y luego se crea la organización con `external_id` = Referencia de la fila.
Si algo falla queda pendiente y se reintenta sin duplicar.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError
from workos.exceptions import BaseRequestException, NotFoundException

from app.core.api.errors import problema
from app.core.database import entidad as entidad_actual
from app.core.database.db import get_engine
from app.core.security import modulos
from app.core.security.audit import (
    EventoAuditoria,
    Resultado,
    registrar,
    registrar_en_transaccion,
)
from app.integrations.workos_client import get_workos
from app.modules.plataforma import repository
from app.modules.plataforma.schemas import (
    EntidadAlta,
    EntidadCambio,
    EntidadPlataforma,
    ModuloCatalogo,
    ModulosEntidad,
    ModulosEntrada,
)

logger = logging.getLogger(__name__)

_TABLA = "Organizacion.Entidad"
# Sembrados en Auditoria.TipoEvento (202612251000)
_EVENTO_PLATAFORMA = {
    "alta": "PLATAFORMA_ENTIDAD_REGISTRADA",
    "edicion": "PLATAFORMA_ENTIDAD_EDITADA",
    "organizacion": "PLATAFORMA_ORGANIZACION_CREADA",
    # Sembrado en 202612251300
    "modulos": "PLATAFORMA_MODULOS_EDITADOS",
}
# La cooperativa que ya opera: su organización es la de WORKOS_ORGANIZATION_ID
_PRINCIPAL = 1


@contextmanager
def _transaccion() -> Iterator[Connection]:
    with get_engine("seguridad").begin() as conn:
        yield conn


def _salida(fila: repository.Fila) -> EntidadPlataforma:
    return EntidadPlataforma(
        id_entidad=fila["IdEntidad"],
        nombre=fila["Nombre"],
        ruc=fila["RUC"],
        estado=fila["Estado"],
        organizacion_pendiente=fila["IdOrganizacionWorkOS"] is None,
    )


def _evento(
    accion: str,
    id_entidad: int,
    actor: dict[str, Any],
    descripcion: str,
    cambios: dict[str, Any] | None = None,
    resultado: Resultado = "Exitoso",
) -> EventoAuditoria:
    return EventoAuditoria(
        accion=accion,
        tabla=_TABLA,
        id_registro=str(id_entidad),
        resultado=resultado,
        descripcion=descripcion,
        cambios=cambios,
        **actor,
    )


def _existente(
    conn: Connection, id_entidad: int, *, bloquear: bool = False
) -> repository.Fila:
    fila = repository.obtener(conn, id_entidad, bloquear=bloquear)
    if fila is None:
        raise problema(404, "ENTIDAD_NO_ENCONTRADA", "La entidad no existe.")
    return fila


def _ruc_duplicado() -> Exception:
    return problema(409, "RUC_DUPLICADO", "Ya existe una entidad con ese RUC.")


def listar() -> list[EntidadPlataforma]:
    with _transaccion() as conn:
        return [_salida(f) for f in repository.listar(conn)]


def registrar_entidad(datos: EntidadAlta, actor: dict[str, Any]) -> EntidadPlataforma:
    try:
        with _transaccion() as conn:
            if repository.ruc_en_uso(conn, datos.ruc):
                raise _ruc_duplicado()
            id_entidad = repository.insertar(conn, datos.nombre, datos.ruc)
            registrar_en_transaccion(
                conn,
                _evento(
                    _EVENTO_PLATAFORMA["alta"],
                    id_entidad,
                    actor,
                    "Alta de entidad (inactiva, sin organización)",
                    {"despues": datos.model_dump()},
                ),
            )
    except IntegrityError:
        raise _ruc_duplicado() from None
    entidad_actual.reiniciar_registro()
    try:
        return crear_organizacion(id_entidad, actor)
    except Exception as exc:  # noqa: BLE001 - la entidad ya quedó guardada
        # Un error aquí haría repetir el alta: se devuelve pendiente y se reintenta
        logger.warning("plataforma: organización pendiente tipo=%s", type(exc).__name__)
        with _transaccion() as conn:
            return _salida(_existente(conn, id_entidad))


def _organizacion_en_workos(referencia: str, nombre: str) -> str:
    """Busca por external_id antes de crear: un reintento encuentra la ya creada."""
    organizaciones = get_workos().organizations
    try:
        return organizaciones.get_organization_by_external_id(referencia).id
    except NotFoundException:
        pass
    try:
        # Sin idempotency_key: el nombre puede corregirse antes del reintento
        return organizaciones.create_organization(
            name=nombre, external_id=referencia
        ).id
    except BaseRequestException:
        # Pudo crearla otra petición a la vez; si no, se propaga el fallo original
        try:
            return organizaciones.get_organization_by_external_id(referencia).id
        except NotFoundException:
            pass
        raise


def crear_organizacion(id_entidad: int, actor: dict[str, Any]) -> EntidadPlataforma:
    """Crea (o recupera) la organización de la entidad. Repetible."""
    if id_entidad == _PRINCIPAL:
        raise problema(
            409,
            "ENTIDAD_PRINCIPAL",
            "La entidad principal usa la organización ya configurada.",
        )
    with _transaccion() as conn:
        fila = _existente(conn, id_entidad)
    if fila["IdOrganizacionWorkOS"] is not None:
        return _salida(fila)
    try:
        organizacion = _organizacion_en_workos(fila["Referencia"], fila["Nombre"])
    except (BaseRequestException, httpx.HTTPError, RuntimeError) as exc:
        logger.warning(
            "plataforma: WorkOS no creó la organización tipo=%s", type(exc).__name__
        )
        registrar(
            _evento(
                _EVENTO_PLATAFORMA["organizacion"],
                id_entidad,
                actor,
                f"No se pudo crear la organización: {type(exc).__name__}",
                resultado="Fallido",
            )
        )
        raise problema(
            503,
            "ORGANIZACION_PENDIENTE",
            "No se pudo crear la organización en WorkOS. Intente de nuevo.",
        ) from None
    with _transaccion() as conn:
        if repository.vincular_organizacion(conn, id_entidad, organizacion):
            registrar_en_transaccion(
                conn,
                _evento(
                    _EVENTO_PLATAFORMA["organizacion"],
                    id_entidad,
                    actor,
                    "Organización de WorkOS vinculada",
                    {"despues": {"idOrganizacionWorkOS": organizacion}},
                ),
            )
        fila = _existente(conn, id_entidad)
    entidad_actual.reiniciar_registro()
    return _salida(fila)


def editar(
    id_entidad: int, datos: EntidadCambio, actor: dict[str, Any]
) -> EntidadPlataforma:
    cambios = datos.model_dump(exclude_none=True)
    try:
        with _transaccion() as conn:
            fila = _existente(conn, id_entidad, bloquear=True)
            antes = {
                "nombre": fila["Nombre"],
                "ruc": fila["RUC"],
                "estado": fila["Estado"],
            }
            despues = antes | cambios
            if despues["estado"] != antes["estado"]:
                if id_entidad == _PRINCIPAL:
                    if despues["estado"] == "I":
                        raise problema(
                            409,
                            "ENTIDAD_PRINCIPAL",
                            "La entidad principal no se puede desactivar.",
                        )
                elif despues["estado"] == "A":
                    raise problema(
                        409,
                        "ACTIVACION_NO_DISPONIBLE",
                        "Todavía no se pueden activar entidades adicionales.",
                    )
            if despues != antes:
                if "ruc" in cambios and repository.ruc_en_uso(
                    conn, cambios["ruc"], id_entidad
                ):
                    raise _ruc_duplicado()
                repository.actualizar(conn, id_entidad, **despues)
                registrar_en_transaccion(
                    conn,
                    _evento(
                        _EVENTO_PLATAFORMA["edicion"],
                        id_entidad,
                        actor,
                        "Edición de entidad",
                        {"antes": antes, "despues": despues},
                    ),
                )
            fila = _existente(conn, id_entidad)
    except IntegrityError:
        raise _ruc_duplicado() from None
    entidad_actual.reiniciar_registro()
    return _salida(fila)


# --- Módulos contratados -----------------------------------------------------------


def catalogo_modulos() -> list[ModuloCatalogo]:
    return [
        ModuloCatalogo(
            codigo=m.codigo,
            nombre=m.nombre,
            base=m.base,
            dependencias=list(m.dependencias),
        )
        for m in modulos.CATALOGO
    ]


def _en_orden(id_entidad: int, contratados: set[str]) -> ModulosEntidad:
    return ModulosEntidad(
        id_entidad=id_entidad,
        modulos=[
            m.codigo for m in modulos.CATALOGO if m.base or m.codigo in contratados
        ],
    )


def leer_modulos(id_entidad: int) -> ModulosEntidad:
    with _transaccion() as conn:
        _existente(conn, id_entidad)
        return _en_orden(id_entidad, repository.modulos_contratados(conn, id_entidad))


def guardar_modulos(
    id_entidad: int, datos: ModulosEntrada, actor: dict[str, Any]
) -> ModulosEntidad:
    pedidos = set(datos.modulos)
    if pedidos - modulos.POR_CODIGO.keys():
        raise problema(422, "MODULO_DESCONOCIDO", "Hay un módulo que no existe.")
    incluidos = pedidos | {m.codigo for m in modulos.CATALOGO if m.base}
    for modulo in modulos.CATALOGO:
        faltan = [d for d in modulo.dependencias if d not in incluidos]
        if modulo.codigo in incluidos and faltan:
            raise problema(
                422,
                "DEPENDENCIA_DE_MODULO",
                f"{modulo.codigo} necesita: {', '.join(faltan)}.",
            )
    # Solo se guardan los no base
    nuevos = sorted(c for c in pedidos if not modulos.POR_CODIGO[c].base)
    with _transaccion() as conn:
        _existente(conn, id_entidad, bloquear=True)
        antes = sorted(repository.modulos_contratados(conn, id_entidad))
        if antes != nuevos:
            repository.reemplazar_modulos(conn, id_entidad, nuevos)
            registrar_en_transaccion(
                conn,
                _evento(
                    _EVENTO_PLATAFORMA["modulos"],
                    id_entidad,
                    actor,
                    "Cambio de módulos contratados",
                    {"antes": {"modulos": antes}, "despues": {"modulos": nuevos}},
                ),
            )
    modulos.reiniciar()
    return _en_orden(id_entidad, set(nuevos))
