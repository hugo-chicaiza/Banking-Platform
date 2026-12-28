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
from fastapi import HTTPException
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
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
from app.core.security.auth import Usuario
from app.integrations.workos_client import get_workos
from app.modules.auth import service as auth_service
from app.modules.auth.schemas import EstadoInvitacion, UsuarioCreate, UsuarioDetalle
from app.modules.plataforma import repository
from app.modules.plataforma.schemas import (
    EntidadAlta,
    EntidadCambio,
    EntidadInicializada,
    EntidadPlataforma,
    ModuloCatalogo,
    ModulosEntidad,
    ModulosEntrada,
    PrimerAdministradorEntrada,
)
from app.modules.plataforma.semillas import sembrar_entidad

logger = logging.getLogger(__name__)

_TABLA = "Organizacion.Entidad"
# Sembrados en Auditoria.TipoEvento (202612251000)
_EVENTO_PLATAFORMA = {
    "alta": "PLATAFORMA_ENTIDAD_REGISTRADA",
    "edicion": "PLATAFORMA_ENTIDAD_EDITADA",
    "organizacion": "PLATAFORMA_ORGANIZACION_CREADA",
    # Sembrado en 202612251300
    "modulos": "PLATAFORMA_MODULOS_EDITADOS",
    "siembra": "PLATAFORMA_ENTIDAD_SEMBRADA",
    "primer_admin": "PLATAFORMA_PRIMER_ADMIN_CREADO",
}
# La cooperativa que ya opera: su organización es la de WORKOS_ORGANIZATION_ID
_PRINCIPAL = 1


@contextmanager
def _transaccion() -> Iterator[Connection]:
    with get_engine("seguridad").begin() as conn:
        yield conn


@contextmanager
def _transaccion_entidad_seguridad() -> Iterator[Connection]:
    with get_engine("seguridad").begin() as conn:
        yield conn


@contextmanager
def _conexion_entidad_cooperativa() -> Iterator[Connection]:
    with get_engine("cooperativa").connect() as conn:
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


# --- Inicialización de cooperativa -------------------------------------------------


def _sembrar_datos_iniciales(id_entidad: int, actor: dict[str, Any]) -> None:
    try:
        sembrar_entidad(id_entidad)
    except ValueError as exc:
        registrar(
            _evento(
                _EVENTO_PLATAFORMA["siembra"],
                id_entidad,
                actor,
                f"Siembra inicial rechazada: {exc}",
                resultado="Fallido",
            )
        )
        raise problema(409, "ENTIDAD_NO_SEMBRABLE", str(exc)) from None
    except (SQLAlchemyError, RuntimeError) as exc:
        logger.warning(
            "plataforma: siembra fallida entidad=%s tipo=%s",
            id_entidad,
            type(exc).__name__,
        )
        registrar(
            _evento(
                _EVENTO_PLATAFORMA["siembra"],
                id_entidad,
                actor,
                f"No se pudo sembrar la entidad: {type(exc).__name__}",
                resultado="Fallido",
            )
        )
        raise problema(
            503,
            "SIEMBRA_NO_DISPONIBLE",
            "No se pudieron sembrar los datos iniciales. Intente de nuevo.",
        ) from None
    registrar(
        _evento(
            _EVENTO_PLATAFORMA["siembra"],
            id_entidad,
            actor,
            "Datos iniciales de la entidad sembrados",
        )
    )


def _resolver_agencia_primer_admin(id_agencia: str | None) -> str:
    with _conexion_entidad_cooperativa() as conn_coop:
        agencia = id_agencia or repository.matriz_activa(conn_coop)
        if agencia is None:
            raise problema(
                409,
                "MATRIZ_NO_ENCONTRADA",
                "La entidad no tiene una agencia matriz activa.",
            )
        auth_service._validar_agencia(conn_coop, agencia)
        return agencia


