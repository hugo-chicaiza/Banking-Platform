"""Campos adicionales de la ficha del cliente y revelación con MFA."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import Connection, text

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security import mfa
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar, exigir_id_interno
from app.modules.clientes.revelacion import EVENTO as EVENTO_REVELACION
from app.modules.clientes.schemas import DesafioRevelacion
from app.modules.clientes.service import validar_estado_editable
from app.modules.parametros import campos_personales
from app.modules.parametros.campos_adicionales import entidad_sesion
from app.modules.parametros.campos_personales import (
    SIN_CACHE as _SIN_CACHE,
)
from app.modules.parametros.campos_personales import (
    CampoPersonal,
    RevelacionPersonal,
    ValorPersonal,
)
from app.modules.parametros.campos_valores import (
    CamposEntrada,
    CampoVista,
    cargar_campos,
    exigir_esquema,
    guardar_valores,
    presentar_campos,
)
from app.modules.seguridad import funciones

router = APIRouter(
    prefix="/{idCliente}/campos-adicionales", route_class=ProblemDetailsRoute
)
ROLES_LECTURA = ("ASESOR", "SUPERVISOR", "ADMIN")
ROLES_EDICION = ("ASESOR", "ADMIN")
Lector = Annotated[Usuario, Depends(require_roles(*ROLES_LECTURA))]
Editor = Annotated[Usuario, Depends(require_roles(*ROLES_EDICION))]
ClienteId = Annotated[int, Path(gt=0, le=2_147_483_647)]
Db = Annotated[Connection, Depends(cooperativa)]
AmbitoFicha = Literal["CLIENTE", "EMPRESA"]
_ACCION_PERSONAL = "clientes.campos_personales.revelar"


_CONSULTAR = text("""
    SELECT IdAgenciaRegistro, Estado, TipoCliente FROM Clientes.Cliente
    WHERE IdEntidad=:entidad AND IdCliente=:id
""")
_BLOQUEAR = text("""
    SELECT IdAgenciaRegistro, Estado, TipoCliente FROM Clientes.Cliente WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdCliente=:id
