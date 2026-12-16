"""Endpoints del monitor de tareas programadas (E8-08)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute
from app.core.api.middleware import ip_cliente
from app.core.api.trazas import trazar
from app.core.database.db import seguridad
from app.core.security.auth import Usuario, require_auth, require_roles
from app.modules.sistema import service
from app.modules.sistema.schemas import (
    CambioEstadoEntrada,
    CambioEstadoResultado,
    CambioHorarioEntrada,
    CambioHorarioResultado,
    EjecucionManualEntrada,
    EjecucionManualResultado,
    PageEjecucionesTarea,
    TareaEstado,
)

_CONSULTA = ("ADMIN", "AUDITOR")
_EJECUCION = ("ADMIN",)
_CODIGO_PATH = Annotated[str, Path(pattern=r"^[A-Z0-9_]{1,64}$")]


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/sistema",
    tags=["sistema"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        Depends(_sin_cache),
        trazar("SIS", "Sistema.Tarea"),
    ],
)

Seg = Annotated[Connection, Depends(seguridad)]
Actual = Annotated[Usuario, Depends(require_auth)]


@router.get(
    "/tareas",
    operation_id="SISTareasListar",
    response_model=list[TareaEstado],
    dependencies=[Depends(require_roles(*_CONSULTA))],
    openapi_extra={"x-roles": list(_CONSULTA)},
)
def listar_tareas(conn: Seg, _usuario: Actual) -> list[TareaEstado]:
    """Lista las tareas programadas con su última ejecución, fallidas primero."""
    return service.listar_tareas(conn)


@router.get(
    "/tareas/{codigo}/ejecuciones",
    operation_id="SISTareaEjecuciones",
    response_model=PageEjecucionesTarea,
    dependencies=[Depends(require_roles(*_CONSULTA))],
    openapi_extra={"x-roles": list(_CONSULTA)},
)
def listar_ejecuciones(
    codigo: _CODIGO_PATH,
    conn: Seg,
    _usuario: Actual,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> PageEjecucionesTarea:
    """Historial paginado de ejecuciones de una tarea programada."""
    return service.historial_ejecuciones(conn, codigo, page, page_size)


@router.post(
    "/tareas/{codigo}/ejecuciones",
    operation_id="SISTareaEjecutarManual",
    response_model=EjecucionManualResultado,
    dependencies=[Depends(require_roles(*_EJECUCION))],
    openapi_extra={"x-roles": list(_EJECUCION)},
)
def ejecutar_manual(
    codigo: _CODIGO_PATH,
    entrada: EjecucionManualEntrada,
    request: Request,
    conn: Seg,
    usuario: Actual,
) -> EjecucionManualResultado:
    """Dispara manualmente una tarea mediante el ejecutor existente (ADMIN).

    Ejecución síncrona: el ejecutor actual (app/core/tareas/ejecutor.py y
    app/modules/aprobaciones/tareas.py) no ofrece disparo asíncrono, por lo que
    FastAPI ejecuta la operación en el pool de hilos y responde al concluir.
    """
    return service.ejecutar_manual(
        conn, codigo, entrada.motivo, usuario, ip_cliente(request.scope)
    )


@router.patch(
    "/tareas/{codigo}/estado",
    operation_id="SISTareaCambiarEstado",
    response_model=CambioEstadoResultado,
    dependencies=[Depends(require_roles(*_EJECUCION))],
    openapi_extra={"x-roles": list(_EJECUCION)},
)
def cambiar_estado(
    codigo: _CODIGO_PATH,
    entrada: CambioEstadoEntrada,
    request: Request,
    conn: Seg,
    usuario: Actual,
) -> CambioEstadoResultado:
    """Activa o desactiva una tarea (ADMIN, igual que la ejecución manual).

    Solo modifica Estado. Desactivar una tarea crítica exige confirmarCritica.
    """
    return service.cambiar_estado(
        conn,
        codigo,
        entrada.estado,
        entrada.motivo,
        entrada.confirmar_critica,
        usuario,
        ip_cliente(request.scope),
    )


@router.patch(
    "/tareas/{codigo}/horario",
    operation_id="SISTareaCambiarHorario",
    response_model=CambioHorarioResultado,
    dependencies=[Depends(require_roles(*_EJECUCION))],
    openapi_extra={"x-roles": list(_EJECUCION)},
)
def cambiar_horario(
    codigo: _CODIGO_PATH,
    entrada: CambioHorarioEntrada,
    request: Request,
    conn: Seg,
    usuario: Actual,
) -> CambioHorarioResultado:
    """Cambia la hora (diarias y anual) o el intervalo (periodicas) de una tarea (ADMIN).

    Aplica en el siguiente ciclo del planificador (maximo 60 s), hora de Ecuador.
    Cambiar una tarea critica exige confirmarCritica.
    """
    return service.cambiar_horario(
        conn, codigo, entrada, usuario, ip_cliente(request.scope)
    )
