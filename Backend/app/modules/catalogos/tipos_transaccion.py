"""Administración de los tipos de transacción propios de la cooperativa (PAR-I04, #872)."""

from collections import defaultdict
from typing import Annotated, Any, Literal, Self

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import (
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar
from app.modules.catalogos.propios import _validar_nombre
from app.modules.parametros.campos_adicionales import entidad_sesion
from app.modules.transacciones.tipos_propios import BASES, CANALES

router = APIRouter(prefix="/tipos-transaccion-propios")
ROLES_LECTURA = ("ADMIN", "ASESOR", "SUPERVISOR")
Lector = Annotated[Usuario, Depends(require_roles(*ROLES_LECTURA))]
Editor = Annotated[Usuario, Depends(require_roles("ADMIN"))]
Db = Annotated[Connection, Depends(cooperativa)]
TipoBase = Literal["Deposito", "Retiro"]
Id = Annotated[int, Field(gt=0, le=2_147_483_647, strict=True)]
PATRON_CODIGO = r"^[A-Za-z][A-Za-z0-9_]{2,29}$"
Codigo = Annotated[str, Path(pattern=PATRON_CODIGO)]
_TABLA = "Transacciones.TipoTransaccionEntidad"


class _Reglas(CamelModel):
    model_config = ConfigDict(extra="forbid")

    nombre: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ]
    id_canales: Annotated[
        list[Id],
        Field(min_length=1, max_length=20, description="Canales donde se puede usar."),
    ]
    id_sub_productos: Annotated[
        list[Id],
        Field(
            default_factory=list,
            max_length=200,
            description="Subproductos de cuenta que lo admiten; vacío: todos.",
        ),
    ]

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, nombre: str) -> str:
        return _validar_nombre(nombre, 80)

    @model_validator(mode="after")
    def _sin_repetidos(self) -> Self:
        for ids in (self.id_canales, self.id_sub_productos):
            if len(set(ids)) != len(ids):
                raise ValueError("Hay canales o subproductos repetidos.")
        return self


class NuevoTipoPropio(_Reglas):
    codigo: Annotated[str, Field(pattern=PATRON_CODIGO)]
    tipo_base: TipoBase = Field(
        description="De él hereda autorización, límites, asiento, comprobante y reverso."
    )


class EdicionTipoPropio(_Reglas):
    """El código y el tipo base no cambian: las transacciones hechas dependen de ellos."""

    activo: Annotated[bool, Field(strict=True)]
    version: Id


class TipoPropioConfigurado(CamelModel):
    codigo: str
    nombre: str
    tipo_base: TipoBase
    activo: bool
    version: int
    id_canales: list[int]
    id_sub_productos: list[int]


class CanalDisponible(CamelModel):
    id_canal: int
    codigo: str
    nombre: str
    tipos_base: list[TipoBase]


class TiposPropios(CamelModel):
    tipos: list[TipoPropioConfigurado]
    canales_disponibles: list[CanalDisponible] = Field(
        description="Canales que pueden ejecutar un tipo propio, con sus tipos base."
    )