""")


def _contexto(
    conn: Connection,
    id_cliente: int,
    usuario: Usuario,
    *,
    bloquear: bool,
    ambito: AmbitoFicha,
) -> tuple[dict[str, int | str], str]:
    roles = frozenset(usuario.roles)
    if roles.isdisjoint(ROLES_EDICION if bloquear else ROLES_LECTURA):
        raise problema(
            403, "SIN_PERMISO", "No tiene acceso a esta operación de la ficha."
        )
    entidad = entidad_sesion()
    fila = conn.execute(
        _BLOQUEAR if bloquear else _CONSULTAR,
        {"entidad": entidad, "id": id_cliente},
    ).one_or_none()
    admin_global = "ADMIN" in roles and roles.isdisjoint({"ASESOR", "CAJERO"})
    if (
        fila is None
        or fila.Estado == "Eliminado"
        or (ambito == "EMPRESA" and fila.TipoCliente != "Juridico")
        or (
            not admin_global
            and fila.IdAgenciaRegistro not in usuario.agencias_permitidas()
        )
    ):
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "El cliente no está disponible.")
    exigir_esquema(conn)
    return {
        "entidad": entidad,
        "ambito": ambito,
        "recurso": str(id_cliente),
    }, fila.Estado


def _funcion_personal(usuario: Usuario, *, editar: bool = False) -> bool:
    if not funciones.activa():
        return True
    permisos = funciones.efectivos(usuario).funciones
    return "clientes.verSensible" in permisos and (
        not editar or "clientes.editar" in permisos
    )


def _exigir_funcion_personal(usuario: Usuario, *, editar: bool = False) -> None:
    if not _funcion_personal(usuario, editar=editar):
        raise problema(
            403, "SIN_PERMISO", "No tiene acceso a esta operación de la ficha."
        )


@router.get("", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def consultar(
    idCliente: ClienteId,
    usuario: Lector,
    conn: Db,
    response: Response,
    ambito: AmbitoFicha = "CLIENTE",
) -> list[CampoVista]:
    datos, estado = _contexto(conn, idCliente, usuario, bloquear=False, ambito=ambito)
    roles = frozenset(usuario.roles)
    puede_editar = estado != "Bloqueado" and not roles.isdisjoint(ROLES_EDICION)
    if puede_editar and funciones.activa():
        puede_editar = "clientes.editar" in funciones.efectivos(usuario).funciones
    response.headers.update(_SIN_CACHE)
    return presentar_campos(
        cargar_campos(conn, datos, incluir_personales=False), roles, puede_editar
    )


@router.put("", status_code=204, openapi_extra={"x-roles": list(ROLES_EDICION)})
def guardar(
    idCliente: ClienteId,
    entrada: CamposEntrada,
    request: Request,
    usuario: Editor,
    conn: Db,
    ambito: AmbitoFicha = "CLIENTE",
) -> Response:
    with (
        auditar(
            "ACTUALIZAR",
            "Parametros.CampoValor",
            usuario,
            ip_cliente(request.scope),
            "Actualización de campos adicionales de un cliente",
            id_registro=str(idCliente),
        ) as auditado,
        conn.begin(),
    ):
        datos, estado = _contexto(
            conn, idCliente, usuario, bloquear=True, ambito=ambito
        )
        validar_estado_editable(estado)
        claves = guardar_valores(
            conn,
            datos,
            cargar_campos(conn, datos, incluir_personales=False),
            frozenset(usuario.roles),
            entrada.valores,
        )
        auditado.confirmar(conn, cambios={"ambito": ambito, "claves": claves})
    return Response(status_code=204, headers=_SIN_CACHE)


@router.get("/personales", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def consultar_personales(
    idCliente: ClienteId,
    usuario: Lector,
    conn: Db,
    response: Response,
    ambito: AmbitoFicha = "CLIENTE",
) -> list[CampoVista]:
    _exigir_funcion_personal(usuario)
    datos, estado = _contexto(conn, idCliente, usuario, bloquear=False, ambito=ambito)
    roles = frozenset(usuario.roles)
    puede_editar = (
        estado != "Bloqueado"
        and not roles.isdisjoint(ROLES_EDICION)
        and _funcion_personal(usuario, editar=True)
    )
    response.headers.update(_SIN_CACHE)
    return presentar_campos(
        cargar_campos(conn, datos, solo_personales=True, leer_valores=False),
        roles,
        puede_editar,
    )


@router.put(
    "/personales", status_code=204, openapi_extra={"x-roles": list(ROLES_EDICION)}
)
def guardar_personales(
    idCliente: ClienteId,
    entrada: CamposEntrada,
    request: Request,
    usuario: Editor,
    conn: Db,
    ambito: AmbitoFicha = "CLIENTE",
) -> Response:
    _exigir_funcion_personal(usuario, editar=True)
    with (
        auditar(
            "ACTUALIZAR",
            "Parametros.CampoValor",
            usuario,
            ip_cliente(request.scope),
            "Actualización de campos personales adicionales",
            id_registro=str(idCliente),
            codigo_generico=True,
        ) as auditado,
        conn.begin(),
    ):
        datos, estado = _contexto(
            conn, idCliente, usuario, bloquear=True, ambito=ambito
        )
        validar_estado_editable(estado)
        claves = campos_personales.guardar(conn, datos, usuario, entrada)
        auditado.confirmar(conn, cambios={"ambito": ambito, "claves": claves})
    return Response(status_code=204, headers=_SIN_CACHE)


@router.post(
    "/personales/revelacion/desafio", openapi_extra={"x-roles": list(ROLES_LECTURA)}
)
def desafiar_personal(
    idCliente: ClienteId,
    solicitud: CampoPersonal,
    usuario: Lector,
    conn: Db,
    response: Response,
    ambito: AmbitoFicha = "CLIENTE",
) -> DesafioRevelacion:
    _exigir_funcion_personal(usuario)
    exigir_id_interno(usuario.interno())
    datos, _ = _contexto(conn, idCliente, usuario, bloquear=False, ambito=ambito)
    campo = campos_personales.seleccionar(
        conn, datos, usuario, solicitud.clave, leer_valor=False
    )
    desafio = mfa.pedir_desafio(
        usuario, _ACCION_PERSONAL, campos_personales.recurso(datos, campo)
    )
    response.headers.update(_SIN_CACHE)
    return DesafioRevelacion(
        id_desafio=desafio.id_desafio,
        comprobante=desafio.comprobante,
        expira_en=desafio.expira_en,
    )


@router.post("/personales/revelacion", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def revelar_personal(
    idCliente: ClienteId,
    solicitud: RevelacionPersonal,
    request: Request,
    usuario: Lector,
    conn: Db,
    response: Response,
    ambito: AmbitoFicha = "CLIENTE",
) -> ValorPersonal:
    _exigir_funcion_personal(usuario)
    exigir_id_interno(usuario.interno())
    with (
        auditar(
            EVENTO_REVELACION,
            "Clientes.Cliente",
            usuario,
            ip_cliente(request.scope),
            "Revelación de un campo personal adicional",
            id_registro=str(idCliente),
            codigo_generico=True,
        ) as auditado,
        conn.begin(),
    ):
        datos, _ = _contexto(conn, idCliente, usuario, bloquear=False, ambito=ambito)
        campo = campos_personales.verificar(
            conn, datos, usuario, _ACCION_PERSONAL, solicitud
        )
        auditado.confirmar(conn, cambios={"idCampo": campo.id_campo})
    response.headers.update(_SIN_CACHE)
    return ValorPersonal(valor=campo.valor)
