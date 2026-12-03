"""E4-09 (#506) · Consulta del cálculo del Seguro de Depósitos del mes.

Roles: los del cierre mensual (CONTADOR, ADMIN y SUPERVISOR). Se incluye en el router
de contabilidad, así que también exige la agencia matriz (exigir_matriz). Importar este
módulo registra la precondición CONTRIBUCION_NO_PAGADA del cierre mensual.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.database.db import cooperativa
from app.core.security.auth import require_roles
from app.modules.contabilidad import cierre_mensual, seguro_depositos
from app.modules.contabilidad.schemas import SeguroDepositosMes

ROLES_SEGURO = sorted(cierre_mensual.ROLES)

router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_roles(*ROLES_SEGURO)),
        Depends(solo_parametros()),
    ],
)
Db = Annotated[Connection, Depends(cooperativa)]
Anio = Annotated[int, Path(ge=2000, le=2100)]
Mes = Annotated[int, Path(ge=1, le=12)]


def _error(status: int, descripcion: str) -> dict[str, Any]:
    return {**RESPUESTAS_ERROR[status], "description": descripcion}


@router.get(
    "/periodos/{anio}/{mes}/seguro-depositos",
    operation_id="E409SeguroDepositos",
    response_model=SeguroDepositosMes,
    responses={
        404: _error(404, "PERIODO_NO_ENCONTRADO: el mes no está en PeriodoContable."),
        409: _error(
            409,
            "PARAMETRO_SIN_VALOR: falta el valor vigente de una tasa o de la "
            "cobertura; `bloqueos` trae las claves. MES_SIN_DIAS_CONTABLES: el "
            "calendario no tiene días contables en el mes.",
        ),
    },
    openapi_extra={"x-roles": ROLES_SEGURO},
)
def seguro_depositos_mes(conn: Db, anio: Anio, mes: Mes) -> Any:
    """Base, prima fija y variable, y depósitos no cubiertos del mes, calculados al
    final de su último día contable, sin escribir nada. Muestra también los asientos
    del mes si ya se registraron."""
    return seguro_depositos.consultar(conn, cierre_mensual.Mes(anio, mes))
