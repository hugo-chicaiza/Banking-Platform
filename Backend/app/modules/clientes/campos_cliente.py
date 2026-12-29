"""Valores adicionales no personales en la ficha del cliente."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import Connection, text

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar
from app.modules.clientes.service import validar_estado_editable
from app.modules.parametros.campos_adicionales import entidad_sesion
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

_CONSULTAR = text("""
    SELECT IdAgenciaRegistro, Estado FROM Clientes.Cliente
    WHERE IdEntidad=:entidad AND IdCliente=:id
""")
_BLOQUEAR = text("""
    SELECT IdAgenciaRegistro, Estado FROM Clientes.Cliente WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdCliente=:id
""")


def _contexto(
    conn: Connection, id_cliente: int, usuario: Usuario, *, bloquear: bool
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
        or (
            not admin_global
            and fila.IdAgenciaRegistro not in usuario.agencias_permitidas()
        )
    ):
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "El cliente no está disponible.")
    exigir_esquema(conn)
    return {
        "entidad": entidad,
        "ambito": "CLIENTE",
        "recurso": str(id_cliente),
    }, fila.Estado


@router.get("", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def consultar(
    idCliente: ClienteId, usuario: Lector, conn: Db, response: Response
) -> list[CampoVista]:
    datos, estado = _contexto(conn, idCliente, usuario, bloquear=False)
    roles = frozenset(usuario.roles)
    puede_editar = estado != "Bloqueado" and not roles.isdisjoint(ROLES_EDICION)
    if puede_editar and funciones.activa():
        puede_editar = "clientes.editar" in funciones.efectivos(usuario).funciones
    response.headers["Cache-Control"] = "no-store"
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
        datos, estado = _contexto(conn, idCliente, usuario, bloquear=True)
        validar_estado_editable(estado)
        claves = guardar_valores(
            conn,
            datos,
            cargar_campos(conn, datos, incluir_personales=False),
            frozenset(usuario.roles),
            entrada.valores,
        )
        auditado.confirmar(conn, cambios={"ambito": "CLIENTE", "claves": claves})
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
