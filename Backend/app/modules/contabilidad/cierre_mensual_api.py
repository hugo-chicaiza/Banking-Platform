"""E4-07 (#385) · Rutas del cierre mensual. Roles: CONTADOR, ADMIN y SUPERVISOR.

Se incluye en el router de contabilidad, así que también exige la agencia matriz
(exigir_matriz). El cierre lo aprueba otra persona en /aprobaciones (E0-08,
CON-CIERRE-MENSUAL, permiso con-plantilla-aprobar).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.core.security.operador import IdInterno, exigir_id_interno
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.contabilidad import cierre_mensual
from app.modules.contabilidad.schemas import CierreMensual

ROLES_CIERRE_MENSUAL = sorted(cierre_mensual.ROLES)

router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_roles(*ROLES_CIERRE_MENSUAL)),
        Depends(solo_parametros()),
    ],
)
Db = Annotated[Connection, Depends(cooperativa)]
Anio = Annotated[int, Path(ge=2000, le=2100)]
Mes = Annotated[int, Path(ge=1, le=12)]


def _error(status: int, descripcion: str) -> dict[str, Any]:
    return {**RESPUESTAS_ERROR[status], "description": descripcion}


_NO_ENCONTRADO = {
    404: _error(404, "PERIODO_NO_ENCONTRADO: el mes no está en PeriodoContable.")
}


@router.get(
    "/periodos/{anio}/{mes}/cierre",
    operation_id="CON10CierreMensual",
    response_model=CierreMensual,
    responses={**_NO_ENCONTRADO},
    openapi_extra={"x-roles": ROLES_CIERRE_MENSUAL},
)
def cierre_mensual_consultar(
    conn: Db, anio: Anio, mes: Mes, usuario: UsuarioActual
) -> Any:
    """El estado del mes, el resultado de cada precondición y la solicitud de cierre
    en curso, sin escribir nada. `puedeSolicitar` es falso si el mes ya está cerrado,
    alguna precondición falló o ya hay una solicitud en curso."""
    return cierre_mensual.consultar(
        conn, cierre_mensual.Mes(anio, mes), usuario.id_organizacion
    )


@router.post(
    "/periodos/{anio}/{mes}/cierre",
    operation_id="CON10SolicitarCierre",
    status_code=202,
    response_model=SolicitudAceptada,
    responses={
        202: {
            "model": SolicitudAceptada,
            "description": "Pendiente de aprobación en E0-08 (/aprobaciones).",
        },
        403: _error(
            403,
            "SIN_PERMISO: el rol no es CONTADOR, ADMIN ni SUPERVISOR. "
            "USUARIO_INTERNO_NO_VINCULADO: el usuario no está vinculado (KeyUsuario). "
            "ACCESO_EXCLUSIVO_MATRIZ: la agencia activa no es la matriz. La "
            "aprobación la resuelve otra persona en POST "
            "/aprobaciones/{idSolicitud}/aprobar: quien la pidió recibe 403 "
            "APROBADOR_ES_SOLICITANTE.",
        ),
        **_NO_ENCONTRADO,
        409: _error(
            409,
            "PERIODO_YA_CERRADO: el mes ya está cerrado. PERIODO_ANTERIOR_ABIERTO: "
            "hay un mes anterior abierto (no cuentan los anteriores al primer cierre "
            "diario). PERIODO_CON_PENDIENTES: alguna precondición falló; `bloqueos` "
            "trae una línea por paso (DIAS_SIN_CERRAR, ASIENTOS_SIN_CONTABILIZAR, "
            "ASIENTOS_DESCUADRADOS). SOLICITUD_YA_PENDIENTE: ya hay una solicitud en "
            "curso.",
        ),
    },
    openapi_extra={"x-roles": ROLES_CIERRE_MENSUAL},
)
def cierre_mensual_solicitar(
    conn: Db,
    anio: Anio,
    mes: Mes,
    usuario: UsuarioActual,
    id_interno: IdInterno,
    request: Request,
) -> Any:
    """Pide el cierre del mes; 202 con la solicitud CON-CIERRE-MENSUAL.

    Valida el mes y sus precondiciones; si alguna falla no se crea nada. Al aprobarse,
    vuelve a verificar con el applock de contabilización y cierra el mes con
    usp_CerrarPeriodo (que lo verifica otra vez en la base). Un mes cerrado no se
    reabre.
    """
    from app.modules.aprobaciones import router as aprobaciones

    exigir_id_interno(id_interno)
    return cierre_mensual.solicitar(
        conn,
        cierre_mensual.Mes(anio, mes),
        usuario,
        ip_cliente(request.scope),
        aprobaciones.contexto(request, usuario),
    )
