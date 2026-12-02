"""E4-02 (#453, #454) · Rutas del libro mayor y del balance de comprobación.

Lectura contable: CONTADOR, AUDITOR, ADMIN y SUPERVISOR, desde la matriz (router de
contabilidad). Con alcance parcial de agencias solo se consulta la agencia operativa
(agencia_consulta_asientos, como CON-04).
"""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy import Connection

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    problema,
    solo_parametros,
)
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.modules.auth.agencias import agencia_consulta_asientos
from app.modules.contabilidad import libros
from app.modules.contabilidad.schemas import (
    INT32_MAX,
    BalanceComprobacion,
    MayorCuenta,
)

ROLES_LIBROS = ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR"]

router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*ROLES_LIBROS))],
)
Db = Annotated[Connection, Depends(cooperativa)]
FechaDesde = Annotated[date | None, Query(alias="fechaDesde")]
FechaHasta = Annotated[date | None, Query(alias="fechaHasta")]
IdAgencia = Annotated[str | None, Query(alias="idAgencia", min_length=3, max_length=3)]


def _error(status: int, descripcion: str) -> dict[str, Any]:
    return {**RESPUESTAS_ERROR[status], "description": descripcion}


def _rango(maximo: int) -> str:
    return (
        "RANGO_REQUERIDO: faltan fechaDesde o fechaHasta. RANGO_INVALIDO: fechaHasta "
        f"anterior a fechaDesde. RANGO_EXCEDIDO: más de {maximo} días."
    )


_AGENCIA = _error(
    403,
    "SIN_PERMISO: el rol no consulta libros. ACCESO_EXCLUSIVO_MATRIZ: la agencia "
    "activa no es la matriz. AGENCIA_OPERATIVA_REQUERIDA: con alcance parcial, solo "
    "la agencia operativa.",
)


@router.get(
    "/cuentas-contables/{idCuentaContable}/mayor",
    operation_id="CON08Mayor",
    response_model=MayorCuenta,
    dependencies=[
        Depends(
            solo_parametros("fechaDesde", "fechaHasta", "idAgencia", "page", "pageSize")
        )
    ],
    responses={
        400: _error(400, _rango(libros.MAX_DIAS_MAYOR)),
        403: _AGENCIA,
        404: _error(404, "CUENTA_NO_ENCONTRADA: la cuenta no existe."),
    },
    openapi_extra={"x-roles": ROLES_LIBROS},
)
def mayor_cuenta(
    conn: Db,
    usuario: UsuarioActual,
    id_cuenta: Annotated[int, Path(alias="idCuentaContable", ge=1, le=INT32_MAX)],
    fecha_desde: FechaDesde = None,
    fecha_hasta: FechaHasta = None,
    id_agencia: IdAgencia = None,
    page: Annotated[int, Query(ge=1, le=INT32_MAX)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 50,
) -> Any:
    """#453 · Libro mayor de una cuenta (con sus descendientes si es de grupo):
    saldo inicial, débitos, créditos, saldo final y las líneas del rango con su
    saldo acumulado. Solo asientos CONTABILIZADO y REVERSADO; máximo 93 días."""
    desde, hasta = libros.validar_rango(fecha_desde, fecha_hasta, libros.MAX_DIAS_MAYOR)
    return libros.mayor(
        conn,
        id_cuenta,
        desde,
        hasta,
        agencia_consulta_asientos(usuario, id_agencia),
        page,
        page_size,
    )


@router.get(
    "/balance-comprobacion",
    operation_id="CON09Balance",
    response_model=BalanceComprobacion,
    dependencies=[
        Depends(solo_parametros("fechaDesde", "fechaHasta", "idAgencia", "nivel"))
    ],
    responses={
        400: _error(
            400,
            _rango(libros.MAX_DIAS_BALANCE)
            + " NIVEL_INVALIDO: el nivel debe ser 1, 2, 4 o 6.",
        ),
        403: _AGENCIA,
    },
    openapi_extra={"x-roles": ROLES_LIBROS},
)
def balance_comprobacion(
    conn: Db,
    usuario: UsuarioActual,
    fecha_desde: FechaDesde = None,
    fecha_hasta: FechaHasta = None,
    id_agencia: IdAgencia = None,
    nivel: Annotated[
        int,
        Query(description="Dígitos del código: 1, 2, 4 o 6 (por defecto 6)"),
    ] = libros.NIVEL_BALANCE_POR_DEFECTO,
) -> Any:
    """#454 · Balance de comprobación por cuenta al nivel pedido, con los totales
    del rango y la ecuación contable. Máximo 366 días."""
    desde, hasta = libros.validar_rango(
        fecha_desde, fecha_hasta, libros.MAX_DIAS_BALANCE
    )
    if nivel not in libros.NIVELES_BALANCE:
        raise problema(400, "NIVEL_INVALIDO", "El nivel debe ser 1, 2, 4 o 6.")
    return libros.balance_comprobacion(
        conn, desde, hasta, agencia_consulta_asientos(usuario, id_agencia), nivel
    )
