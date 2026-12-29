"""Campos adicionales asociados a una agencia de la entidad activa."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import Connection, text

from app.core.api.errors import ProblemDetailsRoute, problema, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar, exigir_agencia_autorizada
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
    prefix="/organizacion/agencias/{id_agencia}/campos-adicionales",
    route_class=ProblemDetailsRoute,
    dependencies=[Depends(solo_parametros())],
)
_ROLES = ("ADMIN", "SUPERVISOR", "AUDITOR")
Lector = Annotated[Usuario, Depends(require_roles(*_ROLES))]
Editor = Annotated[Usuario, Depends(require_roles("ADMIN"))]
Db = Annotated[Connection, Depends(cooperativa)]
Agencia = Annotated[str, Path(pattern=r"^[0-9A-Z]{3}$")]

_OFICINA = text(
    "SELECT Estado FROM Organizacion.Agencia WHERE IdEntidad=:entidad AND IdAgencia=:recurso"
)
_BLOQUEAR = text("""
    SELECT Estado FROM Organizacion.Agencia WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdAgencia=:recurso
""")


def _contexto(
    conn: Connection, id_agencia: str, *, bloquear: bool
) -> dict[str, str | int]:
    datos = {"entidad": entidad_sesion(), "ambito": "OFICINA", "recurso": id_agencia}
    exigir_esquema(conn)
    estado = conn.scalar(_BLOQUEAR if bloquear else _OFICINA, datos)
    if estado is None or estado == "E":
        raise problema(404, "AGENCIA_NO_ENCONTRADA", "La agencia no está disponible.")
    return datos


@router.get("", openapi_extra={"x-roles": list(_ROLES)})
def consultar(
    id_agencia: Agencia, usuario: Lector, conn: Db, response: Response
) -> list[CampoVista]:
    exigir_agencia_autorizada(usuario, id_agencia)
    datos = _contexto(conn, id_agencia, bloquear=False)
    puede_editar = (
        "agencias.editar" in funciones.efectivos(usuario).funciones
        if funciones.activa()
        else "ADMIN" in usuario.roles
    )
    response.headers["Cache-Control"] = "no-store"
    return presentar_campos(
        cargar_campos(conn, datos), frozenset(usuario.roles), puede_editar
    )


@router.put("", status_code=204, openapi_extra={"x-roles": ["ADMIN"]})
def guardar(
    id_agencia: Agencia,
    entrada: CamposEntrada,
    request: Request,
    usuario: Editor,
    conn: Db,
) -> Response:
    exigir_agencia_autorizada(usuario, id_agencia)
    with (
        auditar(
            "ACTUALIZAR",
            "Parametros.CampoValor",
            usuario,
            ip_cliente(request.scope),
            "Actualización de campos adicionales de una oficina",
            id_registro=id_agencia,
        ) as auditado,
        conn.begin(),
    ):
        datos = _contexto(conn, id_agencia, bloquear=True)
        claves = guardar_valores(
            conn,
            datos,
            cargar_campos(conn, datos),
            frozenset(usuario.roles),
            entrada.valores,
        )
        auditado.confirmar(conn, cambios={"ambito": "OFICINA", "claves": claves})
    return Response(status_code=204)
