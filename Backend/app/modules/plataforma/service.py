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
from workos.types.user_management import OrganizationMembership

from app.core.api.errors import problema
from app.core.api.validaciones import DE_RAZON_SOCIAL, exigir
from app.core.config.settings import get_settings
from app.core.database import entidad as entidad_actual
from app.core.database.db import get_engine
from app.core.security import modulos
from app.core.security.audit import (
    EventoAuditoria,
    Resultado,
    registrar,
    registrar_en_transaccion,
)
from app.core.security.auth import (
    Usuario,
    codigo_agencia,
    normalizar_roles,
    slug_rol,
)
from app.core.security.operador import exigir_id_interno
from app.core.security.plataforma import impedir_cambio_de_administrador
from app.integrations.workos_client import get_organizacion_id, get_workos
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.servicio import Servicio
from app.modules.auth import agencias, agencias_repository, aprobacion_alta
from app.modules.auth import repository as auth_repository
from app.modules.auth import service as auth_service
from app.modules.auth.schemas import UsuarioCreate, UsuarioDetalle
from app.modules.plataforma import repository
from app.modules.plataforma.schemas import (
    ADMINISTRADORES_REQUERIDOS,
    AdministradorAgregado,
    AdministradoresEntidad,
    AdministradorSinIngresar,
    EntidadAlta,
    EntidadCambio,
    EntidadInicializacion,
    EntidadInicializada,
    EntidadPlataforma,
    ModuloCatalogo,
    ModulosEntidad,
    ModulosEntrada,
    PrimerAdministradorEntrada,
)
from app.modules.plataforma.semillas import PLANTILLA_POR_DEFECTO, sembrar_entidad
from app.modules.seguridad import segregacion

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
# Objetivo de las solicitudes de rol en la cola de aprobaciones (aprobacion_roles.TIPO)
_TIPO_ROLES = "UsuarioRoles"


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


# EngineEdition de Azure SQL Database y Managed Instance
_MOTORES_AZURE = frozenset({5, 8})


def _motor_local(estado: repository.Fila) -> bool:
    return estado["Motor"] is not None and estado["Motor"] not in _MOTORES_AZURE


def _base_apta(estado: repository.Fila) -> bool:
    return str(estado["Base"]).endswith("_desechable") and estado["Marca"] == "1"


def _aislada(estado: repository.Fila) -> bool:
    return estado["Exento"] != 1 and estado["Propias"] > 0 and estado["SinAislar"] == 0


