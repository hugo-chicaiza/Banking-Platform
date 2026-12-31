"""Catálogos propios y versiones de sus valores."""

from datetime import date
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import (
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.database.entidad import actual
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar
from app.modules.catalogos.service import hoy

router = APIRouter(prefix="/propios")
_ROLES_LECTURA = ("ADMIN", "SUPERVISOR", "ASESOR")
Lector = Annotated[Usuario, Depends(require_roles(*_ROLES_LECTURA))]
Editor = Annotated[Usuario, Depends(require_roles("ADMIN"))]
Db = Annotated[Connection, Depends(cooperativa)]
IdCatalogo = Annotated[int, Path(ge=1, le=2147483647)]


def _validar_nombre(nombre: str, limite: int) -> str:
    if (
        len(nombre.encode("utf-16-le")) // 2 > limite
        or nombre.startswith(("=", "+", "-", "@"))
        or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in nombre)
    ):
        raise ValueError(
            "El nombre contiene caracteres no admitidos o excede la longitud."
        )
    return nombre


class NuevoCatalogoPropio(CamelModel):
    model_config = ConfigDict(extra="forbid")
    codigo: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")]
    nombre: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, nombre: str) -> str:
        return _validar_nombre(nombre, 120)


class CatalogoPropio(NuevoCatalogoPropio):
    id_catalogo: int


class OpcionPropia(CamelModel):
    codigo: str
    nombre: str


class NuevoValorPropio(CamelModel):
    model_config = ConfigDict(extra="forbid")
    codigo: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")]
    nombre: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
    ]
    vigencia_desde: date
    vigencia_hasta: date | None = None

    @field_validator("vigencia_desde", "vigencia_hasta", mode="before")
    @classmethod
    def validar_fecha(cls, valor: object) -> date | None:
        if valor is None or type(valor) is date:
            return valor
        if isinstance(valor, str):
            convertida = date.fromisoformat(valor)
            if convertida.isoformat() == valor:
                return convertida
        raise ValueError("Usa una fecha en formato AAAA-MM-DD.")

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, nombre: str) -> str:
        return _validar_nombre(nombre, 160)

    @model_validator(mode="after")
    def validar_periodo(self) -> Self:
        if (
            self.vigencia_hasta is not None
            and self.vigencia_hasta < self.vigencia_desde
        ):
            raise ValueError("La fecha final debe ser igual o posterior a la inicial.")
        return self


_CATALOGOS = text("""
    SELECT IdCatalogo AS id_catalogo,Codigo AS codigo,Nombre AS nombre
    FROM Catalogo.DefinicionEntidad WHERE IdEntidad=:entidad ORDER BY Codigo
""")
_CODIGO = text("""
    SELECT 1 FROM Catalogo.DefinicionEntidad WITH(UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND Codigo=:codigo
""")
_ALTA = text("""
    INSERT Catalogo.DefinicionEntidad(IdEntidad,Codigo,Nombre)
    OUTPUT inserted.IdCatalogo VALUES(:entidad,:codigo,:nombre)
""")
_CATALOGO_EXISTE = text("""
    SELECT 1 FROM Catalogo.DefinicionEntidad
    WHERE IdEntidad=:entidad AND IdCatalogo=:id_catalogo
""")
_OPCIONES = text("""
    SELECT v.Codigo AS codigo, v.Nombre AS nombre
    FROM Catalogo.DefinicionEntidad c
    JOIN Catalogo.ValorEntidad v ON v.IdEntidad=c.IdEntidad AND v.IdCatalogo=c.IdCatalogo
    WHERE c.IdEntidad=:entidad AND c.Codigo=:catalogo
      AND v.VigenciaDesde<=:fecha AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta>=:fecha)
      AND (:codigo IS NULL OR v.Codigo=:codigo)
    ORDER BY v.Nombre, v.Codigo
""")
_VALORES = text("""
    SELECT Codigo AS codigo,Nombre AS nombre,
           VigenciaDesde AS vigencia_desde,VigenciaHasta AS vigencia_hasta
    FROM Catalogo.ValorEntidad WHERE IdEntidad=:entidad AND IdCatalogo=:id_catalogo
      AND (:incluir_programados=1 OR
        (VigenciaDesde<=:fecha AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)))
    ORDER BY Codigo,VigenciaDesde DESC
""")
_ULTIMA_VERSION = text("""
    SELECT TOP (1) VigenciaDesde FROM Catalogo.ValorEntidad WITH(UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdCatalogo=:id_catalogo AND Codigo=:codigo
    ORDER BY VigenciaDesde DESC
""")
_CERRAR_VERSION = text("""
    UPDATE Catalogo.ValorEntidad SET VigenciaHasta=DATEADD(day,-1,:vigencia_desde)
    WHERE IdEntidad=:entidad AND IdCatalogo=:id_catalogo AND Codigo=:codigo
      AND VigenciaDesde=:anterior AND (VigenciaHasta IS NULL OR VigenciaHasta>=:vigencia_desde)
""")
_NUEVA_VERSION = text("""
    INSERT Catalogo.ValorEntidad (IdEntidad,IdCatalogo,Codigo,Nombre,VigenciaDesde,VigenciaHasta)
    VALUES (:entidad,:id_catalogo,:codigo,:nombre,:vigencia_desde,:vigencia_hasta)
""")


