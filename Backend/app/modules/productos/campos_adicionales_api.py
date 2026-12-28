"""Lectura y guardado de campos adicionales de un producto de la entidad."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import ConfigDict, Field
from sqlalchemy import Connection, RowMapping, text

from app.core.api.errors import problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.database.entidad import actual
from app.core.security.auth import Usuario, require_permiso
from app.core.security.operador import auditar
from app.modules.parametros.campos_adicionales import (
    Campo,
    Entrada,
    Tipo,
    validar_guardado,
    valores_visibles,
)
from app.modules.seguridad import funciones

router = APIRouter()
Db = Annotated[Connection, Depends(cooperativa)]
IdProducto = Annotated[int, Path(ge=1, le=2_147_483_647)]
Lector = Annotated[Usuario, Depends(require_permiso("prd-consultar"))]
Editor = Annotated[Usuario, Depends(require_permiso("prd-editar"))]


class CamposProductoEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")
    valores: dict[str, Entrada] = Field(max_length=100)


class CampoProductoVista(CamelModel):
    clave: str
    etiqueta: str
    tipo: Tipo
    editable: bool
    obligatorio: bool
    valor: str | None


_DISPONIBLE = text("SELECT OBJECT_ID(N'Parametros.CampoAdicional',N'U')")
_EXISTE = text("""
    SELECT EstadoProducto FROM ProductosFinancieros.Producto
    WHERE IdEntidad=:entidad AND IdProducto=:producto
""")
_BLOQUEAR = text("""
    SELECT EstadoProducto FROM ProductosFinancieros.Producto WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdProducto=:producto
""")
_CAMPOS = text("""
    SELECT c.IdCampo, c.Clave, c.Etiqueta, c.Tipo, c.Obligatorio,
           c.LongitudMaxima, c.Minimo, c.Maximo, r.Rol, r.PuedeEditar, v.Valor
    FROM Parametros.CampoAdicional c
    JOIN Parametros.CampoRol r ON r.IdEntidad=c.IdEntidad AND r.IdCampo=c.IdCampo
    LEFT JOIN Parametros.CampoValor v ON v.IdEntidad=c.IdEntidad AND v.IdCampo=c.IdCampo
        AND v.ClaveRecurso=:recurso
    WHERE c.IdEntidad=:entidad AND c.Ambito='PRODUCTO' AND c.Activo=1
    ORDER BY c.Clave,r.Rol
""")
_GUARDAR = text("""
    UPDATE Parametros.CampoValor SET Valor=:valor
    WHERE IdEntidad=:entidad AND IdCampo=:campo AND ClaveRecurso=:recurso;
    IF @@ROWCOUNT=0
        INSERT Parametros.CampoValor (IdEntidad,IdCampo,ClaveRecurso,Valor)
        VALUES (:entidad,:campo,:recurso,:valor);
""")
_BORRAR = text("""
    DELETE Parametros.CampoValor
    WHERE IdEntidad=:entidad AND IdCampo=:campo AND ClaveRecurso=:recurso
""")


@dataclass(frozen=True, slots=True)
class Vinculo:
    id_campo: int
    etiqueta: str
    regla: Campo
    valor: str | None


def _contexto(id_producto: int) -> dict[str, Any]:
    entidad = actual()
    if entidad is None:
        raise problema(
            403, "ENTIDAD_NO_RESUELTA", "La sesión no tiene una entidad válida."
        )
    return {
        "entidad": entidad.id,
        "producto": id_producto,
        "recurso": str(id_producto),
    }


def _cargar(
    conn: Connection, datos: dict[str, Any], *, bloquear: bool
) -> tuple[bool, list[Vinculo]]:
    if conn.execute(_DISPONIBLE).scalar() is None:
        raise problema(
            503, "CAMPOS_NO_DISPONIBLES", "Los campos adicionales no están instalados."
        )
    producto = conn.execute(_BLOQUEAR if bloquear else _EXISTE, datos).first()
    if producto is None:
        raise problema(404, "PRODUCTO_NO_ENCONTRADO", "El producto no existe.")
    editable = producto[0] == "Borrador"
    if bloquear and not editable:
        raise problema(
            409, "PRODUCTO_NO_EDITABLE", "Solo se editan los campos de un borrador."
        )
    grupos: dict[int, list[RowMapping]] = {}
    for fila in conn.execute(_CAMPOS, datos).mappings():
        grupos.setdefault(fila["IdCampo"], []).append(fila)
    return editable, [_vinculo(id_, filas) for id_, filas in grupos.items()]


def _vinculo(id_campo: int, filas: Sequence[RowMapping]) -> Vinculo:
    fila = filas[0]
    regla = Campo(
        fila["Clave"],
        cast(Tipo, fila["Tipo"]),
        fila["Obligatorio"],
        frozenset(r["Rol"] for r in filas),
        frozenset(r["Rol"] for r in filas if r["PuedeEditar"]),
        fila["LongitudMaxima"],
        fila["Minimo"],
        fila["Maximo"],
    )
    return Vinculo(id_campo, fila["Etiqueta"], regla, fila["Valor"])


def _vista(
    campos: list[Vinculo], usuario: Usuario, producto_editable: bool
) -> list[CampoProductoVista]:
    roles = frozenset(usuario.roles)
    puede_editar = producto_editable and (
        "productos.editar" in funciones.efectivos(usuario).funciones
        if funciones.activa()
        else "prd-editar" in usuario.permisos
    )
    valores = valores_visibles(
        (c.regla for c in campos),
        roles,
        {c.regla.clave: c.valor for c in campos if c.valor is not None},
    )
    return [
        CampoProductoVista(
            clave=c.regla.clave,
            etiqueta=c.etiqueta,
            tipo=c.regla.tipo,
            editable=puede_editar and c.regla.editable(roles),
            obligatorio=c.regla.obligatorio,
            valor=valores.get(c.regla.clave),
        )
        for c in campos
        if c.regla.visible(roles)
    ]


@router.get(
    "/{id_producto}/campos-adicionales",
    openapi_extra={"x-permissions": ["prd-consultar"]},
)
def consultar(
    id_producto: IdProducto, usuario: Lector, conn: Db, response: Response
) -> list[CampoProductoVista]:
    response.headers["Cache-Control"] = "no-store"
    editable, campos = _cargar(conn, _contexto(id_producto), bloquear=False)
    return _vista(campos, usuario, editable)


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
        _, campos = _cargar(conn, datos, bloquear=True)
        actuales = {c.regla.clave: c.valor for c in campos if c.valor is not None}
        delta = validar_guardado(
            (c.regla for c in campos),
            frozenset(usuario.roles),
            entrada.valores,
            actuales,
        )
        for campo in campos:
            clave = campo.regla.clave
            if clave not in delta or delta[clave] == campo.valor:
                continue
            valor = delta[clave]
            conn.execute(
                _BORRAR if valor is None else _GUARDAR,
                {**datos, "campo": campo.id_campo, "valor": valor},
            )
        auditado.confirmar(conn, cambios={"claves": sorted(delta)})
    return Response(status_code=204)