def _comprobar_activacion(fila: repository.Fila, actor: dict[str, Any]) -> None:
    """409 con lo que falta para activar una cooperativa adicional. Lee con conexiones
    nuevas en la entidad destino, con la fila del registro ya bloqueada por quien llama."""
    id_entidad = fila["IdEntidad"]
    organizacion = fila["IdOrganizacionWorkOS"]
    destino = entidad_actual.Entidad(id_entidad, organizacion, activa=False)
    try:
        with entidad_actual.en_entidad(destino):
            with _conexion_entidad_cooperativa() as conn:
                matriz = repository.matriz_activa(conn)
                cooperativa = repository.aislamiento(conn)
            with _transaccion_entidad_seguridad() as conn:
                administradores = repository.administradores(conn, habilitado=True)
                # Quien nunca recibió invitación no puede entrar: no cuenta
                if organizacion is not None:
                    sin_acceso = {
                        id_usuario
                        for id_usuario, _, email in repository.administradores_sin_vinculo(
                            conn
                        )
                        if not _puede_entrar(email)
                    }
                    administradores = [
                        i for i in administradores if i not in sin_acceso
                    ]
                seguridad = repository.aislamiento(conn)
                accesos = repository.accesos_por_rol(conn)
        # La matriz y el administrador existen aunque fallara el segundo paso de la
        # siembra: los accesos por rol se comparan con los de la plantilla
        with (
            entidad_actual.en_entidad(entidad_actual.Entidad(PLANTILLA_POR_DEFECTO)),
            _transaccion_entidad_seguridad() as conn,
        ):
            plantilla = repository.accesos_por_rol(conn)
    except (SQLAlchemyError, RuntimeError) as exc:
        logger.warning(
            "plataforma: activación sin comprobar entidad=%s tipo=%s",
            id_entidad,
            type(exc).__name__,
        )
        raise problema(
            503,
            "ACTIVACION_NO_COMPROBADA",
            "No se pudo comprobar la entidad. Intente de nuevo.",
        ) from None
    bases = (cooperativa, seguridad)
    # En el desarrollo compartido nombrado no se piden motor local ni bases desechables
    compartido = get_settings().activacion_en_servidor_dev
    sin_accesos = any(plantilla[c] and not accesos[c] for c in plantilla)
    faltan = [
        motivo
        for motivo, cumple in (
            ("la organización en WorkOS", organizacion is not None),
            (
                "un SQL Server que no sea Azure",
                compartido or all(map(_motor_local, bases)),
            ),
            ("sembrar los datos iniciales", matriz is not None and not sin_accesos),
            (
                "dos administradores habilitados, con invitación vigente o ya ingresados",
                len(administradores) >= ADMINISTRADORES_REQUERIDOS,
            ),
            (
                "marcar las bases como desechables",
                compartido or all(map(_base_apta, bases)),
            ),
            ("activar las políticas de aislamiento", all(map(_aislada, bases))),
        )
        if not cumple
    ]
    if not faltan:
        return
    detalle = f"Antes de activar falta: {'; '.join(faltan)}."
    registrar(
        _evento(
            _EVENTO_PLATAFORMA["edicion"],
            id_entidad,
            actor,
            f"Activación rechazada. {detalle}",
            resultado="Fallido",
        )
    )
    raise problema(409, "ACTIVACION_INCOMPLETA", detalle)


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
            if despues["nombre"] != antes["nombre"]:
                exigir(cambios, nombre=DE_RAZON_SOCIAL)
            if despues["estado"] != antes["estado"]:
                if id_entidad == _PRINCIPAL:
                    if despues["estado"] == "I":
                        raise problema(
                            409,
                            "ENTIDAD_PRINCIPAL",
                            "La entidad principal no se puede desactivar.",
                        )
                elif despues["estado"] == "A":
                    if not get_settings().permite_activar_entidades:
                        raise problema(
                            409,
                            "ACTIVACION_NO_DISPONIBLE",
                            "Todavía no se pueden activar entidades adicionales.",
                        )
                    _comprobar_activacion(fila, actor)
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


def _sembrar_datos_iniciales(
    id_entidad: int, actor: dict[str, Any], id_usuario: int | None = None
) -> None:
    """Sin `id_usuario` crea la matriz y los catálogos; con él completa los accesos
    por rol, que exigen un usuario de la entidad. Repetible."""
    try:
        sembrar_entidad(id_entidad, id_usuario=id_usuario)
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


@contextmanager
def _en_la_entidad(
    destino: entidad_actual.Entidad, actor: dict[str, Any]
) -> Iterator[None]:
    """Paso del primer administrador con las conexiones en la entidad destino. Los
    fallos se auditan fuera del bloque, en la entidad de quien pide."""
    try:
        with entidad_actual.en_entidad(destino):
            yield
    except HTTPException as exc:
        registrar(
            _evento(
                _EVENTO_PLATAFORMA["primer_admin"],
                destino.id,
                actor,
                f"No se pudo completar el primer administrador: {exc.status_code}",
                resultado="Fallido",
            )
        )
        raise
    except (SQLAlchemyError, RuntimeError) as exc:
        logger.warning(
            "plataforma: primer admin fallido entidad=%s tipo=%s",
            destino.id,
            type(exc).__name__,
        )
        registrar(
            _evento(
                _EVENTO_PLATAFORMA["primer_admin"],
                destino.id,
                actor,
                f"No se pudo completar el primer administrador: {type(exc).__name__}",
                resultado="Fallido",
            )
        )
        raise problema(
            503,
            "PRIMER_ADMIN_NO_DISPONIBLE",
            "No se pudo crear el primer administrador. Intente de nuevo.",
        ) from None


