"""Horarios de atención propios de la cooperativa para canales del catálogo común."""

from typing import Annotated, Self

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.database.entidad import actual
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import auditar

router = APIRouter(prefix="/canales/{id_canal}/horario")
ROLES_LECTURA = ("ADMIN", "ASESOR", "SUPERVISOR")
Lector = Annotated[Usuario, Depends(require_roles(*ROLES_LECTURA))]
Editor = Annotated[Usuario, Depends(require_roles("ADMIN"))]
Db = Annotated[Connection, Depends(cooperativa)]
Canal = Annotated[int, Path(gt=0, le=2_147_483_647)]
DiaISO = Annotated[int, Field(ge=1, le=7, strict=True)]
_TABLA = "Canal.HorarioAtencion"


class Intervalo(CamelModel):
    model_config = ConfigDict(extra="forbid")

    abre_minuto: Annotated[int, Field(ge=0, le=1439, strict=True)] | None
    cierra_minuto: Annotated[int, Field(ge=1, le=1440, strict=True)] | None

    @model_validator(mode="after")
    def intervalo_valido(self) -> Self:
        if self.abre_minuto is None and self.cierra_minuto is None:
            return self
        if (
            self.abre_minuto is None
            or self.cierra_minuto is None
            or self.abre_minuto >= self.cierra_minuto
        ):
            raise ValueError(
                "Indique un intervalo válido o marque el día como cerrado."
            )
        return self


class DiaHorario(Intervalo):
    dia_iso: DiaISO


_CANAL = text("SELECT 1 FROM Canal.Canal WHERE IdCanal=:canal AND Estado='A'")
_LISTAR = text("""
    SELECT DiaISO AS dia_iso, AbreMinuto AS abre_minuto, CierraMinuto AS cierra_minuto
    FROM Canal.HorarioAtencion
    WHERE IdEntidad=:entidad AND IdCanal=:canal ORDER BY DiaISO
""")
_ANTERIOR = text("""
    SELECT DiaISO AS dia_iso, AbreMinuto AS abre_minuto, CierraMinuto AS cierra_minuto
    FROM Canal.HorarioAtencion WITH (UPDLOCK,HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdCanal=:canal AND DiaISO=:dia_iso
""")
_INSERTAR = text("""
    INSERT Canal.HorarioAtencion (IdEntidad,IdCanal,DiaISO,AbreMinuto,CierraMinuto)
    VALUES (:entidad,:canal,:dia_iso,:abre_minuto,:cierra_minuto)
""")
_ACTUALIZAR = text("""
    UPDATE Canal.HorarioAtencion SET AbreMinuto=:abre_minuto,CierraMinuto=:cierra_minuto
    WHERE IdEntidad=:entidad AND IdCanal=:canal AND DiaISO=:dia_iso
""")


def _entidad_sesion() -> int:
    entidad = actual()
    if entidad is None:
        raise problema(
            403, "ENTIDAD_NO_RESUELTA", "La sesión no tiene una entidad válida."
        )
    return entidad.id


def _exigir_canal(conn: Connection, id_canal: int) -> None:
    if conn.execute(_CANAL, {"canal": id_canal}).scalar() is None:
        raise problema(404, "CANAL_NO_ENCONTRADO", "El canal no está disponible.")


@router.get("", openapi_extra={"x-roles": list(ROLES_LECTURA)})
def listar(
    id_canal: Canal, _: Lector, conn: Db, response: Response
) -> list[DiaHorario]:
    entidad = _entidad_sesion()
    _exigir_canal(conn, id_canal)
    filas = conn.execute(_LISTAR, {"entidad": entidad, "canal": id_canal}).mappings()
    response.headers["Cache-Control"] = "no-store"
    return [DiaHorario.model_validate(fila) for fila in filas]


@router.put("/{dia}", openapi_extra={"x-roles": ["ADMIN"]})
def guardar(
    id_canal: Canal,
    dia: Annotated[int, Path(ge=1, le=7)],
    intervalo: Intervalo,
    request: Request,
    usuario: Editor,
    conn: Db,
) -> DiaHorario:
    horario = DiaHorario(dia_iso=dia, **intervalo.model_dump())
    parametros = {
        "entidad": _entidad_sesion(),
        "canal": id_canal,
        **horario.model_dump(),
    }
    with (
        auditar(
            "ACTUALIZAR",
            _TABLA,
            usuario,
            ip_cliente(request.scope),
            "Configuración del horario de atención",
            f"{id_canal}/{dia}",
            solo_fallos=True,
        ) as auditado,
        conn.begin(),
    ):
        _exigir_canal(conn, id_canal)
        fila = conn.execute(_ANTERIOR, parametros).mappings().one_or_none()
        anterior = DiaHorario.model_validate(fila) if fila is not None else None
        if anterior != horario:
            conn.execute(_INSERTAR if anterior is None else _ACTUALIZAR, parametros)
            auditado.confirmar(
                conn,
                cambios={
                    "antes": anterior.model_dump(mode="json", by_alias=True)
                    if anterior
                    else None,
                    "despues": horario.model_dump(mode="json", by_alias=True),
                },
            )
    return horario
