"""CLI-I05 (#947): configuración de lo que exige cada subproducto antes de darlo."""

import hashlib
import json
from typing import Annotated, Any, Literal, Self

from fastapi import APIRouter, Depends, Path, Request
from pydantic import ConfigDict, Field, model_validator
from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_permiso
from app.core.security.operador import auditar
from app.modules.clientes.requisitos_producto import DOCUMENTO, FIJOS, admite_excepcion

router = APIRouter(route_class=ProblemDetailsRoute)
_TABLA = "ProductosFinancieros.SubProductoRequisito"
Db = Annotated[Connection, Depends(cooperativa)]
Id = Annotated[int, Path(gt=0, le=2_147_483_647)]
TipoCliente = Literal["Ambos", "Natural", "Juridico"]


class RequisitoConfigurado(CamelModel):
    model_config = ConfigDict(extra="forbid")

    codigo: Annotated[str, Field(pattern=r"^[A-Z_]{1,30}(:[A-Z0-9_]{1,30})?$")]
    tipo_cliente: TipoCliente = "Ambos"
    antiguedad_maxima_dias: Annotated[
        int | None,
        Field(
            strict=True,
            ge=1,
            le=3650,
            description="Solo documentos: días desde que se subió.",
        ),
    ] = None

    @model_validator(mode="after")
    def _solo_documentos(self) -> Self:
        if self.antiguedad_maxima_dias is not None and not self.codigo.startswith(
            DOCUMENTO
        ):
            raise ValueError("La antigüedad solo aplica a documentos.")
        return self


class RequisitosNuevos(CamelModel):
    """Reemplaza el conjunto completo; vacío: el subproducto no exige nada propio."""

    model_config = ConfigDict(extra="forbid")

    requisitos: Annotated[list[RequisitoConfigurado], Field(max_length=40)]
    huella: Annotated[
        str,
        Field(
            pattern=r"^[0-9a-f]{64}$",
            description="La que devolvió la consulta: detecta cambios de otra persona.",
        ),
    ]

    @model_validator(mode="after")
    def _sin_repetidos(self) -> Self:
        if len({r.codigo for r in self.requisitos}) != len(self.requisitos):
            raise ValueError("Hay requisitos repetidos.")
        return self


class RequisitoDisponible(CamelModel):
    codigo: str
    nombre: str
    es_documento: bool
    admite_excepcion: bool


class RequisitosSubProducto(CamelModel):
    id_sub_producto: int
    requisitos: list[RequisitoConfigurado]
    disponibles: list[RequisitoDisponible]
    huella: str


_SUBPRODUCTO = text("""
    SELECT EstadoSubProducto FROM ProductosFinancieros.SubProducto WHERE IdSubProducto=:id
""")
_SUBPRODUCTO_BLOQUEADO = text("""
    SELECT EstadoSubProducto FROM ProductosFinancieros.SubProducto WITH (UPDLOCK,HOLDLOCK)
    WHERE IdSubProducto=:id
""")
_CONFIGURADOS = text("""
    SELECT Codigo AS codigo, TipoCliente AS tipo_cliente,
           AntiguedadMaximaDias AS antiguedad_maxima_dias
    FROM ProductosFinancieros.SubProductoRequisito
    WHERE IdSubProducto=:id ORDER BY Codigo
""")
_CLASES = text("""
    SELECT Codigo AS codigo, Nombre AS nombre FROM Catalogo.ClaseDocumentoCliente
    WHERE Estado='A' ORDER BY Nombre, Codigo
""")
_BORRAR = text("""
    DELETE ProductosFinancieros.SubProductoRequisito
    WHERE IdSubProducto=:id AND Codigo IN :codigos
""").bindparams(bindparam("codigos", expanding=True))
_INSERTAR = text("""
    INSERT ProductosFinancieros.SubProductoRequisito
        (IdSubProducto,Codigo,ClaseDocumento,AntiguedadMaximaDias,TipoCliente)
    VALUES (:id,:codigo,:clase,:antiguedad,:tipo)
""")


def _configurados(conn: Connection, id_sub: int) -> list[RequisitoConfigurado]:
    return [
        RequisitoConfigurado.model_validate(dict(f))
        for f in conn.execute(_CONFIGURADOS, {"id": id_sub}).mappings()
    ]