def _emparejar(
    conn: Connection, entradas: list[PrimerAdministradorEntrada]
) -> list[int | None]:
    """Qué administrador ya registrado corresponde a cada entrada: el que coincide en
    usuario, correo o cédula y, si no hay, el que quede sin pareja (se corrige)."""
    registrados = [
        auth_service._cargar(conn, id_, bloquear=True)
        for id_ in repository.administradores(conn)
    ]
    parejas: list[int | None] = []
    for datos in entradas:
        pareja = next(
            (
                fila
                for fila in registrados
                if fila["NombreUsuario"] == datos.username
                or str(fila["Email"]).lower() == datos.email
                or fila["Cedula"] == datos.cedula
            ),
            None,
        )
        if pareja is not None:
            registrados.remove(pareja)
        parejas.append(pareja["UsuarioID"] if pareja is not None else None)
    return [
        id_ if id_ is not None or not registrados else registrados.pop(0)["UsuarioID"]
        for id_ in parejas
    ]


def _ya_ingreso() -> HTTPException:
    return problema(
        409,
        "PRIMER_ADMIN_YA_EXISTE",
        "La entidad ya tiene un administrador que ingresó; sus datos se "
        "cambian desde la administración de usuarios de la cooperativa.",
    )


def _exigir_corregible(
    conn: Connection, id_existente: int, datos: PrimerAdministradorEntrada
) -> None:
    """Sin efectos: rechaza antes de sembrar un cambio a quien ya ingresó."""
    fila = auth_service._cargar(conn, id_existente)
    if fila["KeyUsuario"] is not None and (
        fila["NombreUsuario"],
        str(fila["Email"]).lower(),
        fila["Cedula"],
    ) != (datos.username, datos.email, datos.cedula):
        raise _ya_ingreso()


def _corregir_admin(
    conn: Connection,
    id_existente: int,
    datos: PrimerAdministradorEntrada,
    usuario: Usuario,
) -> list[str]:
    """Campos corregidos ahora. Los datos solo se corrigen mientras nunca se haya
    vinculado a WorkOS; después, otro usuario, correo o cédula es 409."""
    fila = auth_service._cargar(conn, id_existente, bloquear=True)
    correo = str(fila["Email"]).lower()
    distintos = [
        campo
        for campo, actual, pedido in (
            ("username", fila["NombreUsuario"], datos.username),
            ("email", correo, datos.email),
            ("cedula", fila["Cedula"], datos.cedula),
            ("nombres", fila["Nombres"], datos.nombres),
            ("apellidos", fila["Apellidos"], datos.apellidos),
        )
        if actual != pedido
    ]
    if fila["KeyUsuario"] is not None:
        if {"username", "email", "cedula"} & set(distintos):
            raise _ya_ingreso()
        return []
    if not distintos:
        return []

    # La concesión de plataforma va con el UsuarioID: no se le cambia el titular
    impedir_cambio_de_administrador(id_existente, exigir_id_interno(usuario.interno()))
    if auth_repository.existe_duplicado(
        conn,
        username=datos.username,
        email=datos.email,
        cedula=datos.cedula,
        excluir_id=id_existente,
    ):
        raise auth_service._duplicado()
    if "email" in distintos:
        conocido = auth_service._usuario_workos(correo)
        if conocido and auth_service._membresia(conocido.id):
            raise problema(
                409,
                "PRIMER_ADMIN_YA_ACEPTO",
                "La invitación anterior ya fue aceptada. Retire esa membresía en "
                "WorkOS y repita la solicitud.",
            )
        for invitacion in auth_service._invitaciones_pendientes(correo):
            auth_service._revocar_invitacion(invitacion.id)
    repository.corregir_administrador_sin_vinculo(
        conn,
        id_existente,
        username=datos.username,
        nombres=datos.nombres,
        apellidos=datos.apellidos,
        email=datos.email,
        cedula=datos.cedula,
    )
    return distintos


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


