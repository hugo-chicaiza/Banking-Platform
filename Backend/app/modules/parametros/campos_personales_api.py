"""Endpoints de campos personales sujetos a la autorización del recurso."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import ProblemDetailsRoute
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security import mfa
from app.core.security.auth import Usuario
from app.core.security.operador import auditar, exigir_id_interno
from app.modules.clientes.schemas import DesafioRevelacion
from app.modules.parametros import campos_personales
from app.modules.parametros.campos_personales import (
    SIN_CACHE,
    CampoPersonal,
    RevelacionPersonal,
    ValorPersonal,
)
from app.modules.parametros.campos_valores import (
    CamposEntrada,
    CampoVista,
    cargar_campos,
    presentar_campos,
)

_ACCION = "parametros.campos_personales.revelar"
_EVENTO = "PAR_CAMPO_PERSONAL_REVELADO"
_TABLA = "Parametros.CampoValor"
Db = Annotated[Connection, Depends(cooperativa)]


def rutas_personales[T](
    prefijo: str,
    identificar: Callable[..., T],
    contexto: Callable[
        [Connection, T, Usuario, bool], tuple[dict[str, int | str], bool]
    ],
    lector: Callable[..., Usuario],
    editor: Callable[..., Usuario],
    lectura: dict[str, list[str]],
    escritura: dict[str, list[str]],
) -> APIRouter:
    router = APIRouter(prefix=f"{prefijo}/personales", route_class=ProblemDetailsRoute)

    @router.get("", openapi_extra=lectura)
    def consultar_personales(
        recurso: Annotated[T, Depends(identificar)],
        usuario: Annotated[Usuario, Depends(lector)],
        conn: Db,
        response: Response,
    ) -> list[CampoVista]:
        datos, editable = contexto(conn, recurso, usuario, False)
        response.headers.update(SIN_CACHE)
        campos = cargar_campos(conn, datos, solo_personales=True, leer_valores=False)
        return presentar_campos(campos, frozenset(usuario.roles), editable)

    @router.put("", status_code=204, openapi_extra=escritura)
    def guardar_personales(
        recurso: Annotated[T, Depends(identificar)],
        entrada: CamposEntrada,
        request: Request,
        usuario: Annotated[Usuario, Depends(editor)],
        conn: Db,
    ) -> Response:
        with (
            auditar(
                "ACTUALIZAR",
                _TABLA,
                usuario,
                ip_cliente(request.scope),
                "Actualización de campos personales adicionales",
                id_registro=str(recurso),
                codigo_generico=True,
            ) as evento,
            conn.begin(),
        ):
            datos, _ = contexto(conn, recurso, usuario, True)
            claves = campos_personales.guardar(conn, datos, usuario, entrada)
            evento.confirmar(
                conn, cambios={"ambito": datos["ambito"], "claves": claves}
            )
        return Response(status_code=204, headers=SIN_CACHE)

    @router.post("/revelacion/desafio", openapi_extra=lectura)
    def desafiar_personal(
        recurso: Annotated[T, Depends(identificar)],
        solicitud: CampoPersonal,
        usuario: Annotated[Usuario, Depends(lector)],
        conn: Db,
        response: Response,
    ) -> DesafioRevelacion:
        exigir_id_interno(usuario.interno())
        datos, _ = contexto(conn, recurso, usuario, False)
        campo = campos_personales.seleccionar(
            conn, datos, usuario, solicitud.clave, leer_valor=False
        )
        reto = mfa.pedir_desafio(
            usuario, _ACCION, campos_personales.recurso(datos, campo)
        )
        response.headers.update(SIN_CACHE)
        return DesafioRevelacion(
            id_desafio=reto.id_desafio,
            comprobante=reto.comprobante,
            expira_en=reto.expira_en,
        )

    @router.post("/revelacion", openapi_extra=lectura)
    def revelar_personal(
        recurso: Annotated[T, Depends(identificar)],
        solicitud: RevelacionPersonal,
        request: Request,
        usuario: Annotated[Usuario, Depends(lector)],
        conn: Db,
        response: Response,
    ) -> ValorPersonal:
        exigir_id_interno(usuario.interno())
        with (
            auditar(
                _EVENTO,
                _TABLA,
                usuario,
                ip_cliente(request.scope),
                "Revelación de un campo personal adicional",
                id_registro=str(recurso),
                codigo_generico=True,
            ) as evento,
            conn.begin(),
        ):
            datos, _ = contexto(conn, recurso, usuario, False)
            campo = campos_personales.verificar(
                conn, datos, usuario, _ACCION, solicitud
            )
            evento.confirmar(
                conn, cambios={"ambito": datos["ambito"], "idCampo": campo.id_campo}
            )
        response.headers.update(SIN_CACHE)
        return ValorPersonal(valor=campo.valor)

    return router
