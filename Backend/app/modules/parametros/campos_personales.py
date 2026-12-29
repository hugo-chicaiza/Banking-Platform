"""Validación con MFA para un campo personal de un recurso ya autorizado."""

from typing import Annotated

from pydantic import ConfigDict, Field
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.security import mfa
from app.core.security.auth import Usuario
from app.modules.parametros.campos_valores import (
    CamposEntrada,
    Vinculo,
    cargar_campos,
    guardar_valores,
)

SIN_CACHE = {"Cache-Control": "no-store"}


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


def seleccionar(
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


def recurso(datos: dict[str, int | str], campo: Vinculo) -> str:
    ambito = str(datos["ambito"]).lower()
    return (
        f"entidad:{datos['entidad']}|{ambito}:{datos['recurso']}|campo:{campo.id_campo}"
    )


def guardar(
    conn: Connection,
    datos: dict[str, int | str],
    usuario: Usuario,
    entrada: CamposEntrada,
) -> list[str]:
    try:
        return guardar_valores(
            conn,
            datos,
            cargar_campos(conn, datos, solo_personales=True),
            frozenset(usuario.roles),
            entrada.valores,
        )
    except SQLAlchemyError:
        # El error del controlador podría mostrar los parámetros de escritura.
        raise problema(
            503,
            "CAMPOS_NO_DISPONIBLES",
            "No se pudieron guardar los campos personales.",
        ) from None


def verificar(
    conn: Connection,
    datos: dict[str, int | str],
    usuario: Usuario,
    accion: str,
    solicitud: RevelacionPersonal,
) -> Vinculo:
    campo = seleccionar(conn, datos, usuario, solicitud.clave, leer_valor=False)
    objetivo = recurso(datos, campo)
    if not mfa.verificar(
        usuario,
        accion,
        objetivo,
        solicitud.id_desafio,
        solicitud.comprobante,
        solicitud.codigo,
    ):
        raise problema(
            422, "MFA_INVALIDO", "El código no es válido o venció; pide uno nuevo."
        )
    campo = seleccionar(conn, datos, usuario, solicitud.clave, leer_valor=True)
    if recurso(datos, campo) != objetivo:
        raise problema(404, "CAMPO_NO_DISPONIBLE", "El campo no está disponible.")
    return campo