def _alta_de_administrador(datos: PrimerAdministradorEntrada) -> UsuarioCreate:
    return UsuarioCreate(
        username=datos.username,
        nombres=datos.nombres,
        apellidos=datos.apellidos,
        email=datos.email,
        cedula=datos.cedula,
        id_agencia=_resolver_agencia_primer_admin(datos.id_agencia),
        rol="ADMIN",
    )


def _insertar_administrador(
    conn: Connection, alta: UsuarioCreate, usuario: Usuario
) -> int:
    auth_service.comprobar_alta_disponible(conn, alta)
    # El solicitante es de otra entidad: no puede figurar como autor aquí
    return auth_service.insertar_alta(conn, alta, usuario, autoasignado=True)


def _completar_administradores(
    id_entidad: int,
    entradas: list[PrimerAdministradorEntrada],
    usuario: Usuario,
    actor: dict[str, Any],
) -> list[tuple[int, bool, list[str]]]:
    """Por cada entrada (UsuarioID, si se creó ahora, campos corregidos). Los dos
    quedan en la misma transacción; todavía sin invitación."""
    altas = [_alta_de_administrador(datos) for datos in entradas]
    try:
        with _transaccion_entidad_seguridad() as conn:
            # Dos peticiones a la vez no crean administradores de más
            auth_service._serializar_cambios_administrativos(conn)
            resultado: list[tuple[int, bool, list[str]]] = []
            for datos, alta, existente in zip(
                entradas, altas, _emparejar(conn, entradas), strict=True
            ):
                if existente is None:
                    nuevo = _insertar_administrador(conn, alta, usuario)
                    resultado.append((nuevo, True, []))
                else:
                    corregidos = _corregir_admin(conn, existente, datos, usuario)
                    resultado.append((existente, False, corregidos))
            for id_admin, creado, corregidos in resultado:
                if creado or corregidos:
                    _registrar_concesion(conn, id_entidad, actor, id_admin, corregidos)
            return resultado
    except IntegrityError:
        raise auth_service._duplicado() from None


def _asegurar_rol_admin(membresia: OrganizationMembership) -> None:
    """La membresía del primer administrador queda activa y con el rol ADMIN."""
    if membresia.status != "active":
        raise problema(
            409,
            "ADMIN_INACTIVO_EN_WORKOS",
            "La membresía está inactiva en WorkOS. Actívela y repita la solicitud.",
        )
    rol = slug_rol("ADMIN")
    if rol in auth_service._slugs(membresia):
        return
    with auth_service._workos("update_organization_membership"):
        auth_service.get_workos().user_management.update_organization_membership(
            organization_membership_id=membresia.id, role_slug=rol
        )


def _invitar_primer_admin(id_usuario: int, usuario: Usuario) -> UsuarioDetalle:
    """Vincula a quien ya es miembro o lo invita a la organización de la entidad,
    siempre como ADMIN. Repetible."""
    with _transaccion_entidad_seguridad() as conn:
        fila = auth_service._cargar(conn, id_usuario, bloquear=True)
        email = str(fila["Email"])
        llave = fila["KeyUsuario"]
        if llave is not None:
            membresia = auth_service._membresia(llave)
            if membresia is None:
                raise problema(
                    409,
                    "ADMIN_SIN_MEMBRESIA",
                    "El administrador ya no es miembro de la organización en WorkOS.",
                )
            _asegurar_rol_admin(membresia)
            return auth_service._detalle(conn, fila)

        # Un usuario de WorkOS de otra organización no es miembro: se le invita
        conocido = auth_service._usuario_workos(email)
        membresia = auth_service._membresia(conocido.id) if conocido else None
        if conocido and membresia:
            if not conocido.email_verified:
                raise problema(
                    409,
                    "EMAIL_SIN_VERIFICAR",
                    "El correo no está verificado en WorkOS. Verifíquelo y repita "
                    "la solicitud.",
                )
            _asegurar_rol_admin(membresia)
            auth_service._resolver_sin_vinculo(conn, fila)
            return auth_service._detalle(conn, auth_service._cargar(conn, id_usuario))

        # WorkOS no informa el rol de una invitación pendiente: se reemplaza
        for invitacion in auth_service._invitaciones_pendientes(email):
            auth_service._revocar_invitacion(invitacion.id)
        auth_service._invitar(email, "ADMIN", usuario)
        return auth_service._detalle(conn, fila, estado_invitacion="pending")


