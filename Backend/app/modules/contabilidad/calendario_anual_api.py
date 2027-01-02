"""E4-05 (#2357) · Rutas del calendario contable anual. Roles: CONTADOR, ADMIN y SUPERVISOR.

Se incluye en el router de contabilidad, así que también exige la agencia matriz.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.core.security.operador import IdInterno, exigir_id_interno
from app.modules.contabilidad import calendario_anual

ROLES_CALENDARIO = ["CONTADOR", "ADMIN", "SUPERVISOR"]

router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_roles(*ROLES_CALENDARIO)),
        Depends(solo_parametros()),
    ],
)
Db = Annotated[Connection, Depends(cooperativa)]


@router.get(
    "/calendario",
    operation_id="CONCalendario",
    response_model=calendario_anual.CalendarioContable,
    openapi_extra={"x-roles": ROLES_CALENDARIO},
)
def consultar_calendario(conn: Db) -> Any:
    """Hasta cuándo hay calendario, qué año sigue y qué falta para generarlo."""
    return calendario_anual.consultar(conn)


@router.post(
    "/calendario/{anio}",
    operation_id="CONCalendarioGenerar",
    status_code=201,
    response_model=calendario_anual.CalendarioGenerado,
    responses={
        409: {
            **RESPUESTAS_ERROR[409],
            "description": "CALENDARIO_EXISTENTE: el año ya está cargado. "
            "CALENDARIO_NO_CONSECUTIVO: falta generar antes otro año. "
            "FERIADOS_SIN_REGISTRAR: el año no tiene feriados nacionales. "
            "CALENDARIO_INCOMPLETO: el último año no llega al 31 de diciembre. "
            "CALENDARIO_SIN_BASE: la cooperativa no tiene calendario.",
        }
    },
    openapi_extra={"x-roles": ROLES_CALENDARIO},
)
def generar_calendario(
    conn: Db,
    anio: Annotated[int, Path(ge=2000, le=2100)],
    usuario: UsuarioActual,
    id_interno: IdInterno,
    request: Request,
) -> Any:
    """Genera los días y los 12 períodos del año, con sus feriados nacionales."""
    exigir_id_interno(id_interno)
    return calendario_anual.generar(conn, usuario, ip_cliente(request.scope), anio)
