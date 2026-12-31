"""Vínculos declarados en la ficha de un cliente (#387): cónyuge, referencia y los que
llevan sus créditos al Consejo de Administración (BPM-I01.2)."""

from datetime import date, datetime
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field, model_validator
from sqlalchemy import (
    Connection,
    Date,
    bindparam,
    case,
    cast,
    column,
    func,
    literal_column,
    null,
    or_,
    select,
    table,
    text,
)
from sqlalchemy.dialects.mssql import TINYINT

from app.core.api.errors import ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.database.entidad import actual
from app.core.security import audit
from app.core.security.auth import (
    Usuario,
    UsuarioAuditoria,
    require_auth,
    require_roles,
)
from app.modules.clientes.relaciones import (
    exigir_tipo_para_alta,
    validar_persona_relacionada,
    validar_titular_relacion,
)
from app.modules.clientes.visibilidad import ficha_completa
from app.modules.parametros.service import hoy

TipoVinculo = Literal[
    "Conyuge", "Referencia", "SujetoCupo", "Vinculado", "Consanguinidad", "Afinidad"
]
_GRADOS = {"Consanguinidad": 4, "Afinidad": 2}
_TIPOS_PERSONALES = (
    "Conyuge",
    "Referencia",
    "SujetoCupo",
    "Vinculado",
    "Consanguinidad",
    "Afinidad",
)
_GRADO_INSTALADO = text(
    "SELECT COL_LENGTH(N'Clientes.ClienteRelacion', N'GradoParentesco')"
)
_FAMILIAR = text("""
    SELECT 1 FROM Clientes.Cliente WITH (HOLDLOCK)
    WHERE IdEntidad=:entidad AND IdCliente=:persona
      AND Estado='Activo' AND TipoCliente='Natural'
""")
_INSERTAR_FAMILIAR = text("""
    INSERT Clientes.ClienteRelacion
        (IdEntidad,IdCliente,IdClienteRelacionado,TipoRelacion,GradoParentesco,FechaInicio,CreadoPor)
    OUTPUT inserted.IdRelacion
    VALUES (:entidad,:id,:persona,:tipo,:grado,:inicio,:actor)
""")
_INSERTAR_PERSONAL = text("""
    INSERT Clientes.ClienteRelacion
        (IdCliente,IdClienteRelacionado,TipoRelacion,FechaInicio,CreadoPor)
    OUTPUT inserted.IdRelacion VALUES (:id,:persona,:tipo,:inicio,:actor)
""")
# Terminarlos baja la exigencia de aprobación: no lo hace quien coloca el crédito
_REGULADOS = frozenset({"SujetoCupo", "Vinculado"})
Db = Annotated[Connection, Depends(cooperativa)]


def _requiere_ficha_completa(
    usuario: Annotated[Usuario, Depends(require_auth)],
) -> None:
    if not ficha_completa(usuario):
        raise problema(403, "SIN_PERMISO", "Se requiere acceso a la ficha completa.")


router = APIRouter(
    route_class=ProblemDetailsRoute, dependencies=[Depends(_requiere_ficha_completa)]
)
edicion = [Depends(require_roles("ADMIN", "ASESOR"))]


class AltaVinculo(CamelModel):
    tipo: TipoVinculo
    id_cliente_relacionado: int = Field(gt=0)
    fecha_inicio: date
    grado: Annotated[int, Field(strict=True, ge=1, le=4)] | None = None

    @model_validator(mode="after")
    def validar_grado(self) -> Self:
        maximo = _GRADOS.get(self.tipo)
        if maximo is None and self.grado is not None:
            raise ValueError("Solo se asigna un grado a vínculos de parentesco.")
        if maximo is not None and (self.grado is None or self.grado > maximo):
            raise ValueError(f"Selecciona un grado de parentesco entre 1 y {maximo}.")
        return self


class FinVinculo(CamelModel):
    fecha_fin: date


class VinculoPersonal(CamelModel):
    id_relacion: int
    id_cliente_relacionado: int
    tipo: TipoVinculo
    nombre: str
    fecha_inicio: date
    fecha_fin: date | None
    grado: int | None = None
    creado_por: int | None
    fecha_creacion: datetime
    finalizado_por: int | None
    finalizado_en: datetime | None