def inicializar_entidad(
    id_entidad: int,
    datos: EntidadInicializacion,
    usuario: Usuario,
    actor: dict[str, Any],
) -> EntidadInicializada:
    """Siembra datos iniciales y crea o completa los dos administradores de la entidad.

    Puede reintentarse tras una interrupción sin duplicar datos; la invitación pendiente
    se reemplaza. Solo para entidades inactivas; activarlas es un paso aparte (`editar`).
    """
    if id_entidad == _PRINCIPAL:
        raise problema(
            409,
            "ENTIDAD_PRINCIPAL",
            "La entidad principal ya opera y no admite inicialización.",
        )
    with _transaccion() as conn:
        fila = _existente(conn, id_entidad)
    if fila["Estado"] == "A":
        raise problema(
            409,
            "ENTIDAD_YA_ACTIVA",
            "La entidad ya está activa: sus usuarios se administran desde ella.",
        )
    organizacion = fila["IdOrganizacionWorkOS"]
    if organizacion is None:
        raise problema(
            409,
            "ORGANIZACION_PENDIENTE",
            "La entidad aún no tiene organización en WorkOS.",
        )
    destino = entidad_actual.Entidad(
        id=id_entidad, organizacion=organizacion, activa=False
    )

    entradas = datos.administradores
    # Un administrador distinto se rechaza antes de sembrar
    with _en_la_entidad(destino, actor), _transaccion_entidad_seguridad() as conn:
        auth_service._serializar_cambios_administrativos(conn)
        parejas = _emparejar(conn, entradas)
        for entrada, existente in zip(entradas, parejas, strict=True):
            if existente is not None:
                _exigir_corregible(conn, existente, entrada)
    if all(existente is None for existente in parejas):
        _sembrar_datos_iniciales(id_entidad, actor)
    with _en_la_entidad(destino, actor):
        completados = _completar_administradores(id_entidad, entradas, usuario, actor)
    for id_admin, creado, corregidos in completados:
        if creado or corregidos:
            accion = "creado" if creado else "corregido"
            _auditar_concesion(
                id_entidad,
                actor,
                id_admin,
                f"Administrador de la entidad {accion}",
                corregidos,
            )

    ids = [id_admin for id_admin, _, _ in completados]
    _sembrar_datos_iniciales(id_entidad, actor, id_usuario=ids[0])
    registrar(
        _evento(
            _EVENTO_PLATAFORMA["siembra"],
            id_entidad,
            actor,
            "Datos iniciales de la entidad sembrados",
        )
    )
    with _en_la_entidad(destino, actor):
        invitados = [_invitar_primer_admin(id_admin, usuario) for id_admin in ids]
    return EntidadInicializada(
        entidad=_salida(fila), sembrada=True, administradores=invitados
    )