def _json(requisitos: list[RequisitoConfigurado]) -> list[dict[str, Any]]:
    return [r.model_dump(mode="json", by_alias=True) for r in requisitos]


def _huella(requisitos: list[RequisitoConfigurado]) -> str:
    return hashlib.sha256(
        json.dumps(_json(requisitos), sort_keys=True).encode()
    ).hexdigest()


def _disponibles(conn: Connection) -> list[RequisitoDisponible]:
    nombres = [(c, n, False) for c, (n, _) in FIJOS.items()] + [
        (f"{DOCUMENTO}{f['codigo']}", f["nombre"], True)
        for f in conn.execute(_CLASES).mappings()
    ]
    return [
        RequisitoDisponible(
            codigo=codigo,
            nombre=nombre,
            es_documento=es_documento,
            admite_excepcion=admite_excepcion(codigo),
        )
        for codigo, nombre, es_documento in nombres
    ]


def _vista(
    conn: Connection, id_sub: int, requisitos: list[RequisitoConfigurado]
) -> RequisitosSubProducto:
    return RequisitosSubProducto(
        id_sub_producto=id_sub,
        requisitos=requisitos,
        disponibles=_disponibles(conn),
        huella=_huella(requisitos),
    )


def _estado(conn: Connection, sentencia: Any, id_sub: int) -> str:
    estado = conn.execute(sentencia, {"id": id_sub}).scalar()
    if estado is None:
        raise problema(404, "SUBPRODUCTO_NO_ENCONTRADO", "El subproducto no existe.")
    return str(estado)


@router.get(
    "/subproductos/{id_sub}/requisitos",
    operation_id="PRDSubRequisitos",
    openapi_extra={"x-permissions": ["prd-consultar"]},
)
def consultar(
    id_sub: Id,
    _: Annotated[Usuario, Depends(require_permiso("prd-consultar"))],
    conn: Db,
) -> RequisitosSubProducto:
    _estado(conn, _SUBPRODUCTO, id_sub)
    return _vista(conn, id_sub, _configurados(conn, id_sub))


@router.put(
    "/subproductos/{id_sub}/requisitos",
    operation_id="PRDSubRequisitosGuardar",
    openapi_extra={"x-roles": ["ADMIN"]},
)
def guardar(
    id_sub: Id,
    datos: RequisitosNuevos,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("prd-editar"))],
    conn: Db,
) -> RequisitosSubProducto:
    nuevos = sorted(datos.requisitos, key=lambda r: r.codigo)
    with (
        auditar(
            "ACTUALIZAR",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "Requisitos del subproducto",
            str(id_sub),
            solo_fallos=True,
        ) as evento,
        conn.begin(),
    ):
        if _estado(conn, _SUBPRODUCTO_BLOQUEADO, id_sub) == "Retirado":
            raise problema(
                409, "PRODUCTO_RETIRADO", "Un subproducto retirado no se configura."
            )
        anteriores = _configurados(conn, id_sub)
        if _huella(anteriores) != datos.huella:
            raise problema(
                409,
                "REQUISITOS_CAMBIARON",
                "Otra persona cambió los requisitos. Vuelva a consultarlos.",
            )
        # Una clase retirada del catálogo puede quedarse, pero no agregarse.
        admitidos = {d.codigo for d in _disponibles(conn)} | {
            r.codigo for r in anteriores
        }
        if not {r.codigo for r in nuevos} <= admitidos:
            raise problema(
                422, "REQUISITO_NO_DISPONIBLE", "Un requisito elegido no existe."
            )
        if anteriores:
            conn.execute(
                _BORRAR, {"id": id_sub, "codigos": [r.codigo for r in anteriores]}
            )
        if nuevos:
            conn.execute(
                _INSERTAR,
                [
                    {
                        "id": id_sub,
                        "codigo": r.codigo,
                        "clase": r.codigo.removeprefix(DOCUMENTO)
                        if r.codigo.startswith(DOCUMENTO)
                        else None,
                        "antiguedad": r.antiguedad_maxima_dias,
                        "tipo": r.tipo_cliente,
                    }
                    for r in nuevos
                ],
            )
        evento.confirmar(
            conn, cambios={"antes": _json(anteriores), "despues": _json(nuevos)}
        )
        return _vista(conn, id_sub, nuevos)
