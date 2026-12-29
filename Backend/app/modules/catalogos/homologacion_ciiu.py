"""Homologaciones CIIU privadas por entidad y vigencia."""

from datetime import date
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

from app.core.api.errors import problema, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.database.entidad import actual
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar
from app.modules.parametros.service import hoy

router = APIRouter(prefix="/ciiu/homologaciones")
_ROLES_LECTURA = ("ADMIN", "ASESOR", "SUPERVISOR")
Lector = Annotated[Usuario, Depends(require_roles(*_ROLES_LECTURA))]
Administrador = Annotated[Usuario, Depends(require_roles("ADMIN"))]
Db = Annotated[Connection, Depends(cooperativa)]
Actividad = Annotated[int, Path(gt=0, le=2147483647)]
Sistema = Literal["SEPS", "BURO", "RED", "ASEGURADORA"]


class Alta(CamelModel):
    model_config = ConfigDict(extra="forbid")

    sistema: Sistema
    codigo_externo: Annotated[
        str,
        Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$"),
    ]
    vigencia_desde: date
    vigencia_hasta: date | None = None

    @model_validator(mode="after")
    def fechas_coherentes(self) -> Self:
        if (
            self.vigencia_hasta is not None
            and self.vigencia_hasta < self.vigencia_desde
        ):
            raise ValueError("La fecha final debe ser igual o posterior a la inicial.")
        return self


class Homologacion(Alta):
    id_homologacion: int


_VIGENTE = text("""
    SELECT 1
    FROM Catalogo.ActividadEconomica a
    JOIN Catalogo.ActividadEconomica s ON s.IdActividadEconomica=a.IdActividadPadre
    WHERE a.IdActividadEconomica=:actividad AND a.Nivel=2 AND s.Nivel=1
      AND a.Estado='A' AND s.Estado='A'
      AND a.VigenciaDesde<=:fecha AND (a.VigenciaHasta IS NULL OR a.VigenciaHasta>=:fecha)
      AND s.VigenciaDesde<=:fecha AND (s.VigenciaHasta IS NULL OR s.VigenciaHasta>=:fecha)
""")
_EXISTE_DIVISION = text("""
    SELECT 1 FROM Catalogo.ActividadEconomica
    WHERE IdActividadEconomica=:actividad AND Nivel=2
""")
_LISTAR = text("""
    SELECT IdHomologacion AS id_homologacion, Sistema AS sistema,
           CodigoExterno AS codigo_externo, VigenciaDesde AS vigencia_desde,
           VigenciaHasta AS vigencia_hasta
    FROM Catalogo.HomologacionCiiu
    WHERE IdEntidad=:entidad AND IdActividadEconomica=:actividad
      AND VigenciaDesde<=:hasta AND (VigenciaHasta IS NULL OR VigenciaHasta>=:desde)
    ORDER BY Sistema, VigenciaDesde DESC
""")
_SOLAPE = text("""
    SELECT TOP (1) 1 FROM Catalogo.HomologacionCiiu WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdActividadEconomica=:actividad AND Sistema=:sistema
      AND (CAST(:vigencia_hasta AS date) IS NULL OR VigenciaDesde<=:vigencia_hasta)
      AND (VigenciaHasta IS NULL OR VigenciaHasta>=:vigencia_desde)
""")
_INSERTAR = text("""
    INSERT Catalogo.HomologacionCiiu
        (IdEntidad,IdActividadEconomica,Sistema,CodigoExterno,VigenciaDesde,VigenciaHasta)
    OUTPUT inserted.IdHomologacion
    VALUES (:entidad,:actividad,:sistema,:codigo_externo,:vigencia_desde,:vigencia_hasta)
""")


def _exigir_actividad(conn: Connection, actividad: int, fecha: date) -> None:
    if (
        conn.execute(_VIGENTE, {"actividad": actividad, "fecha": fecha}).scalar()
        is None
    ):
        raise problema(404, "CIIU_NO_VIGENTE", "La actividad no está vigente.")


def _entidad_sesion() -> int:
    entidad = actual()
    if entidad is None:
        raise problema(
            403, "ENTIDAD_NO_RESUELTA", "La sesión no tiene una entidad válida."
        )
    return entidad.id


@router.get(
    "/{actividad}",
    dependencies=[Depends(solo_parametros("anio"))],
    openapi_extra={"x-roles": list(_ROLES_LECTURA)},
)
def listar(
    actividad: Actividad,
    _: Lector,
    conn: Db,
    response: Response,
    anio: Annotated[int | None, Query(ge=1900, le=9998)] = None,
) -> list[Homologacion]:
    entidad = _entidad_sesion()
    if anio is None:
        desde = hasta = hoy()
        _exigir_actividad(conn, actividad, desde)
    else:
        if conn.execute(_EXISTE_DIVISION, {"actividad": actividad}).scalar() is None:
            raise problema(404, "CIIU_NO_ENCONTRADO", "La división no existe.")
        desde, hasta = date(anio, 1, 1), date(anio, 12, 31)
    resultado = conn.execute(
        _LISTAR,
        {
            "entidad": entidad,
            "actividad": actividad,
            "desde": desde,
            "hasta": hasta,
        },
    ).mappings()
    response.headers["Cache-Control"] = "no-store"
    return [Homologacion.model_validate(fila) for fila in resultado]


@router.post("/{actividad}", status_code=201, openapi_extra={"x-roles": ["ADMIN"]})
def crear(
    actividad: Actividad, alta: Alta, request: Request, usuario: Administrador, conn: Db
) -> Homologacion:
    valores = {
        **alta.model_dump(),
        "entidad": _entidad_sesion(),
        "actividad": actividad,
    }
    with (
        auditar(
            "CREAR",
            "Catalogo.HomologacionCiiu",
            usuario,
            ip_cliente(request.scope),
            "Alta de una equivalencia CIIU",
        ) as auditado,
        conn.begin(),
    ):
        _exigir_actividad(conn, actividad, alta.vigencia_desde)
        if conn.execute(_SOLAPE, valores).scalar() is not None:
            raise problema(
                409, "VIGENCIA_SOLAPADA", "Ya existe una equivalencia para ese periodo."
            )
        id_homologacion = int(conn.execute(_INSERTAR, valores).scalar_one())
        auditado.id_registro = str(id_homologacion)
        auditado.confirmar(
            conn,
            cambios={
                "idActividadEconomica": actividad,
                "despues": alta.model_dump(mode="json"),
            },
        )
    return Homologacion(id_homologacion=id_homologacion, **alta.model_dump())