def _registrar_concesion(
    conn: Connection,
    id_entidad: int,
    actor: dict[str, Any],
    id_usuario: int,
    corregidos: list[str] | None = None,
) -> None:
    """Constancia en la entidad que recibe al administrador, en la misma transacción
    que lo concede: sin registro no hay concesión. Quien opera la plataforma no es
    usuario de esa entidad, así que va por su id del proveedor."""
    despues: dict[str, Any] = {
        "idUsuario": id_usuario,
        "rol": "ADMIN",
        "operador": actor["sujeto"],
    }
    if corregidos:
        despues["camposCorregidos"] = corregidos
    registrar_en_transaccion(
        conn,
        EventoAuditoria(
            accion=_EVENTO_PLATAFORMA["primer_admin"],
            tabla=_TABLA,
            id_registro=str(id_entidad),
            resultado="Exitoso",
            usuario=None,
            ip=actor["ip"],
            descripcion="Rol Administrador concedido por la plataforma",
            cambios={"despues": despues},
        ),
    )


def _auditar_concesion(
    id_entidad: int,
    actor: dict[str, Any],
    id_usuario: int,
    descripcion: str,
    corregidos: list[str] | None = None,
) -> None:
    # Sin datos personales: solo quién (id) y qué campos se corrigieron
    despues: dict[str, Any] = {"idUsuario": id_usuario, "rol": "ADMIN"}
    if corregidos:
        despues["camposCorregidos"] = corregidos
    registrar(
        _evento(
            _EVENTO_PLATAFORMA["primer_admin"],
            id_entidad,
            actor,
            descripcion,
            {"despues": despues},
        )
    )


def _destino_con_organizacion(id_entidad: int) -> entidad_actual.Entidad:
    """Cualquier entidad, activa o no, también la principal."""
    with _transaccion() as conn:
        fila = _existente(conn, id_entidad)
    organizacion = fila["IdOrganizacionWorkOS"]
    if organizacion is None and id_entidad != _PRINCIPAL:
        raise problema(
            409,
            "ORGANIZACION_PENDIENTE",
            "La entidad aún no tiene organización en WorkOS.",
        )
    return entidad_actual.Entidad(
        id=id_entidad, organizacion=organizacion, activa=fila["Estado"] == "A"
    )


def _administradores_vigentes(conn: Connection) -> list[int]:
    """Activos o invitados con el rol, en la copia local o en el proveedor. Si WorkOS
    no responde no se concede nada."""
    with auth_service._workos("list_organization_memberships"):
        gestion = auth_service.get_workos().user_management
        con_rol = {
            m.user_id
            for m in gestion.list_organization_memberships(
                organization_id=get_organizacion_id(), statuses=["active"]
            )
            if slug_rol("ADMIN") in auth_service._slugs(m)
        }
    return repository.administradores(conn, habilitado=True, vinculados=con_rol)


def _puede_entrar(email: str) -> bool:
    """Tiene una invitación vigente o ya la aceptó."""
    if auth_service._invitaciones_pendientes(email):
        return True
    conocido = auth_service._usuario_workos(email)
    return conocido is not None and auth_service._membresia(conocido.id) is not None


def reenviar_invitacion(
    id_entidad: int, id_usuario: int, usuario: Usuario, actor: dict[str, Any]
) -> AdministradorAgregado:
    """Para quien ya tiene el rol y todavía no ingresó: falló o venció la invitación.
    No concede nada."""
    destino = _destino_con_organizacion(id_entidad)
    with _en_la_entidad(destino, actor):
        with _transaccion_entidad_seguridad() as conn:
            sin_ingresar = repository.administradores_sin_vinculo(conn)
        if id_usuario not in [fila[0] for fila in sin_ingresar]:
            raise problema(
                409,
                "INVITACION_NO_APLICA",
                "Ese usuario no es un administrador pendiente de ingresar.",
            )
        detalle = _invitar_primer_admin(id_usuario, usuario)
        with _transaccion_entidad_seguridad() as conn:
            vigentes = len(_administradores_vigentes(conn))
    registrar(
        _evento(
            _EVENTO_PLATAFORMA["primer_admin"],
            id_entidad,
            actor,
            "Invitación de administrador reenviada",
            {"despues": {"idUsuario": id_usuario}},
        )
    )
    return AdministradorAgregado(vigentes=vigentes, administrador=detalle)


