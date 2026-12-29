"""Campos adicionales de la ficha del cliente y revelación con MFA."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import ConfigDict, Field
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security import mfa
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar, exigir_id_interno
from app.modules.clientes.revelacion import EVENTO as EVENTO_REVELACION
from app.modules.clientes.schemas import DesafioRevelacion
from app.modules.clientes.service import validar_estado_editable
from app.modules.parametros.campos_adicionales import entidad_sesion
from app.modules.parametros.campos_valores import (
    CamposEntrada,
    CampoVista,
    Vinculo,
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
_SIN_CACHE = {"Cache-Control": "no-store"}
_ACCION_PERSONAL = "clientes.campos_personales.revelar"


class CampoPersonal(CamelModel):
    model_config = ConfigDict(extra="forbid")

    clave: Annotated[str, Field(pattern=r"^[a-z0-9_]{1,48}$")]


class RevelacionPersonal(CampoPersonal):
    id_desafio: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_]+$")
    codigo: str = Field(pattern=r"^[0-9]{6}$", repr=False)
    comprobante: str = Field(
        max_length=200, pattern=r"^[0-9]{1,12}\.[A-Za-z0-9_-]{20,100}$", repr=False
    )


class ValorPersonal(CamelModel):
    valor: str | None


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


def _campo_personal(
    conn: Connection,
    datos: dict[str, int | str],
    usuario: Usuario,
    clave: str,
    *,
    leer_valor: bool,
) -> Vinculo:
    campos = cargar_campos(
        conn, datos, solo_personales=True, leer_valores=leer_valor, clave=clave
    )
    roles = frozenset(usuario.roles)
    campo = next((c for c in campos if c.regla.visible(roles)), None)
    if campo is None:
        raise problema(404, "CAMPO_NO_DISPONIBLE", "El campo no está disponible.")
    return campo


def _recurso_personal(datos: dict[str, int | str], campo: Vinculo) -> str:
    return (
        f"entidad:{datos['entidad']}|cliente:{datos['recurso']}|campo:{campo.id_campo}"
    )


@router.get("", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def consultar(
    idCliente: ClienteId, usuario: Lector, conn: Db, response: Response
) -> list[CampoVista]:
    datos, estado = _contexto(conn, idCliente, usuario, bloquear=False)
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
    return Response(status_code=204, headers=_SIN_CACHE)


@router.get("/personales", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def consultar_personales(
    idCliente: ClienteId, usuario: Lector, conn: Db, response: Response
) -> list[CampoVista]:
    _exigir_funcion_personal(usuario)
    datos, estado = _contexto(conn, idCliente, usuario, bloquear=False)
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
        datos, estado = _contexto(conn, idCliente, usuario, bloquear=True)
        validar_estado_editable(estado)
        try:
            claves = guardar_valores(
                conn,
                datos,
                cargar_campos(conn, datos, solo_personales=True),
                frozenset(usuario.roles),
                entrada.valores,
            )
        except SQLAlchemyError:
            # La excepción del controlador puede incluir los parámetros de la escritura.
            raise problema(
                503,
                "CAMPOS_NO_DISPONIBLES",
                "No se pudieron guardar los campos personales.",
            ) from None
        auditado.confirmar(conn, cambios={"ambito": "CLIENTE", "claves": claves})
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
) -> DesafioRevelacion:
    _exigir_funcion_personal(usuario)
    exigir_id_interno(usuario.interno())
    datos, _ = _contexto(conn, idCliente, usuario, bloquear=False)
    campo = _campo_personal(conn, datos, usuario, solicitud.clave, leer_valor=False)
    desafio = mfa.pedir_desafio(
        usuario, _ACCION_PERSONAL, _recurso_personal(datos, campo)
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
        datos, _ = _contexto(conn, idCliente, usuario, bloquear=False)
        campo = _campo_personal(conn, datos, usuario, solicitud.clave, leer_valor=False)
        recurso = _recurso_personal(datos, campo)
        if not mfa.verificar(
            usuario,
            _ACCION_PERSONAL,
            recurso,
            solicitud.id_desafio,
            solicitud.comprobante,
            solicitud.codigo,
        ):
            raise problema(
                422, "MFA_INVALIDO", "El código no es válido o venció; pide uno nuevo."
            )
        campo = _campo_personal(conn, datos, usuario, solicitud.clave, leer_valor=True)
        if _recurso_personal(datos, campo) != recurso:
            raise problema(404, "CAMPO_NO_DISPONIBLE", "El campo no está disponible.")
        auditado.confirmar(conn, cambios={"idCampo": campo.id_campo})
    response.headers.update(_SIN_CACHE)
    return ValorPersonal(valor=campo.valor)