def _entidad() -> int:
    entidad = actual()
    if entidad is None:
        raise problema(
            403, "ENTIDAD_NO_RESUELTA", "La sesión no tiene una entidad válida."
        )
    return entidad.id


def opciones_vigentes(
    conn: Connection, catalogo: str, fecha: date, *, codigo: str | None = None
) -> list[OpcionPropia]:
    filas = conn.execute(
        _OPCIONES,
        {"entidad": _entidad(), "catalogo": catalogo, "fecha": fecha, "codigo": codigo},
    ).mappings()
    return [OpcionPropia.model_validate(fila) for fila in filas]


@router.get("", openapi_extra={"x-roles": list(_ROLES_LECTURA)})
def catalogos(_: Lector, conn: Db, response: Response) -> list[CatalogoPropio]:
    response.headers["Cache-Control"] = "no-store"
    return [
        CatalogoPropio.model_validate(fila)
        for fila in conn.execute(_CATALOGOS, {"entidad": _entidad()}).mappings()
    ]


@router.post("", status_code=201, openapi_extra={"x-roles": ["ADMIN"]})
def crear(
    datos: NuevoCatalogoPropio, usuario: Editor, conn: Db, request: Request
) -> CatalogoPropio:
    params = {**datos.model_dump(), "entidad": _entidad()}
    with (
        auditar(
            "CREAR",
            "Catalogo.DefinicionEntidad",
            usuario,
            ip_cliente(request.scope),
            "Alta de catálogo propio",
        ) as evento,
        conn.begin(),
    ):
        if conn.execute(_CODIGO, params).scalar() is not None:
            raise problema(
                409,
                "CATALOGO_PROPIO_DUPLICADO",
                "Ya existe un catálogo con ese código.",
            )
        id_catalogo = conn.execute(_ALTA, params).scalar_one()
        evento.id_registro = str(id_catalogo)
        evento.confirmar(conn, cambios={"codigo": datos.codigo})
    return CatalogoPropio(id_catalogo=id_catalogo, **datos.model_dump())


def _exigir_catalogo(conn: Connection, entidad: int, id_catalogo: int) -> None:
    if (
        conn.execute(
            _CATALOGO_EXISTE, {"entidad": entidad, "id_catalogo": id_catalogo}
        ).scalar()
        is None
    ):
        raise problema(404, "CATALOGO_PROPIO_NO_ENCONTRADO", "El catálogo no existe.")


def _listar(
    conn: Connection, id_catalogo: int, incluir_programados: bool
) -> list[NuevoValorPropio]:
    entidad = _entidad()
    _exigir_catalogo(conn, entidad, id_catalogo)
    filas = conn.execute(
        _VALORES,
        {
            "entidad": entidad,
            "id_catalogo": id_catalogo,
            "fecha": hoy(),
            "incluir_programados": int(incluir_programados),
        },
    ).mappings()
    return [NuevoValorPropio.model_validate(fila) for fila in filas]


@router.get("/{id_catalogo}/vigentes", openapi_extra={"x-roles": list(_ROLES_LECTURA)})
def vigentes(
    id_catalogo: IdCatalogo, _: Lector, conn: Db, response: Response
) -> list[NuevoValorPropio]:
    response.headers["Cache-Control"] = "no-store"
    return _listar(conn, id_catalogo, incluir_programados=False)


@router.get("/{id_catalogo}/versiones", openapi_extra={"x-roles": ["ADMIN"]})
def versiones(
    id_catalogo: IdCatalogo, _: Editor, conn: Db, response: Response
) -> list[NuevoValorPropio]:
    response.headers["Cache-Control"] = "no-store"
    return _listar(conn, id_catalogo, incluir_programados=True)


@router.post(
    "/{id_catalogo}/versiones", status_code=201, openapi_extra={"x-roles": ["ADMIN"]}
)
def versionar(
    id_catalogo: IdCatalogo,
    datos: NuevoValorPropio,
    usuario: Editor,
    conn: Db,
    request: Request,
) -> NuevoValorPropio:
    entidad = _entidad()
    params = {**datos.model_dump(), "entidad": entidad, "id_catalogo": id_catalogo}
    if datos.vigencia_desde < hoy():
        raise problema(
            422,
            "VIGENCIA_RETROACTIVA",
            "La vigencia debe empezar hoy o en una fecha posterior.",
        )
    with (
        auditar(
            "CREAR",
            "Catalogo.ValorEntidad",
            usuario,
            ip_cliente(request.scope),
            "Nueva vigencia de valor propio",
            str(id_catalogo),
        ) as evento,
        conn.begin(),
    ):
        _exigir_catalogo(conn, entidad, id_catalogo)
        anterior = conn.execute(_ULTIMA_VERSION, params).scalar()
        if anterior is not None and datos.vigencia_desde <= anterior:
            raise problema(
                409,
                "VIGENCIA_SOLAPADA",
                "La fecha inicial debe ser posterior a la última versión.",
            )
        if anterior is not None:
            conn.execute(_CERRAR_VERSION, {**params, "anterior": anterior})
        conn.execute(_NUEVA_VERSION, params)
        evento.confirmar(
            conn,
            cambios={"codigo": datos.codigo, "desde": datos.vigencia_desde.isoformat()},
        )
    return datos
