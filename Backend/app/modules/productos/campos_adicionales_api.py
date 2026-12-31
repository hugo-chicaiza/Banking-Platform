"""Lectura y guardado de campos adicionales de un producto de la entidad."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_permiso
from app.core.security.operador import auditar
from app.modules.parametros.campos_adicionales import entidad_sesion
from app.modules.parametros.campos_personales_api import rutas_personales
from app.modules.parametros.campos_valores import (
    CamposEntrada,
    CampoVista,
    cargar_campos,
    exigir_esquema,
    guardar_valores,
    presentar_campos,
)
from app.modules.seguridad import funciones

router = APIRouter()
Db = Annotated[Connection, Depends(cooperativa)]
IdProducto = Annotated[int, Path(ge=1, le=2_147_483_647)]
_LECTOR = require_permiso("prd-consultar")
_EDITOR = require_permiso("prd-editar")
Lector = Annotated[Usuario, Depends(_LECTOR)]
Editor = Annotated[Usuario, Depends(_EDITOR)]


class CamposProductoEntrada(CamposEntrada):
    pass


class CampoProductoVista(CampoVista):
    pass


_EXISTE = text("""
    SELECT EstadoProducto FROM ProductosFinancieros.Producto
    WHERE IdEntidad=:entidad AND IdProducto=:producto
""")
_BLOQUEAR = text("""
    SELECT EstadoProducto FROM ProductosFinancieros.Producto WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdProducto=:producto
""")


def _contexto(id_producto: int) -> dict[str, Any]:
    return {
        "entidad": entidad_sesion(),
        "producto": id_producto,
        "ambito": "PRODUCTO",
        "recurso": str(id_producto),
    }


def _editable(conn: Connection, datos: dict[str, Any], *, bloquear: bool) -> bool:
    exigir_esquema(conn)
    producto = conn.execute(_BLOQUEAR if bloquear else _EXISTE, datos).first()
    if producto is None:
        raise problema(404, "PRODUCTO_NO_ENCONTRADO", "El producto no existe.")
    editable = producto[0] == "Borrador"
    if bloquear and not editable:
        raise problema(
            409, "PRODUCTO_NO_EDITABLE", "Solo se editan los campos de un borrador."
        )
    return editable


def _puede_editar(usuario: Usuario) -> bool:
    return (
        "productos.editar" in funciones.efectivos(usuario).funciones
        if funciones.activa()
        else "prd-editar" in usuario.permisos
    )


def _id_recurso(id_producto: IdProducto) -> int:
    return id_producto


def _contexto_personal(
    conn: Connection, id_producto: int, usuario: Usuario, bloquear: bool
) -> tuple[dict[str, int | str], bool]:
    datos = _contexto(id_producto)
    editable = _editable(conn, datos, bloquear=bloquear)
    return datos, editable and (bloquear or _puede_editar(usuario))


@router.get(
    "/{id_producto}/campos-adicionales",
    openapi_extra={"x-permissions": ["prd-consultar"]},
)
def consultar(
    id_producto: IdProducto, usuario: Lector, conn: Db, response: Response
) -> list[CampoProductoVista]:
    response.headers["Cache-Control"] = "no-store"
    datos = _contexto(id_producto)
    editable = _editable(conn, datos, bloquear=False) and _puede_editar(usuario)
    campos = presentar_campos(
        cargar_campos(conn, datos, incluir_personales=False),
        frozenset(usuario.roles),
        editable,
    )
    return [CampoProductoVista.model_validate(campo.model_dump()) for campo in campos]


@router.put(
    "/{id_producto}/campos-adicionales",
    status_code=204,
    openapi_extra={"x-roles": ["ADMIN"]},
)
def guardar(
    id_producto: IdProducto,
    entrada: CamposProductoEntrada,
    request: Request,
    usuario: Editor,
    conn: Db,
) -> Response:
    datos = _contexto(id_producto)
    with (
        auditar(
            "ACTUALIZAR",
            "Parametros.CampoValor",
            usuario,
            ip_cliente(request.scope),
            "Actualización de campos adicionales de un producto",
            id_registro=str(id_producto),
        ) as auditado,
        conn.begin(),
    ):
        _editable(conn, datos, bloquear=True)
        claves = guardar_valores(
            conn,
            datos,
            cargar_campos(conn, datos, incluir_personales=False),
            frozenset(usuario.roles),
            entrada.valores,
        )
        auditado.confirmar(conn, cambios={"claves": claves})
    return Response(status_code=204)


router.include_router(
    rutas_personales(
        "/{id_producto}/campos-adicionales",
        _id_recurso,
        _contexto_personal,
        _LECTOR,
        _EDITOR,
        lectura={"x-permissions": ["prd-consultar"]},
        escritura={"x-permissions": ["prd-editar"]},
    )
)
