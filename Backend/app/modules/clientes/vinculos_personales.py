"""Vínculos declarados en la ficha de un cliente (#387): cónyuge, referencia y los que
llevan sus créditos al Consejo de Administración (BPM-I01.2)."""

from datetime import date, datetime
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field, model_validator
from sqlalchemy import Connection, bindparam, text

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
    expresion_grado = (
        "r.GradoParentesco"
        if conn.execute(_GRADO_INSTALADO).scalar() is not None
        else "CAST(NULL AS tinyint)"
    )
    filas = conn.execute(
        text(f"""
        SELECT {expresion_grado} AS grado, r.IdRelacion AS id_relacion, r.IdClienteRelacionado AS id_cliente_relacionado,
          r.TipoRelacion AS tipo, CONCAT(c.Nombres, ' ', c.Apellidos) AS nombre,
          r.FechaInicio AS fecha_inicio,
          CASE WHEN r.FinalizadoEn IS NULL THEN DATEADD(day,1,r.FechaFin)
            ELSE r.FechaFin END AS fecha_fin,
          r.CreadoPor AS creado_por, r.FechaCreacion AS fecha_creacion,
          r.FinalizadoPor AS finalizado_por, r.FinalizadoEn AS finalizado_en
        FROM Clientes.ClienteRelacion r JOIN Clientes.Cliente c ON c.IdCliente=r.IdClienteRelacionado
        WHERE r.IdCliente=:id
          AND r.TipoRelacion IN :tipos
          AND (CAST(:fecha AS date) IS NULL OR (r.FechaInicio<=:fecha AND (r.FechaFin IS NULL OR r.FechaFin>:fecha
             OR (r.FinalizadoEn IS NULL AND r.FechaFin=:fecha))))
        ORDER BY r.FechaInicio DESC, r.IdRelacion DESC
    """).bindparams(bindparam("tipos", expanding=True)),
        {"id": idCliente, "fecha": a_fecha, "tipos": _TIPOS_PERSONALES},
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
