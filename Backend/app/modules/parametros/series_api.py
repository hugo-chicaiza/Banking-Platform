"""Rutas de series de tasas e índices bajo /api/v1/parametros (PAR-I03, #867).

ADMIN, SUPERVISOR y ASESOR consultan, como el resto de los parámetros. Solo ADMIN, desde
la matriz, crea series y carga valores. Las oficiales son comunes a todas las cooperativas
y exigen además un administrador de plataforma (#865).
"""

from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel, Money
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_roles
from app.modules.aprobaciones.router import Actual
from app.modules.auth.agencias import exigir_matriz
from app.modules.parametros import series
from app.modules.parametros.mantenimiento import nombres
from app.modules.parametros.service import hoy

router = APIRouter(route_class=ProblemDetailsRoute, responses=RESPUESTAS_ERROR)
Db = Annotated[Connection, Depends(cooperativa)]
CodigoSerie = Annotated[str, Path(pattern=r"^[A-Z0-9_]{1,30}$")]
_LECTURA = Depends(require_roles("ADMIN", "SUPERVISOR", "ASESOR"))
_ESCRITURA = [
    Depends(require_roles("ADMIN")),
    Depends(exigir_matriz),
    Depends(solo_parametros()),
]


def _error(status: int, descripcion: str) -> dict[str, Any]:
    return {**RESPUESTAS_ERROR[status], "description": descripcion}


_PLATAFORMA = _error(
    403,
    "SIN_PERMISO: el rol no escribe series, o la serie es oficial y el usuario no es "
    "administrador de plataforma. ACCESO_EXCLUSIVO_MATRIZ: la agencia no es la matriz.",
)


class Serie(CamelModel):
    codigo: str
    nombre: str
    unidad: series.Unidad
    periodicidad: series.Periodicidad
    fuente: str
    # Común a todas las cooperativas
    oficial: bool = False
    ultima_fecha: date | None = None
    ultimo_valor: Money | None = None


class ValorSerie(CamelModel):
    fecha: date
    valor: Money
    revision: int
    # False: otra revisión corrigió este valor
    vigente: bool
    responsable: str
    fecha_creacion: datetime


class PaginaValores(CamelModel):
    items: list[ValorSerie]
    total: int
    page: int
    page_size: int


class ResultadoCarga(CamelModel):
    registrados: int
    corregidos: int
    sin_cambios: int


@router.get(
    "/series-indices",
    operation_id="PARSeries",
    response_model=list[Serie],
    dependencies=[_LECTURA, Depends(solo_parametros())],
)
def listar_series(conn: Db) -> Any:
    """Series de la entidad y oficiales, cada una con su último valor."""
    return series.listar(conn)


@router.post(
    "/series-indices",
    operation_id="PARSerieCrear",
    status_code=201,
    response_model=Serie,
    dependencies=_ESCRITURA,
    responses={
        403: _PLATAFORMA,
        409: _error(
            409,
            "SERIE_DUPLICADA: ya hay una serie con ese código, propia u oficial. "
            "OTRA_COOPERATIVA_LO_IMPIDE: lo usa una propia de otra cooperativa; el mensaje la "
            "nombra.",
        ),
    },
)
def crear_serie(
    datos: series.SerieNueva, conn: Db, usuario: UsuarioActual, request: Request
) -> Any:
    """Crea una serie propia. Con `oficial`, vale para todas las cooperativas."""
    series.crear(conn, usuario, ip_cliente(request.scope), datos)
    return datos.model_dump()


@router.get(
    "/series-indices/{codigo}/valores",
    operation_id="PARSerieValores",
    response_model=PaginaValores,
    dependencies=[
        _LECTURA,
        Depends(solo_parametros("desde", "hasta", "historial", "page", "pageSize")),
    ],
)
def consultar_valores(
    codigo: CodigoSerie,
    conn: Db,
    actor: Actual,
    desde: date | None = None,
    hasta: date | None = None,
    historial: bool = False,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> Any:
    """Del más reciente al más antiguo. Con `historial`, también los valores corregidos."""
    filas, total = series.valores(
        conn,
        codigo,
        desde,
        hasta,
        historial=historial,
        pagina=page,
        tamano=page_size,
    )
    conn.rollback()  # Solo lectura: liberar la base antes de consultar la otra
    responsables = nombres(filas, actor)
    return {
        "items": [
            f
            | {
                "responsable": responsables.get(
                    f["CreadoPor"], "Usuario institucional"
                ),
                "fecha_creacion": f["fecha_creacion"].replace(tzinfo=UTC),
            }
            for f in filas
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post(
    "/series-indices/{codigo}/valores",
    operation_id="PARSerieCargar",
    response_model=ResultadoCarga,
    dependencies=_ESCRITURA,
    responses={
        403: _PLATAFORMA,
        404: _error(404, "SERIE_NO_ENCONTRADA: la serie no existe."),
        409: _error(
            409,
            "VALOR_YA_REGISTRADO: una de las fechas ya tiene otro valor; para corregirlo "
            "se envía `corregir: true`.",
        ),
        422: _error(
            422,
            "FECHA_REPETIDA: dos valores para la misma fecha. FECHA_FUERA_DE_RANGO: antes "
            "de 1900 o después de hoy. INDICE_NO_POSITIVO: un índice en cero o negativo.",
        ),
    },
)
def cargar_valores(
    codigo: CodigoSerie,
    datos: series.CargaValores,
    conn: Db,
    usuario: UsuarioActual,
    request: Request,
) -> Any:
    """Registra todos los valores o ninguno. Un valor igual al vigente no se repite."""
    return series.cargar(conn, usuario, ip_cliente(request.scope), codigo, datos, hoy())
