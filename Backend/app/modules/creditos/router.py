from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.schemas import ValidarDecimal
from app.core.config.opcionales import si_viene
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_auth, require_roles
from app.modules.creditos import (
    debito_automatico_api,
    firmas,
    refinanciacion_api,
    seguimiento_api,
    service,
    situacion,
)
from app.modules.creditos.buro_api import router as buro_router
from app.modules.creditos.configuracion_api import router as configuracion_router
from app.modules.creditos.desembolso_consulta import (
    router as desembolso_consulta_router,
)
from app.modules.creditos.garantes_api import router as garantes_router
from app.modules.creditos.pagos_api import router as pagos_router
from app.modules.creditos.schemas import (
    CondicionesCredito,
    Simulacion,
    SimulacionRequest,
)
from app.modules.creditos.solicitudes_api import router as solicitudes_router

router = APIRouter(
    tags=["creditos"],
    dependencies=[Depends(require_auth)],
)

Db = Annotated[Connection, Depends(cooperativa)]
IdTipoCredito = Annotated[int, Path(gt=0, le=2147483647)]

# ---------------------------------------------------------------------------
# CR-03 · Simulación de tabla de amortización
# ---------------------------------------------------------------------------
# Roles: ASESOR, ADMIN
_ROLES_SIMULACION = ["ASESOR", "ADMIN"]
_simulacion_router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*_ROLES_SIMULACION))],
)


@_simulacion_router.get(
    "/tipos/{idTipoCredito}/condiciones",
    operation_id="CRE01",
    response_model=CondicionesCredito,
    dependencies=[
        Depends(solo_parametros("monto", "plazoMeses", "idProducto", "idSubProducto"))
    ],
    openapi_extra={"x-roles": _ROLES_SIMULACION},
)
def obtener_condiciones(
    idTipoCredito: IdTipoCredito,
    conn: Db,
    monto: Annotated[
        Annotated[Decimal, ValidarDecimal] | None,
        Query(gt=0, max_digits=18, decimal_places=2),
    ] = None,
    plazo_meses: Annotated[int | None, Query(alias="plazoMeses", gt=0)] = None,
    id_producto: Annotated[
        int | None, Query(alias="idProducto", gt=0, le=2147483647)
    ] = None,
    id_sub_producto: Annotated[
        int | None, Query(alias="idSubProducto", gt=0, le=2147483647)
    ] = None,
) -> CondicionesCredito:
    """CRE-01 · Tasa, plazo máximo, seguros e impuestos vigentes del tipo de crédito.
    Requiere idProducto o idSubProducto: rige la tasa vinculada a ese producto."""
    return service.obtener_condiciones(
        conn,
        idTipoCredito,
        monto,
        plazo_meses,
        id_producto=id_producto,
        id_sub_producto=id_sub_producto,
    )


@_simulacion_router.post(
    "/simulaciones",
    operation_id="CRE02",
    response_model=Simulacion,
    openapi_extra={"x-roles": _ROLES_SIMULACION},
)
def simular(payload: SimulacionRequest, usuario: UsuarioActual, conn: Db) -> Simulacion:
    """CRE-02 · Simula la tabla de amortización (FRANCES o ALEMAN). No guarda nada."""
    return service.simular(conn, payload, agencia=usuario.agencia())


router.include_router(_simulacion_router, prefix="/creditos")
router.include_router(configuracion_router)
router.include_router(situacion.router)
router.include_router(buro_router)
router.include_router(garantes_router)
router.include_router(solicitudes_router)
router.include_router(desembolso_consulta_router)

router.include_router(firmas.router)

router.include_router(firmas.router_validacion)
# Laboratorio: no viene en el artefacto de producción
if demo := si_viene("app.modules.creditos.instrumentos_demo_api"):
    router.include_router(demo.router)
router.include_router(pagos_router)
router.include_router(seguimiento_api.router)
router.include_router(debito_automatico_api.router)
router.include_router(refinanciacion_api.router)