_TIPOS = text("""
    SELECT Codigo, Nombre, CodigoTipoBase, Estado, Version
    FROM Transacciones.TipoTransaccionEntidad
    WHERE IdEntidad=:entidad ORDER BY Nombre, Codigo
""")
_TIPO = text("""
    SELECT Codigo, Nombre, CodigoTipoBase, Estado, Version
    FROM Transacciones.TipoTransaccionEntidad WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND Codigo=:codigo
""")
_CANALES_TIPO = text("""
    SELECT Codigo, IdCanal FROM Transacciones.TipoTransaccionEntidadCanal
    WHERE IdEntidad=:entidad AND (:codigo IS NULL OR Codigo=:codigo)
    ORDER BY Codigo, IdCanal
""")
_SUBPRODUCTOS_TIPO = text("""
    SELECT Codigo, IdSubProducto FROM Transacciones.TipoTransaccionEntidadSubProducto
    WHERE IdEntidad=:entidad AND (:codigo IS NULL OR Codigo=:codigo)
    ORDER BY Codigo, IdSubProducto
""")
_DISPONIBLES = text("""
    SELECT c.IdCanal, c.CodigoCanal, c.NombreCanal, x.CodigoTipo
    FROM Canal.Canal AS c
    JOIN Transacciones.TipoTransaccionCanal AS x ON x.IdCanal=c.IdCanal
    JOIN Transacciones.TipoTransaccion AS t ON t.CodigoTipo=x.CodigoTipo
    WHERE c.Estado='A' AND x.Permitido=1 AND t.Estado='A'
      AND c.CodigoCanal IN :canales AND x.CodigoTipo IN :bases
    ORDER BY c.NombreCanal, c.IdCanal, x.CodigoTipo
""").bindparams(
    bindparam("canales", expanding=True), bindparam("bases", expanding=True)
)
_CODIGO_OCUPADO = text("""
    SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo=:codigo
    UNION ALL
    SELECT 1 FROM Transacciones.TipoTransaccionEntidad WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND Codigo=:codigo
""")
_NOMBRE_OCUPADO = text("""
    SELECT 1 FROM Transacciones.TipoTransaccion WHERE Nombre=:nombre
    UNION ALL
    SELECT 1 FROM Transacciones.TipoTransaccionEntidad WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND Nombre=:nombre AND Codigo<>:codigo
""")
_SUBPRODUCTOS_VALIDOS = text("""
    SELECT s.IdSubProducto
    FROM ProductosFinancieros.SubProducto AS s
    JOIN ProductosFinancieros.Producto AS p
      ON p.IdEntidad=s.IdEntidad AND p.IdProducto=s.IdProducto
    WHERE s.IdEntidad=:entidad AND s.IdSubProducto IN :ids
      AND p.TipoProducto='Cuenta' AND s.Estado='A' AND p.Estado='A'
""").bindparams(bindparam("ids", expanding=True))
_INSERTAR = text("""
    INSERT Transacciones.TipoTransaccionEntidad (IdEntidad,Codigo,Nombre,CodigoTipoBase)
    VALUES (:entidad,:codigo,:nombre,:base)
""")
_ACTUALIZAR = text("""
    UPDATE Transacciones.TipoTransaccionEntidad
    SET Nombre=:nombre, Estado=:estado, Version=Version+1
    WHERE IdEntidad=:entidad AND Codigo=:codigo
""")
_BORRAR_CANALES = text("""
    DELETE Transacciones.TipoTransaccionEntidadCanal
    WHERE IdEntidad=:entidad AND Codigo=:codigo
""")
_BORRAR_SUBPRODUCTOS = text("""
    DELETE Transacciones.TipoTransaccionEntidadSubProducto
    WHERE IdEntidad=:entidad AND Codigo=:codigo
""")
_INSERTAR_CANAL = text("""
    INSERT Transacciones.TipoTransaccionEntidadCanal (IdEntidad,Codigo,IdCanal)
    VALUES (:entidad,:codigo,:id)
""")
_INSERTAR_SUBPRODUCTO = text("""
    INSERT Transacciones.TipoTransaccionEntidadSubProducto (IdEntidad,Codigo,IdSubProducto)
    VALUES (:entidad,:codigo,:id)
""")


def _agrupar(
    conn: Connection, sentencia: Any, columna: str, entidad: int, codigo: str | None
) -> dict[str, list[int]]:
    ids: dict[str, list[int]] = defaultdict(list)
    filas = conn.execute(sentencia, {"entidad": entidad, "codigo": codigo}).mappings()
    for fila in filas:
        ids[fila["Codigo"]].append(fila[columna])
    return ids


