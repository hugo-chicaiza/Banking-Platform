"""#455 (E4-02/E4-05) · Rutas para exportar el libro diario y el mayor.

Mismos filtros, roles y alcance de agencia que CON-04 y CON08Mayor, sin paginación ni
orden: el archivo trae todo el rango en orden cronológico.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.csv import PERMISO_EXPORTAR
from app.core.database.db import cooperativa
from app.core.security import exportaciones
from app.core.security.auth import UsuarioActual, require_roles
from app.modules.auth.agencias import agencia_consulta_asientos
from app.modules.contabilidad import exportacion_libros, libros, service
from app.modules.contabilidad import filtros_asientos as filtros
from app.modules.contabilidad.libros_api import ROLES_LIBROS
from app.modules.contabilidad.schemas import INT32_MAX

router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*ROLES_LIBROS))],
)
Db = Annotated[Connection, Depends(cooperativa)]
Formato = Annotated[
    exportacion_libros.Formato, Query(description="csv (UTF-8 con BOM y `;`) o pdf")
]
_EXTRA = {"x-roles": ROLES_LIBROS, "x-permissions": [PERMISO_EXPORTAR]}


def _error(status: int, descripcion: str) -> dict[str, Any]:
    return {**RESPUESTAS_ERROR[status], "description": descripcion}


def _respuestas(archivo: str, error_400: str) -> dict[int | str, dict[str, Any]]:
    return {
        202: exportaciones.PENDIENTE,
        200: {
            "description": archivo,
            "content": {
                "text/csv": {"schema": {"type": "string"}},
                "application/pdf": {"schema": {"type": "string", "format": "binary"}},
            },
        },
        400: _error(400, error_400),
        403: _error(
            403,
            "SIN_PERMISO: el rol no consulta libros o falta el permiso org-exportar. "
            "ACCESO_EXCLUSIVO_MATRIZ: la agencia activa no es la matriz. "
            "AGENCIA_OPERATIVA_REQUERIDA: con alcance parcial, solo la agencia "
            "operativa.",
        ),
        422: _error(
            422,
            "REP_FILAS_MAX_CSV o REP_FILAS_MAX_PDF: hay más filas que el máximo de ese "
            "parámetro.",
        ),
    }


@router.get(
    "/asientos/export",
    operation_id="CON04Exportar",
    response_class=Response,
    dependencies=[Depends(solo_parametros("formato", *filtros.NOMBRES))],
    responses=_respuestas(
        "Libro diario en CSV o PDF",
        "RANGO_REQUERIDO, RANGO_INVALIDO o RANGO_EXCEDIDO: el rango falta, está al "
        f"revés o pasa de {service.MAX_DIAS_ASIENTOS} días. RANGO_MONTO_INVALIDO, "
        "FECHA_INVALIDA, PARAMETRO_INVALIDO o DATOS_INVALIDOS.",
    ),
    openapi_extra=_EXTRA,
)
def exportar_diario(
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    formato: Formato,
    fecha_desde: filtros.FechaDesde = None,
    fecha_hasta: filtros.FechaHasta = None,
    fecha: filtros.Fecha = None,
    origen: filtros.Origen = None,
    id_agencia: filtros.IdAgencia = None,
    estado: filtros.Estado = None,
    id_cuenta_contable: filtros.IdCuentaContable = None,
    numero_asiento: filtros.NumeroAsiento = None,
    id_transaccion: filtros.IdTransaccion = None,
    monto_min: filtros.MontoMin = None,
    monto_max: filtros.MontoMax = None,
    id_usuario: filtros.IdUsuario = None,
) -> Response:
    """#455 · Libro diario: una fila por cada línea de los asientos que cumplen los
    filtros de CON-04. Solo asientos CONTABILIZADO y REVERSADO; queda en la auditoría."""
    return exportacion_libros.diario(
        conn,
        usuario,
        ip_cliente(request.scope),
        formato,
        service.filtros_de_asientos(
            fecha=fecha,
            fecha_desde=fecha_desde,
            fecha_hasta=fecha_hasta,
            origen=origen,
            id_agencia=agencia_consulta_asientos(usuario, id_agencia),
            estado=estado,
            id_cuenta_contable=id_cuenta_contable,
            numero_asiento=numero_asiento,
            id_transaccion=id_transaccion,
            monto_min=monto_min,
            monto_max=monto_max,
            id_usuario=id_usuario,
        ),
    )


@router.get(
    "/cuentas-contables/{idCuentaContable}/mayor/export",
    operation_id="CON08MayorExportar",
    response_class=Response,
    dependencies=[
        Depends(solo_parametros("formato", "fechaDesde", "fechaHasta", "idAgencia"))
    ],
    responses={
        **_respuestas(
            "Libro mayor de la cuenta en CSV o PDF",
            "RANGO_REQUERIDO, RANGO_INVALIDO o RANGO_EXCEDIDO: el rango falta, está al "
            f"revés o pasa de {libros.MAX_DIAS_MAYOR} días. PARAMETRO_INVALIDO o "
            "DATOS_INVALIDOS.",
        ),
        404: _error(404, "CUENTA_NO_ENCONTRADA: la cuenta no existe."),
    },
    openapi_extra=_EXTRA,
)
def exportar_mayor(
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
    id_cuenta: Annotated[int, Path(alias="idCuentaContable", ge=1, le=INT32_MAX)],
    formato: Formato,
    fecha_desde: filtros.FechaDesde = None,
    fecha_hasta: filtros.FechaHasta = None,
    id_agencia: filtros.IdAgencia = None,
) -> Response:
    """#455 · Libro mayor de una cuenta (con sus descendientes si es de grupo), con el
    saldo acumulado por línea. Queda en la auditoría."""
    desde, hasta = libros.validar_rango(fecha_desde, fecha_hasta, libros.MAX_DIAS_MAYOR)
    return exportacion_libros.mayor(
        conn,
        usuario,
        ip_cliente(request.scope),
        formato,
        id_cuenta,
        desde,
        hasta,
        agencia_consulta_asientos(usuario, id_agencia),
    )
