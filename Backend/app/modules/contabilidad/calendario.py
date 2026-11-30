from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import Field
from sqlalchemy import Connection

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.core.security.permisos import PERMISOS
from app.modules.auth.agencias import exigir_operador_institucional_contable
from app.modules.contabilidad import calendario_service
from app.modules.contabilidad.schemas import FechaContable

router = APIRouter(route_class=ProblemDetailsRoute, responses=RESPUESTAS_ERROR)
Db = Annotated[Connection, Depends(cooperativa)]
AnioPath = Annotated[int, Path(ge=1, le=9998)]
AnioQuery = Annotated[int, Query(ge=1, le=9998)]
_ROLES_LECTURA = ("CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR")


class DiaCalendarioContable(FechaContable):
    estado_dia: Literal["ABIERTO", "CERRADO"]
    cerrado_por: int | None
    fecha_cierre: datetime | None
    id_feriado: int | None
    nombre_feriado: str | None


class CalendarioContableAnual(CamelModel):
    anio: int
    dias: list[DiaCalendarioContable]
    aviso_calendario_siguiente: bool


class PeriodoContable(CamelModel):
    id_periodo_contable: int
    anio: int
    mes: Annotated[int, Field(ge=1, le=12)]
    estado: str
    cerrado_por: int | None
    fecha_cierre: datetime | None


class CalendarioContableGenerado(CamelModel):
    anio: int
    dias_generados: Annotated[int, Field(ge=365, le=366)]
    periodos_generados: Literal[12]


@router.get(
    "/calendario/{anio}",
    operation_id="E405Calendario",
    response_model=CalendarioContableAnual,
    responses={
        404: {**RESPUESTAS_ERROR[404], "description": "CALENDARIO_NO_EXISTE"},
        409: {**RESPUESTAS_ERROR[409], "description": "CALENDARIO_INCOMPLETO"},
    },
    dependencies=[Depends(require_roles(*_ROLES_LECTURA)), Depends(solo_parametros())],
    openapi_extra={"x-roles": list(_ROLES_LECTURA), "x-permission": "CON-CONSULTAR"},
)
def consultar_anual(conn: Db, anio: AnioPath):
    return calendario_service.consultar_anual(conn, anio)


@router.get(
    "/periodos",
    operation_id="E405Periodos",
    response_model=list[PeriodoContable],
    responses={
        404: {**RESPUESTAS_ERROR[404], "description": "CALENDARIO_NO_EXISTE"},
        409: {**RESPUESTAS_ERROR[409], "description": "CALENDARIO_INCOMPLETO"},
    },
    dependencies=[
        Depends(require_roles(*_ROLES_LECTURA)),
        Depends(solo_parametros("anio")),
    ],
    openapi_extra={"x-roles": list(_ROLES_LECTURA), "x-permission": "CON-CONSULTAR"},
)
def consultar_periodos(conn: Db, anio: AnioQuery):
    return calendario_service.consultar_periodos(conn, anio)


@router.post(
    "/calendario/{anio}",
    operation_id="E405GenerarCalendario",
    status_code=201,
    response_model=CalendarioContableGenerado,
    responses={
        409: {
            **RESPUESTAS_ERROR[409],
            "description": "ANIO_NO_GENERABLE, CALENDARIO_EXISTENTE, CALENDARIO_INCOMPLETO, CONFIGURACION_CALENDARIO_FALTANTE, CALENDARIO_OCUPADO",
        },
    },
    dependencies=[
        Depends(require_permiso("con-calendario")),
        Depends(exigir_operador_institucional_contable),
        Depends(solo_parametros()),
    ],
    openapi_extra={
        "x-roles": list(PERMISOS["con-calendario"]),
        "x-permission": "CON-CALENDARIO",
    },
)
def generar_anual(conn: Db, anio: AnioPath, request: Request, usuario: UsuarioActual):
    return calendario_service.generar_anual(
        conn, anio, usuario, ip_cliente(request.scope)
    )
