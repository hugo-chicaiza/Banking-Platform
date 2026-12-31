"""Endpoints del motor de reportes (E8-03)."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute
from app.core.api.middleware import ip_cliente
from app.core.csv import RESPUESTA_CSV
from app.core.database.db import cooperativa
from app.core.security.auth import ROLES, Usuario, require_auth
from app.modules.reportes import aprobaciones as _aprobaciones  # noqa: F401
from app.modules.reportes import caja as _caja  # noqa: F401
from app.modules.reportes import cartera as _cartera  # noqa: F401
from app.modules.reportes import contables as _contables  # noqa: F401
from app.modules.reportes import cuentas as _cuentas  # noqa: F401
from app.modules.reportes import seguridad as _seguridad  # noqa: F401
from app.modules.reportes import service
from app.modules.reportes import tareas as _tareas  # noqa: F401
from app.modules.reportes.schemas import (
    EntradaExportacion,
    EntradaVista,
    PageEjecuciones,
    ReporteCatalogo,
    VistaReporte,
)

_X_ROLES = {"x-roles": list(ROLES)}
_CODIGO_PATH = Annotated[str, Path(pattern=r"^[A-Z0-9-]{1,10}$")]


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/reportes",
    tags=["reportes"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth), Depends(_sin_cache)],
)

Coop = Annotated[Connection, Depends(cooperativa)]
Actual = Annotated[Usuario, Depends(require_auth)]


@router.get(
    "",
    operation_id="REPListar",
    response_model=list[ReporteCatalogo],
    openapi_extra=_X_ROLES,
)
def listar_reportes(coop: Coop, usuario: Actual) -> list[ReporteCatalogo]:
    """Reportes activos autorizados para el usuario."""
    return service.listar_reportes(coop, usuario)


@router.get(
    "/ejecuciones",
    operation_id="REPEjecuciones",
    response_model=PageEjecuciones,
    openapi_extra=_X_ROLES,
)
def listar_ejecuciones(
    coop: Coop,
    usuario: Actual,
    desde: date | None = None,
    hasta: date | None = None,
    codigo: Annotated[str | None, Query(pattern=r"^[A-Z0-9-]{1,10}$")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> PageEjecuciones:
    """Historial paginado de ejecuciones; ADMIN y AUDITOR ven todas."""
    return service.listar_ejecuciones(
        coop,
        usuario,
        desde=desde,
        hasta=hasta,
        codigo=codigo,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/{codigo}/vista",
    operation_id="REPVista",
    response_model=VistaReporte,
    openapi_extra=_X_ROLES,
)
def vista_reporte(
    codigo: _CODIGO_PATH,
    entrada: EntradaVista,
    request: Request,
    coop: Coop,
    usuario: Actual,
) -> VistaReporte:
    """Vista previa paginada con totales sobre todo el resultado filtrado."""
    return service.ejecutar_vista(
        coop,
        codigo,
        entrada.filtros,
        entrada.page,
        entrada.page_size,
        usuario,
        ip_cliente(request.scope),
    )


@router.post(
    "/{codigo}/exportacion",
    operation_id="REPExportar",
    response_class=Response,
    responses={
        **RESPUESTAS_ERROR,
        **RESPUESTA_CSV,
        200: {
            "description": "Reporte CSV o PDF",
            "content": {
                "text/csv": {"schema": {"type": "string"}},
                "application/pdf": {"schema": {"type": "string", "format": "binary"}},
            },
        },
    },
    openapi_extra=_X_ROLES,
)
def exportar_reporte(
    codigo: _CODIGO_PATH,
    formato: str,
    entrada: EntradaExportacion,
    request: Request,
    coop: Coop,
    usuario: Actual,
) -> Response:
    """Exportación CSV o PDF sujeta al menor tope entre el reporte y el parámetro."""
    return service.exportar_reporte(
        coop,
        codigo,
        formato,
        entrada.filtros,
        usuario,
        ip_cliente(request.scope),
    )
