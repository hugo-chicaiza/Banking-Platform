"""E4-06 (#384), PR 2 · Rutas del cierre diario. Roles: CONTADOR, ADMIN y SUPERVISOR.

Se incluye en el router de contabilidad, así que también exige la agencia matriz
(exigir_matriz). El historial (GET /cierres-diarios) llega después.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.core.security.operador import IdInterno, exigir_id_interno
from app.modules.contabilidad import cierre_diario
from app.modules.contabilidad.schemas import (
    CierreDiario,
    CierreDiarioCrear,
    CierrePendiente,
)

ROLES_CIERRE = ["CONTADOR", "ADMIN", "SUPERVISOR"]

router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_roles(*ROLES_CIERRE)),
        Depends(solo_parametros()),
    ],
)
Db = Annotated[Connection, Depends(cooperativa)]


def _error(status: int, descripcion: str) -> dict[str, Any]:
    return {**RESPUESTAS_ERROR[status], "description": descripcion}


@router.get(
    "/cierres-diarios/pendiente",
    operation_id="CON07Pendiente",
    response_model=CierrePendiente,
    openapi_extra={"x-roles": ROLES_CIERRE},
)
def cierre_pendiente(conn: Db) -> Any:
    """El día contable que toca cerrar y el resultado de cada verificación, sin
    escribir nada. `puedeCerrar` es falso si alguna verificación falló."""
    return cierre_diario.pendiente(conn)


@router.post(
    "/cierres-diarios",
    operation_id="CON07Cerrar",
    status_code=201,
    response_model=CierreDiario,
    responses={
        403: _error(
            403,
            "SIN_PERMISO: el rol no cierra días. USUARIO_INTERNO_NO_VINCULADO: el "
            "usuario no tiene vínculo institucional. ACCESO_EXCLUSIVO_MATRIZ: la "
            "agencia activa no es la matriz.",
        ),
        404: _error(404, "FECHA_NO_ENCONTRADA: la fecha no está en el calendario."),
        409: _error(
            409,
            "CIERRE_BLOQUEADO: alguna verificación falló; `bloqueos` trae una línea "
            "por paso fallido (TRANSACCIONES_SIN_ASIENTO, JORNADAS_ABIERTAS, "
            "ASIENTOS_SIN_CONTABILIZAR, RETENIDOS, CUADRE_DEL_DIA, RED_PARTIDAS, SEGURO_DEPOSITOS). "
            "RED_PARTIDAS: el saldo de 16909005 y 25909010 debe igualar sus partidas abiertas (E10-04). "
            "SEGURO_DEPOSITOS solo actúa el último día contable del mes: falla si "
            "faltan los parámetros, las cuentas o las plantillas del Seguro de "
            "Depósitos (E4-09). SEGURO_DEPOSITOS_RECHAZADO, AGENCIA_MATRIZ_REQUERIDA: "
            "no se pudieron registrar los asientos del Seguro de Depósitos; el día "
            "no se cierra. "
            "DIA_ANTERIOR_ABIERTO: hay un día contable anterior sin cerrar. "
            "DIA_ANTERIOR_AL_INICIO: el día es anterior al último cierre. "
            "DIA_YA_CERRADO: el día ya está cerrado. DIA_EN_CURSO: el día no ha "
            "terminado. DIA_NO_CONTABLE: el día no es contable.",
        ),
    },
    openapi_extra={"x-roles": ROLES_CIERRE},
)
def cerrar_dia(
    conn: Db,
    datos: CierreDiarioCrear,
    id_interno: IdInterno,
    usuario: UsuarioActual,
    request: Request,
) -> Any:
    """Cierra un día contable: 201 con el registro y el resultado de los pasos.

    Una sola transacción con el applock de contabilización: valida el día y el orden,
    corre las verificaciones y, si todas pasan, registra lo que escriben los pasos (el
    último día contable del mes, los asientos del Seguro de Depósitos) y el día como
    CERRADO. Desde
    ahí, cualquier asiento con esa fecha se rechaza con DIA_CERRADO.
    """
    actor = exigir_id_interno(id_interno)
    return cierre_diario.cerrar(
        conn, usuario, actor, ip_cliente(request.scope), datos.fecha
    )