def _auditar(accion: str, relacion: int, actor: int, request: Request) -> None:
    audit.registrar(
        audit.EventoAuditoria(
            accion=accion,
            tabla="Clientes.ClienteRelacion",
            id_registro=str(relacion),
            resultado="Exitoso",
            usuario=actor,
            ip=ip_cliente(request.scope),
            descripcion="Actualización de vínculos de la ficha.",
        )
    )


_RELACION = table(
    "ClienteRelacion",
    column("IdRelacion"),
    column("IdCliente"),
    column("IdClienteRelacionado"),
    column("TipoRelacion"),
    column("FechaInicio"),
    column("FechaFin"),
    column("CreadoPor"),
    column("FechaCreacion"),
    column("FinalizadoPor"),
    column("FinalizadoEn"),
    column("GradoParentesco"),
    schema="Clientes",
)
_CLIENTE = table(
    "Cliente",
    column("IdCliente"),
    column("Nombres"),
    column("Apellidos"),
    schema="Clientes",
)
_FECHA = cast(bindparam("fecha"), Date)
_LISTAR = (
    select(
        _RELACION.c.IdRelacion.label("id_relacion"),
        _RELACION.c.IdClienteRelacionado.label("id_cliente_relacionado"),
        _RELACION.c.TipoRelacion.label("tipo"),
        func.concat(_CLIENTE.c.Nombres, " ", _CLIENTE.c.Apellidos).label("nombre"),
        _RELACION.c.FechaInicio.label("fecha_inicio"),
        case(
            (
                _RELACION.c.FinalizadoEn.is_(None),
                func.dateadd(literal_column("day"), 1, _RELACION.c.FechaFin),
            ),
            else_=_RELACION.c.FechaFin,
        ).label("fecha_fin"),
        _RELACION.c.CreadoPor.label("creado_por"),
        _RELACION.c.FechaCreacion.label("fecha_creacion"),
        _RELACION.c.FinalizadoPor.label("finalizado_por"),
        _RELACION.c.FinalizadoEn.label("finalizado_en"),
    )
    .select_from(
        _RELACION.join(
            _CLIENTE, _CLIENTE.c.IdCliente == _RELACION.c.IdClienteRelacionado
        )
    )
    .where(
        _RELACION.c.IdCliente == bindparam("id"),
        _RELACION.c.TipoRelacion.in_(_TIPOS_PERSONALES),
        or_(
            _FECHA.is_(None),
            (_RELACION.c.FechaInicio <= _FECHA)
            & or_(
                _RELACION.c.FechaFin.is_(None),
                _RELACION.c.FechaFin > _FECHA,
                _RELACION.c.FinalizadoEn.is_(None) & (_RELACION.c.FechaFin == _FECHA),
            ),
        ),
    )
    .order_by(_RELACION.c.FechaInicio.desc(), _RELACION.c.IdRelacion.desc())
)


@router.get(
    "/{idCliente}/relaciones/personales",
    dependencies=[Depends(require_roles("ASESOR", "SUPERVISOR", "ADMIN"))],
)
def listar_vinculos_personales(
    idCliente: int,
    conn: Db,
    response: Response,
    a_fecha: Annotated[date | None, Query(alias="aFecha")] = None,
) -> list[VinculoPersonal]:
    response.headers["Cache-Control"] = "no-store"
    validar_titular_relacion(conn, idCliente, escritura=False)
    grado = (
        _RELACION.c.GradoParentesco
        if conn.execute(_GRADO_INSTALADO).scalar() is not None
        else cast(null(), TINYINT)
    )
    filas = conn.execute(
        _LISTAR.add_columns(grado.label("grado")), {"id": idCliente, "fecha": a_fecha}
    ).mappings()
    return [VinculoPersonal.model_validate(fila) for fila in filas]


