"""Valores de los campos adicionales del canal en la entidad de la sesión."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_roles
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

router = APIRouter(prefix="/canales/{id_canal}/campos-adicionales")
ROLES_LECTURA = ("ADMIN", "ASESOR", "SUPERVISOR")
_LECTOR = require_roles(*ROLES_LECTURA)
_EDITOR = require_roles("ADMIN")
Lector = Annotated[Usuario, Depends(_LECTOR)]
Editor = Annotated[Usuario, Depends(_EDITOR)]
Db = Annotated[Connection, Depends(cooperativa)]
Canal = Annotated[int, Path(gt=0, le=2_147_483_647)]

_CANAL = text(
    "SELECT 1 FROM Canal.Canal WITH (HOLDLOCK) WHERE IdCanal=:canal AND Estado='A'"
)
_BLOQUEAR = text("""
    DECLARE @resultado int;
    EXEC @resultado = sys.sp_getapplock @Resource=:recurso, @LockMode='Exclusive',
         @LockOwner='Transaction', @LockTimeout=5000;
    SELECT @resultado;
""")


def _contexto(conn: Connection, id_canal: int, entidad: int) -> dict[str, int | str]:
    exigir_esquema(conn)
    if conn.execute(_CANAL, {"canal": id_canal}).scalar() is None:
        raise problema(404, "CANAL_NO_ENCONTRADO", "El canal no está disponible.")
    return {"entidad": entidad, "ambito": "CANAL", "recurso": str(id_canal)}


def _puede_editar(usuario: Usuario) -> bool:
    return (
        "catalogos.editar" in funciones.efectivos(usuario).funciones
        if funciones.activa()
        else "ADMIN" in usuario.roles
    )


def _bloquear_valores(conn: Connection, entidad: int, id_canal: int) -> None:
    recurso = f"Parametros.CampoValor:{entidad}:CANAL:{id_canal}"
    resultado = conn.execute(_BLOQUEAR, {"recurso": recurso}).scalar_one()
    if resultado < 0:
        raise problema(
            409,
            "CAMPOS_EN_EDICION",
            "No se pudieron reservar los campos para edición.",
        )


def _id_recurso(id_canal: Canal) -> int:
    return id_canal


def _contexto_personal(
    conn: Connection, id_canal: int, usuario: Usuario, bloquear: bool
) -> tuple[dict[str, int | str], bool]:
    entidad = entidad_sesion()
    datos = _contexto(conn, id_canal, entidad)
    if bloquear:
        _bloquear_valores(conn, entidad, id_canal)
    return datos, bloquear or _puede_editar(usuario)


@router.get("", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def consultar(
    id_canal: Canal, usuario: Lector, conn: Db, response: Response
) -> list[CampoVista]:
    datos = _contexto(conn, id_canal, entidad_sesion())
    response.headers["Cache-Control"] = "no-store"
    return presentar_campos(
        cargar_campos(conn, datos, incluir_personales=False),
        frozenset(usuario.roles),
        _puede_editar(usuario),
    )


@router.put("", status_code=204, openapi_extra={"x-roles": ["ADMIN"]})
def guardar(
    id_canal: Canal, entrada: CamposEntrada, request: Request, usuario: Editor, conn: Db
) -> Response:
    entidad = entidad_sesion()
    with (
        auditar(
            "ACTUALIZAR",
            "Parametros.CampoValor",
            usuario,
            ip_cliente(request.scope),
            "Actualización de campos adicionales de un canal",
            id_registro=str(id_canal),
        ) as auditado,
        conn.begin(),
    ):
        datos = _contexto(conn, id_canal, entidad)
        _bloquear_valores(conn, entidad, id_canal)
        claves = guardar_valores(
            conn,
            datos,
            cargar_campos(conn, datos, incluir_personales=False),
            frozenset(usuario.roles),
            entrada.valores,
        )
        auditado.confirmar(conn, cambios={"ambito": "CANAL", "claves": claves})
    return Response(status_code=204)


router.include_router(
    rutas_personales(
        "",
        _id_recurso,
        _contexto_personal,
        _LECTOR,
        _EDITOR,
        lectura={"x-roles": list(ROLES_LECTURA)},
        escritura={"x-roles": ["ADMIN"]},
    )
)