def _asegurar_primer_admin(
    datos: PrimerAdministradorEntrada, id_agencia: str, usuario: Usuario
) -> UsuarioDetalle:
    usuario_alta = UsuarioCreate(
        username=datos.username,
        nombres=datos.nombres,
        apellidos=datos.apellidos,
        email=datos.email,
        cedula=datos.cedula,
        id_agencia=id_agencia,
        rol="ADMIN",
    )
    invitacion_creada: str | None = None
    try:
        with _transaccion_entidad_seguridad() as conn_seg:
            id_existente = repository.primer_administrador_id(conn_seg)
            if id_existente is not None:
                existente = auth_service._cargar(conn_seg, id_existente, bloquear=True)
                mismo_admin = (
                    existente["NombreUsuario"] == usuario_alta.username
                    and str(existente["Email"]).lower() == usuario_alta.email
                    and existente["Cedula"] == usuario_alta.cedula
                )
                if not mismo_admin:
                    raise problema(
                        409,
                        "PRIMER_ADMIN_YA_EXISTE",
                        "La entidad ya tiene un administrador registrado.",
                    )
                if existente["KeyUsuario"] is not None:
                    return auth_service._detalle(
                        conn_seg, existente, estado_invitacion=None
                    )
                pendiente = auth_service._invitacion_pendiente(usuario_alta.email)
                estado_inv: EstadoInvitacion | None = "pending"
                if pendiente is None:
                    miembro = auth_service._resolver_sin_vinculo(conn_seg, existente)
                    if miembro is None:
                        auth_service._invitar(usuario_alta.email, "ADMIN", usuario)
                    else:
                        existente = auth_service._cargar(conn_seg, id_existente)
                        estado_inv = None
                return auth_service._detalle(
                    conn_seg, existente, estado_invitacion=estado_inv
                )

            auth_service.comprobar_alta_disponible(conn_seg, usuario_alta)
            id_nuevo = auth_service.insertar_alta(conn_seg, usuario_alta, usuario)
            if auth_service._invitacion_pendiente(usuario_alta.email) is None:
                invitacion = auth_service._invitar(usuario_alta.email, "ADMIN", usuario)
                invitacion_creada = invitacion.id
            return auth_service._detalle(
                conn_seg,
                auth_service._cargar(conn_seg, id_nuevo),
                estado_invitacion="pending",
            )
    except SQLAlchemyError as exc:
        if invitacion_creada is not None:
            id_inv = invitacion_creada
            auth_service._deshacer([lambda: auth_service._revocar_invitacion(id_inv)])
        if isinstance(exc, IntegrityError):
            raise auth_service._duplicado() from None
        raise
    except Exception:
        if invitacion_creada is not None:
            id_inv = invitacion_creada
            auth_service._deshacer([lambda: auth_service._revocar_invitacion(id_inv)])
        raise


def inicializar_entidad(
    id_entidad: int,
    datos: PrimerAdministradorEntrada,
    usuario: Usuario,
    actor: dict[str, Any],
) -> EntidadInicializada:
    """Siembra datos iniciales y crea o completa el primer administrador de la entidad.

    Idempotente: puede reintentarse tras una interrupción sin duplicar datos ni
    invitaciones. Mantiene la entidad inactiva hasta que la activación esté habilitada.
    """
    if id_entidad == _PRINCIPAL:
        raise problema(
            409,
            "ENTIDAD_PRINCIPAL",
            "La entidad principal ya opera y no admite inicialización.",
        )
    with _transaccion() as conn:
        fila = _existente(conn, id_entidad)
    organizacion = fila["IdOrganizacionWorkOS"]
    if organizacion is None:
        raise problema(
            409,
            "ORGANIZACION_PENDIENTE",
            "La entidad aún no tiene organización en WorkOS.",
        )

    _sembrar_datos_iniciales(id_entidad, actor)

    entidad_destino = entidad_actual.Entidad(
        id=id_entidad,
        organizacion=organizacion,
        activa=fila["Estado"] == "A",
    )
    try:
        with entidad_actual.en_entidad(entidad_destino):
            id_agencia = _resolver_agencia_primer_admin(datos.id_agencia)
            administrador = _asegurar_primer_admin(datos, id_agencia, usuario)
    except HTTPException as exc:
        registrar(
            _evento(
                _EVENTO_PLATAFORMA["primer_admin"],
                id_entidad,
                actor,
                f"No se pudo crear el primer administrador: {exc.status_code}",
                resultado="Fallido",
            )
        )
        raise
    except SQLAlchemyError as exc:
        logger.warning(
            "plataforma: primer admin fallido entidad=%s tipo=%s",
            id_entidad,
            type(exc).__name__,
        )
        registrar(
            _evento(
                _EVENTO_PLATAFORMA["primer_admin"],
                id_entidad,
                actor,
                f"No se pudo crear el primer administrador: {type(exc).__name__}",
                resultado="Fallido",
            )
        )
        raise problema(
            503,
            "PRIMER_ADMIN_NO_DISPONIBLE",
            "No se pudo crear el primer administrador. Intente de nuevo.",
        ) from None

    registrar(
        _evento(
            _EVENTO_PLATAFORMA["primer_admin"],
            id_entidad,
            actor,
            "Primer administrador de la entidad creado",
            {
                "despues": {
                    "idUsuario": administrador.id_usuario,
                    "idAgencia": administrador.id_agencia,
                    "rol": "ADMIN",
                }
            },
        )
    )
    return EntidadInicializada(
        entidad=_salida(fila),
        sembrada=True,
        administrador=administrador,
    )