def _configurado(
    fila: Any, canales: list[int], subproductos: list[int]
) -> TipoPropioConfigurado:
    return TipoPropioConfigurado(
        codigo=fila["Codigo"],
        nombre=fila["Nombre"],
        tipo_base=fila["CodigoTipoBase"],
        activo=fila["Estado"] == "A",
        version=fila["Version"],
        id_canales=canales,
        id_sub_productos=subproductos,
    )


def _canales_disponibles(conn: Connection) -> list[CanalDisponible]:
    canales: dict[int, CanalDisponible] = {}
    filas = conn.execute(
        _DISPONIBLES, {"canales": list(CANALES), "bases": list(BASES)}
    ).mappings()
    for fila in filas:
        canales.setdefault(
            fila["IdCanal"],
            CanalDisponible(
                id_canal=fila["IdCanal"],
                codigo=fila["CodigoCanal"],
                nombre=fila["NombreCanal"],
                tipos_base=[],
            ),
        ).tipos_base.append(fila["CodigoTipo"])
    return list(canales.values())


def _validar(
    conn: Connection,
    entidad: int,
    codigo: str,
    base: str,
    reglas: _Reglas,
    previos: frozenset[int] = frozenset(),
) -> None:
    """`previos`: subproductos que el tipo ya tenía; uno dado de baja no impide editarlo."""
    if (
        conn.execute(
            _NOMBRE_OCUPADO,
            {"entidad": entidad, "codigo": codigo, "nombre": reglas.nombre},
        ).first()
        is not None
    ):
        raise problema(
            409,
            "TIPO_PROPIO_DUPLICADO",
            "Ya existe un tipo de transacción con ese nombre.",
        )
    admitidos = {c.id_canal for c in _canales_disponibles(conn) if base in c.tipos_base}
    if not set(reglas.id_canales) <= admitidos:
        raise problema(
            422,
            "CANAL_NO_ADMITE_TIPO_PROPIO",
            "Un canal elegido no puede usar este tipo de transacción.",
        )
    nuevos = set(reglas.id_sub_productos) - previos
    if nuevos:
        validos = set(
            conn.execute(
                _SUBPRODUCTOS_VALIDOS, {"entidad": entidad, "ids": sorted(nuevos)}
            ).scalars()
        )
        if validos != nuevos:
            raise problema(
                422,
                "SUBPRODUCTO_NO_DISPONIBLE",
                "Un subproducto elegido no existe o no es una cuenta activa.",
            )


def _guardar_reglas(
    conn: Connection, entidad: int, codigo: str, reglas: _Reglas
) -> None:
    for sentencia, ids in (
        (_INSERTAR_CANAL, reglas.id_canales),
        (_INSERTAR_SUBPRODUCTO, reglas.id_sub_productos),
    ):
        if ids:
            conn.execute(
                sentencia,
                [{"entidad": entidad, "codigo": codigo, "id": i} for i in sorted(ids)],
            )


@router.get(
    "",
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": list(ROLES_LECTURA)},
)
def listar(_: Lector, conn: Db, response: Response) -> TiposPropios:
    entidad = entidad_sesion()
    filas = conn.execute(_TIPOS, {"entidad": entidad}).mappings().all()
    canales = _agrupar(conn, _CANALES_TIPO, "IdCanal", entidad, None)
    subproductos = _agrupar(conn, _SUBPRODUCTOS_TIPO, "IdSubProducto", entidad, None)
    response.headers["Cache-Control"] = "no-store"
    return TiposPropios(
        tipos=[
            _configurado(
                f, canales.get(f["Codigo"], []), subproductos.get(f["Codigo"], [])
            )
            for f in filas
        ],
        canales_disponibles=_canales_disponibles(conn),
    )