def contar_administradores(
    id_entidad: int, actor: dict[str, Any]
) -> AdministradoresEntidad:
    destino = _destino_con_organizacion(id_entidad)
    with _en_la_entidad(destino, actor), _transaccion_entidad_seguridad() as conn:
        vigentes = len(_administradores_vigentes(conn))
        return AdministradoresEntidad(
            vigentes=vigentes,
            sin_ingresar=[
                AdministradorSinIngresar(
                    id_usuario=id_usuario,
                    username=username,
                    email=email,
                    invitacion_vigente=_puede_entrar(email),
                )
                for id_usuario, username, email in repository.administradores_sin_vinculo(
                    conn
                )
            ],
        )


def _promover_vinculado(
    conn: Connection, fila: auth_repository.Fila, deshacer: auth_service.Deshacer
) -> None:
    """Suma Administrador a quien ya ingresó, conservando sus demás roles. En
    `deshacer` deja cómo devolver los roles del proveedor si la transacción no se
    confirma."""
    anteriores = auth_service._roles(fila)
    nuevos = normalizar_roles([*anteriores, "ADMIN"], None)
    key = fila["KeyUsuario"]
    membresia = auth_service._membresia(key)
    if membresia is None or membresia.status != "active":
        raise problema(
            409,
            "MEMBRESIA_INACTIVA",
            "La membresía del usuario no está activa en el proveedor de identidad.",
        )
    if auth_service._slugs(membresia) != {slug_rol(rol) for rol in anteriores}:
        raise problema(
            409, "ROLES_DESINCRONIZADOS", "La membresía no coincide con SQL."
        )
    auth_repository.actualizar_rol(conn, fila["UsuarioID"], ",".join(nuevos))

    def poner(roles: list[str]) -> None:
        seleccion = auth_service._parametros_roles_workos(
            sorted(slug_rol(rol) for rol in roles)
        )
        auth_service.get_workos().user_management.update_organization_membership(
            organization_membership_id=membresia.id, **seleccion
        )

    # Antes de la llamada: un fallo transitorio no confirma que no se aplicó
    deshacer.append(lambda: poner(list(anteriores)))
    with auth_service._workos("update_organization_membership"):
        poner(list(nuevos))
    auth_service._revocar_sesiones(key)


def _reemplazar_solicitudes(conn: Connection, tipo: str, objetivo: str) -> None:
    """La concesión deja sin objeto lo que la cooperativa tenga pendiente sobre la
    misma persona: se cancela en esta transacción. Lo ya aprobado puede haber cambiado
    sus accesos en el proveedor, así que eso se termina antes."""
    organizacion = get_organizacion_id()
    abiertas = repository.solicitudes_abiertas(conn, organizacion, tipo, objetivo)
    if any(estado != "Pendiente" for _, estado in abiertas):
        raise problema(
            409,
            "SOLICITUD_DE_ROLES_EN_CURSO",
            "Hay un cambio aprobado sobre este usuario que aún se está aplicando. "
            "Complételo o ciérrelo antes.",
        )
    for id_solicitud, _ in abiertas:
        Servicio.cancelar_en(
            conn,
            id_solicitud,
            organizacion,
            "CONCEDIDO_POR_PLATAFORMA",
            ContextoAuditoria(canal="SISTEMA"),
        )