@router.post(
    "/{idCliente}/relaciones/personales", dependencies=edicion, status_code=201
)
def agregar_vinculo_personal(
    idCliente: int,
    datos: AltaVinculo,
    conn: Db,
    actor: UsuarioAuditoria,
    request: Request,
) -> int:
    fecha = hoy()
    if datos.fecha_inicio > fecha or datos.id_cliente_relacionado == idCliente:
        raise problema(
            422, "RELACION_INVALIDA", "Revisa la persona y la fecha de inicio."
        )
    valores: dict[str, int | str | date | None] = {
        "id": idCliente,
        "persona": datos.id_cliente_relacionado,
        "tipo": datos.tipo,
        "inicio": datos.fecha_inicio,
        "actor": actor,
    }
    with conn.begin():
        tipo_titular = validar_titular_relacion(conn, idCliente, escritura=True)
        exigir_tipo_para_alta(conn, datos.tipo, fecha)
        es_parentesco = datos.tipo in _GRADOS
        if (es_parentesco or datos.tipo == "Conyuge") and tipo_titular != "Natural":
            raise problema(
                422,
                "RELACION_INVALIDA",
                "Solo una persona natural puede registrar este vínculo.",
            )
        insertar = _INSERTAR_PERSONAL
        if es_parentesco:
            entidad = actual()
            if entidad is None or not entidad.activa:
                raise problema(403, "ENTIDAD_NO_RESUELTA", "No hay una entidad activa.")
            if conn.execute(_GRADO_INSTALADO).scalar() is None:
                raise problema(
                    503,
                    "PARENTESCO_NO_DISPONIBLE",
                    "El catálogo de parentesco no está instalado.",
                )
            valores.update(entidad=entidad.id, grado=datos.grado)
            if conn.execute(_FAMILIAR, valores).scalar_one_or_none() is None:
                raise problema(
                    422,
                    "RELACIONADO_INVALIDO",
                    "Elige una persona natural activa de la cooperativa.",
                )
            insertar = _INSERTAR_FAMILIAR
        else:
            validar_persona_relacionada(
                conn, datos.id_cliente_relacionado, datos.fecha_inicio
            )
        if conn.execute(
            text("""
            SELECT 1 FROM Clientes.ClienteRelacion
            WHERE IdCliente=:id AND IdClienteRelacionado=:persona AND TipoRelacion=:tipo
                AND (FechaFin IS NULL OR FechaFin>:inicio
                     OR (FinalizadoEn IS NULL AND FechaFin=:inicio))
        """),
            valores,
        ).first():
            raise problema(
                409,
                "RELACION_DUPLICADA",
                "El vínculo ya existe para esta persona y período.",
            )
        relacion = conn.execute(insertar, valores).scalar_one()
    _auditar("CLI_RELACION_INICIADA", relacion, actor, request)
    return relacion


@router.post(
    "/{idCliente}/relaciones/personales/{idRelacion}/fin",
    dependencies=edicion,
    status_code=204,
    response_model=None,
)
def finalizar_vinculo_personal(
    idCliente: int,
    idRelacion: int,
    datos: FinVinculo,
    conn: Db,
    actor: UsuarioAuditoria,
    request: Request,
    usuario: Annotated[Usuario, Depends(require_auth)],
) -> None:
    with conn.begin():
        validar_titular_relacion(conn, idCliente, escritura=True)
        fila = conn.execute(
            text("""
            SELECT FechaInicio, FechaFin, TipoRelacion FROM Clientes.ClienteRelacion
            WHERE IdCliente=:id AND IdRelacion=:rel
              AND TipoRelacion IN :tipos
        """).bindparams(bindparam("tipos", expanding=True)),
            {"id": idCliente, "rel": idRelacion, "tipos": _TIPOS_PERSONALES},
        ).first()
        if fila is None:
            raise problema(
                404, "RELACION_NO_ENCONTRADA", "No se encontró este vínculo."
            )
        if fila.TipoRelacion in _REGULADOS and "ADMIN" not in usuario.roles:
            raise problema(
                403, "SIN_PERMISO", "Este vínculo solo lo termina administración."
            )
        if fila.FechaFin is not None:
            raise problema(
                409, "RELACION_FINALIZADA", "El vínculo ya tiene fecha de fin."
            )
        if not fila.FechaInicio <= datos.fecha_fin <= hoy():
            raise problema(
                422,
                "FECHA_INVALIDA",
                "Revisa la fecha desde la que finaliza el vínculo.",
            )
        conn.execute(
            text("""
            UPDATE Clientes.ClienteRelacion SET FechaFin=:fin,
                FinalizadoPor=:actor, FinalizadoEn=SYSUTCDATETIME() WHERE IdRelacion=:rel
        """),
            {"fin": datos.fecha_fin, "actor": actor, "rel": idRelacion},
        )
    _auditar("CLI_RELACION_TERMINADA", idRelacion, actor, request)