@router.post("", status_code=201, openapi_extra={"x-roles": ["ADMIN"]})
def crear(
    datos: NuevoTipoPropio, usuario: Editor, conn: Db, request: Request
) -> TipoPropioConfigurado:
    entidad = entidad_sesion()
    nuevo = TipoPropioConfigurado(
        codigo=datos.codigo,
        nombre=datos.nombre,
        tipo_base=datos.tipo_base,
        activo=True,
        version=1,
        id_canales=sorted(datos.id_canales),
        id_sub_productos=sorted(datos.id_sub_productos),
    )
    with (
        auditar(
            "CREAR",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "Alta de tipo de transacción propio",
            datos.codigo,
            solo_fallos=True,
        ) as evento,
        conn.begin(),
    ):
        if (
            conn.execute(
                _CODIGO_OCUPADO, {"entidad": entidad, "codigo": datos.codigo}
            ).first()
            is not None
        ):
            raise problema(
                409,
                "TIPO_PROPIO_DUPLICADO",
                "Ya existe un tipo de transacción con ese código.",
            )
        _validar(conn, entidad, datos.codigo, datos.tipo_base, datos)
        conn.execute(
            _INSERTAR,
            {
                "entidad": entidad,
                "codigo": datos.codigo,
                "nombre": datos.nombre,
                "base": datos.tipo_base,
            },
        )
        _guardar_reglas(conn, entidad, datos.codigo, datos)
        evento.confirmar(
            conn,
            cambios={
                "antes": None,
                "despues": nuevo.model_dump(mode="json", by_alias=True),
            },
        )
    return nuevo


@router.put("/{codigo}", openapi_extra={"x-roles": ["ADMIN"]})
def editar(
    codigo: Codigo,
    datos: EdicionTipoPropio,
    usuario: Editor,
    conn: Db,
    request: Request,
) -> TipoPropioConfigurado:
    entidad = entidad_sesion()
    with (
        auditar(
            "ACTUALIZAR",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "Edición de tipo de transacción propio",
            codigo,
            solo_fallos=True,
        ) as evento,
        conn.begin(),
    ):
        fila = (
            conn.execute(_TIPO, {"entidad": entidad, "codigo": codigo})
            .mappings()
            .one_or_none()
        )
        if fila is None:
            raise problema(
                404, "TIPO_PROPIO_NO_ENCONTRADO", "El tipo de transacción no existe."
            )
        # El código guardado manda: la base no distingue mayúsculas.
        codigo = str(fila["Codigo"])
        anterior = _configurado(
            fila,
            _agrupar(conn, _CANALES_TIPO, "IdCanal", entidad, codigo)[codigo],
            _agrupar(conn, _SUBPRODUCTOS_TIPO, "IdSubProducto", entidad, codigo)[
                codigo
            ],
        )
        if anterior.version != datos.version:
            raise problema(
                409,
                "VERSION_DESACTUALIZADA",
                "Otra persona cambió este tipo. Vuelve a abrirlo antes de guardar.",
            )
        nuevo = anterior.model_copy(
            update={
                "nombre": datos.nombre,
                "activo": datos.activo,
                "id_canales": sorted(datos.id_canales),
                "id_sub_productos": sorted(datos.id_sub_productos),
            }
        )
        if nuevo == anterior:
            return anterior
        _validar(
            conn,
            entidad,
            codigo,
            anterior.tipo_base,
            datos,
            frozenset(anterior.id_sub_productos),
        )
        clave = {"entidad": entidad, "codigo": codigo}
        conn.execute(
            _ACTUALIZAR,
            {**clave, "nombre": datos.nombre, "estado": "A" if datos.activo else "I"},
        )
        conn.execute(_BORRAR_CANALES, clave)
        conn.execute(_BORRAR_SUBPRODUCTOS, clave)
        _guardar_reglas(conn, entidad, codigo, datos)
        nuevo = nuevo.model_copy(update={"version": anterior.version + 1})
        evento.confirmar(
            conn,
            cambios={
                "antes": anterior.model_dump(mode="json", by_alias=True),
                "despues": nuevo.model_dump(mode="json", by_alias=True),
            },
        )
    return nuevo
