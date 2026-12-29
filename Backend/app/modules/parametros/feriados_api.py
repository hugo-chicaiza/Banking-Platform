"""E1-11 (#368) · Rutas de feriados bajo /api/v1/parametros.

Roles: ADMIN, SUPERVISOR y CONTADOR leen y escriben (los feriados mueven el calendario
contable). Las escrituras exigen además la agencia matriz y el vínculo institucional
(RegistradoPor). Los nacionales son comunes a todas las cooperativas (#865): escribirlos
exige ser también administrador de plataforma. Rutas y nombres de parámetros como en la rama de E1-11 de Elizabeth
Mendoza, para no romper sus ejemplos de contrato.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.core.security.operador import IdInterno, exigir_id_interno
from app.modules.auth.agencias import exigir_matriz
from app.modules.parametros import feriados

ROLES_FERIADOS = ["ADMIN", "SUPERVISOR", "CONTADOR"]

router = APIRouter(
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_roles(*ROLES_FERIADOS))],
)
Db = Annotated[Connection, Depends(cooperativa)]
IdFeriado = Annotated[int, Path(gt=0, le=2147483647)]
_ESCRITURA = [Depends(exigir_matriz), Depends(solo_parametros())]


def _error(status: int, descripcion: str) -> dict[str, Any]:
    return {**RESPUESTAS_ERROR[status], "description": descripcion}


_VALIDACIONES = _error(
    422,
    "CIUDAD_NO_ENCONTRADA: idCiudad no existe. FERIADO_AMBITO_INMUTABLE: un feriado no pasa "
    "de nacional a local ni al revés. "
    "RANGO_INVALIDO: fechaHasta anterior a fechaDesde, o una fecha fuera de los años "
    "1900 a 9999. RANGO_DEMASIADO_LARGO: más de "
    "15 días. TRASLADO_INCOMPLETO: fechaOriginal sin motivoTraslado o al revés. "
    "TRASLADO_INVALIDO: la fecha original cae dentro del descanso. CAMBIO_VACIO: PATCH "
    "sin campos.",
)
_CALENDARIO = _error(
    409,
    "FERIADO_DUPLICADO: se solapa con otro feriado nacional (o de la misma ciudad, si es "
    "local), o repite nombre y fecha inicial. Si un día que cambia no se puede tocar en el calendario: FECHA_EN_CURSO "
    "(no es posterior a la fecha contable vigente), DIA_CERRADO, PERIODO_CERRADO o "
    "FECHA_CON_MOVIMIENTOS. Un día posterior a la fecha contable vigente que aún no "
    "está en el calendario no bloquea; uno igual o anterior es FECHA_EN_CURSO. Un feriado "
    "local no toca el calendario contable: solo responde FECHA_EN_CURSO. Un feriado "
    "nacional se registra en todas las cooperativas o en ninguna. "
    "OTRA_COOPERATIVA_LO_IMPIDE: no cabe en otra; el mensaje empieza con su nombre.",
)
_PLATAFORMA = _error(
    403,
    "SIN_PERMISO: un feriado nacional lo escribe un administrador de plataforma. "
    "ACCESO_EXCLUSIVO_MATRIZ: la agencia no es la matriz.",
)
_SIN_COOPERATIVAS = _error(
    503,
    "COOPERATIVAS_NO_DISPONIBLES: no se pudo leer el registro de cooperativas. "
    "AUTORIZACION_NO_DISPONIBLE: no se pudo comprobar el permiso de plataforma.",
)
_COMUNES: dict[int | str, dict[str, Any]] = {403: _PLATAFORMA, 503: _SIN_COOPERATIVAS}
_NO_EXISTE = _error(404, "FERIADO_NO_ENCONTRADO: el feriado no existe.")


@router.get(
    "/feriados",
    operation_id="PARFeriados",
    response_model=list[feriados.Feriado],
    dependencies=[Depends(solo_parametros("anio"))],
    openapi_extra={"x-roles": ROLES_FERIADOS},
)
def consultar_feriados(
    conn: Db,
    anio: Annotated[int, Query(ge=feriados.ANIO_MINIMO, le=feriados.ANIO_MAXIMO)],
) -> Any:
    """Feriados nacionales y locales cuyo rango toca el año, por fecha."""
    return feriados.listar(conn, anio)


@router.post(
    "/feriados",
    operation_id="PARFeriadoCrear",
    status_code=201,
    response_model=feriados.Feriado,
    dependencies=_ESCRITURA,
    responses={**_COMUNES, 409: _CALENDARIO, 422: _VALIDACIONES},
    openapi_extra={"x-roles": ROLES_FERIADOS},
)
def crear_feriado(
    conn: Db,
    datos: feriados.FeriadoEntrada,
    id_interno: IdInterno,
    usuario: UsuarioActual,
    request: Request,
) -> Any:
    """Registra un feriado. Sin `idCiudad` es nacional: queda en todas las cooperativas y
    marca sus días en el calendario contable de cada una. Con `idCiudad` es local y rige en
    las agencias de esa ciudad."""
    actor = exigir_id_interno(id_interno)
    return feriados.crear(conn, usuario, actor, ip_cliente(request.scope), datos)


@router.patch(
    "/feriados/{id_feriado}",
    operation_id="PARFeriadoEditar",
    response_model=feriados.Feriado,
    dependencies=_ESCRITURA,
    responses={**_COMUNES, 404: _NO_EXISTE, 409: _CALENDARIO, 422: _VALIDACIONES},
    openapi_extra={"x-roles": ROLES_FERIADOS},
)
def editar_feriado(
    conn: Db,
    id_feriado: IdFeriado,
    datos: feriados.FeriadoParche,
    id_interno: IdInterno,
    usuario: UsuarioActual,
    request: Request,
) -> Any:
    """Cambia un feriado; si es nacional, en todas las cooperativas. Si cambian sus fechas,
    mueve el calendario (los días que se quitan y los que se agregan pasan por
    fn_FechaModificable)."""
    exigir_id_interno(id_interno)
    return feriados.editar(conn, usuario, ip_cliente(request.scope), id_feriado, datos)


@router.delete(
    "/feriados/{id_feriado}",
    operation_id="PARFeriadoEliminar",
    status_code=204,
    response_class=Response,
    dependencies=_ESCRITURA,
    responses={**_COMUNES, 404: _NO_EXISTE, 409: _CALENDARIO, 422: _VALIDACIONES},
    openapi_extra={"x-roles": ROLES_FERIADOS},
)
def eliminar_feriado(
    conn: Db,
    id_feriado: IdFeriado,
    id_interno: IdInterno,
    usuario: UsuarioActual,
    request: Request,
) -> Response:
    """Borra un feriado (baja física); si es nacional, en todas las cooperativas, y
    desmarca sus días en el calendario."""
    exigir_id_interno(id_interno)
    feriados.eliminar(conn, usuario, ip_cliente(request.scope), id_feriado)
    return Response(status_code=204)