def _conceder_administrador(
    conn: Connection,
    datos: PrimerAdministradorEntrada,
    alta: UsuarioCreate,
    usuario: Usuario,
    misma_entidad: bool,
    deshacer: auth_service.Deshacer,
) -> tuple[int, str | None]:
    """(UsuarioID, qué se concedió). Sin concesión cuando es la invitación pendiente
    de la misma persona, que solo se reenvía."""
    vigentes = _administradores_vigentes(conn)
    ids = repository.usuarios_por_identidad(
        conn, username=datos.username, email=datos.email, cedula=datos.cedula
    )
    if not ids:
        _reemplazar_solicitudes(
            conn, aprobacion_alta.TIPO, aprobacion_alta.objetivo(alta).id
        )
        return _insertar_administrador(conn, alta, usuario), "creado"
    fila = auth_service._cargar(conn, ids[0], bloquear=True)
    registrado = (
        fila["NombreUsuario"].casefold(),
        str(fila["Email"]).casefold(),
        fila["Cedula"],
    )
    pedido = (datos.username.casefold(), datos.email.casefold(), datos.cedula)
    if len(ids) > 1 or registrado != pedido:
        raise auth_service._duplicado()
    id_usuario = fila["UsuarioID"]
    if id_usuario in vigentes and fila["KeyUsuario"] is None:
        return id_usuario, None
    if id_usuario in vigentes:
        raise problema(409, "YA_ES_ADMINISTRADOR", "Ese usuario ya es administrador.")
    if fila["Estado"] not in ("Activo", "Invitado") or fila["KeyUsuario"] == "sys":
        raise problema(
            409,
            "USUARIO_NO_HABILITADO",
            "El usuario no está activo ni invitado; revise su estado antes.",
        )
    if misma_entidad and id_usuario == usuario.interno():
        raise problema(403, "SIN_PERMISO", "No puede concederse el rol a sí mismo.")
    _reemplazar_solicitudes(conn, _TIPO_ROLES, str(id_usuario))
    # La invitación lleva un solo rol; quien ya ingresó conserva los suyos
    nuevos = normalizar_roles(
        ["ADMIN"]
        if fila["KeyUsuario"] is None
        else [*auth_service._roles(fila), "ADMIN"],
        None,
    )
    segregacion.validar_asignacion(conn, nuevos)
    agencias.validar_matriz(
        nuevos,
        agencias_repository.asignaciones(conn, id_usuario),
        codigo_agencia(fila["AgenciaID"]),
    )
    if fila["KeyUsuario"] is None:
        auth_repository.actualizar_rol(conn, id_usuario, ",".join(nuevos))
    else:
        _promover_vinculado(conn, fila, deshacer)
    return id_usuario, "concedido"


def agregar_administrador(
    id_entidad: int,
    datos: PrimerAdministradorEntrada,
    usuario: Usuario,
    actor: dict[str, Any],
) -> AdministradorAgregado:
    """La plataforma puede crear administradores en cualquier entidad, activa o no,
    las veces que haga falta. Los que pida la propia cooperativa siguen necesitando
    la aprobación de un segundo administrador."""
    misma_entidad = id_entidad == entidad_actual.id_actual()
    destino = _destino_con_organizacion(id_entidad)
    with _en_la_entidad(destino, actor):
        alta = _alta_de_administrador(datos)
        deshacer: auth_service.Deshacer = []
        try:
            with _transaccion_entidad_seguridad() as conn:
                auth_service._serializar_cambios_administrativos(conn)
                id_admin, concedido = _conceder_administrador(
                    conn, datos, alta, usuario, misma_entidad, deshacer
                )
                if concedido:
                    _registrar_concesion(conn, id_entidad, actor, id_admin)
        except Exception as exc:
            # Tampoco si falla la confirmación: el rol no queda sin registro
            auth_service._deshacer(deshacer)
            if isinstance(exc, IntegrityError):
                raise auth_service._duplicado() from None
            raise
    if concedido:
        _auditar_concesion(
            id_entidad, actor, id_admin, f"Administrador de la entidad {concedido}"
        )
    with _en_la_entidad(destino, actor):
        with _transaccion_entidad_seguridad() as conn:
            fila = auth_service._cargar(conn, id_admin)
            detalle = (
                auth_service._detalle(conn, fila)
                if fila["KeyUsuario"] is not None
                else None
            )
        if detalle is None:
            detalle = _invitar_primer_admin(id_admin, usuario)
        with _transaccion_entidad_seguridad() as conn:
            vigentes = len(_administradores_vigentes(conn))
    return AdministradorAgregado(vigentes=vigentes, administrador=detalle)
