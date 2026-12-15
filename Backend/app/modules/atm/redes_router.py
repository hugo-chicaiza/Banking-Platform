"""E10-04 (#507) · Rutas de personal de redes de pago (contador).

Importar y aplicar liquidaciones: CONTADOR, ADMIN y SUPERVISOR. Consultar: además AUDITOR.
Respuestas con Cache-Control: no-store (los montos y referencias no se guardan en cachés).
"""

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from sqlalchemy import Connection
from starlette.concurrency import run_in_threadpool

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    problema,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import Usuario, require_roles
from app.core.security.operador import IdInterno, exigir_id_interno
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.atm import redes
from app.modules.parametros.service import hoy

INT32_MAX = 2147483647
ROLES_ESCRITURA = ("CONTADOR", "ADMIN", "SUPERVISOR")
ROLES_LECTURA = (*ROLES_ESCRITURA, "AUDITOR")


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"


router = APIRouter(
    prefix="/atm/redes",
    tags=["ATM redes"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(_sin_cache)],
)
Db = Annotated[Connection, Depends(cooperativa)]
IdRed = Annotated[int, Path(alias="idRed", gt=0, le=INT32_MAX)]
IdLiquidacion = Annotated[int, Path(alias="idLiquidacion", gt=0, le=INT32_MAX)]
Escritor = Annotated[Usuario, Depends(require_roles(*ROLES_ESCRITURA))]
Lector = Annotated[Usuario, Depends(require_roles(*ROLES_LECTURA))]


class LineaLiquidacion(CamelModel):
    numero_fila: int
    sentido: Literal["C", "P"]
    referencia: str
    monto: str
    fecha: date
    resultado: Literal["Emparejada", "MontoDistinto", "YaLiquidada", "SinPartida"]


class Liquidacion(CamelModel):
    id_liquidacion_red: int
    id_red: int
    codigo_red: str
    nombre_archivo: str
    huella_archivo: str
    id_cuenta_contable_banco: int
    estado: Literal["Importada", "Aplicada"]
    id_asiento_contable: int | None
    fecha_carga: Any
    fecha_aplicada: Any
    cantidad_lineas: int
    emparejadas: int
    diferencias: int
    monto_por_cobrar: str
    monto_por_pagar: str
    neto_banco: str
    lineas: list[LineaLiquidacion]


class Partida(CamelModel):
    id_partida_red: int
    id_red: int
    codigo_red: str
    sentido: Literal["C", "P"]
    referencia: str
    monto: str
    fecha: date
    estado: Literal["Abierta", "Liquidada"]
    id_transaccion: int | None
    id_liquidacion_red: int | None


class AbiertasRed(CamelModel):
    id_red: int
    codigo_red: str
    por_cobrar: str
    por_pagar: str


class PagePartidas(CamelModel):
    items: list[Partida]
    page: int
    page_size: int
    total: int
    abiertas_por_red: list[AbiertasRed]


def _texto(datos: dict[str, Any]) -> dict[str, Any]:
    """Montos como texto con dos decimales (sin pérdida de precisión en JSON)."""
    for clave in ("montoPorCobrar", "montoPorPagar", "netoBanco", "monto"):
        if clave in datos:
            datos[clave] = f"{datos[clave]:.2f}"
    return datos


@router.post(
    "/{idRed}/liquidaciones",
    status_code=201,
    response_model=Liquidacion,
    operation_id="ATMRedLiquidacionImportar",
    dependencies=[Depends(solo_parametros("idCuentaContableBanco"))],
    openapi_extra={"x-roles": list(ROLES_ESCRITURA)},
)
async def importar_liquidacion(
    id_red: IdRed,
    conn: Db,
    request: Request,
    usuario: Escritor,
    id_interno: IdInterno,
    id_cuenta_banco: Annotated[
        int, Query(alias="idCuentaContableBanco", gt=0, le=INT32_MAX)
    ],
    nombre: Annotated[str, Header(alias="X-Nombre-Archivo")] = "",
) -> dict[str, Any]:
    """Cuerpo `text/csv` (máximo 1 MiB, 5000 líneas) con `Sentido,Referencia,Monto,Fecha`.
    Cualquier error de esquema o tipo responde 422 sin guardar nada."""
    actor = exigir_id_interno(id_interno)
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "text/csv"
    ):
        raise redes.archivo_invalido()
    contenido = bytearray()
    async for fragmento in request.stream():
        if len(contenido) + len(fragmento) > redes.MAX_BYTES:
            raise redes.archivo_invalido()
        contenido.extend(fragmento)
    return _texto(
        await run_in_threadpool(
            redes.importar,
            conn,
            usuario,
            ip_cliente(request.scope),
            actor,
            id_red,
            id_cuenta_banco,
            nombre,
            bytes(contenido),
        )
    )


@router.post(
    "/{idRed}/liquidaciones/{idLiquidacion}/aplicar",
    status_code=202,
    response_model=SolicitudAceptada,
    operation_id="ATMRedLiquidacionAplicar",
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": list(ROLES_ESCRITURA)},
)
def aplicar_liquidacion(
    id_red: IdRed,
    id_liquidacion: IdLiquidacion,
    conn: Db,
    request: Request,
    usuario: Escritor,
    actor: aprobaciones.Actual,
    cola: aprobaciones.Cola,
) -> SolicitudAceptada:
    """Siempre con aprobación (CON-RED-LIQUIDAR): responde 202 con la solicitud. El
    asiento RED_LIQUIDACION lo registra el aprobador; aplicar de nuevo responde 409."""
    redes.solicitar_aplicacion(conn, id_red, id_liquidacion)
    id_solicitud = cola.solicitar(
        actor,
        redes.CODIGO_OPERACION,
        Objetivo(redes.TIPO_OBJETIVO, str(id_liquidacion), None),
        {"idLiquidacionRed": id_liquidacion},
        hoy(),
        aprobaciones.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)


@router.get(
    "/{idRed}/liquidaciones/{idLiquidacion}",
    response_model=Liquidacion,
    operation_id="ATMRedLiquidacionDetalle",
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-roles": list(ROLES_LECTURA)},
)
def detalle_liquidacion(
    id_red: IdRed, id_liquidacion: IdLiquidacion, conn: Db, usuario: Lector
) -> dict[str, Any]:
    """Reporte de diferencias: cada línea con su resultado frente a las partidas."""
    with conn.begin():
        datos = redes.detalle(conn, id_liquidacion)
    if datos["idRed"] != id_red:
        raise problema(404, "LIQUIDACION_NO_ENCONTRADA", "La liquidación no existe.")
    return _texto(datos)


@router.get(
    "/partidas",
    response_model=PagePartidas,
    operation_id="ATMRedPartidas",
    dependencies=[
        Depends(solo_parametros("estado", "idRed", "sentido", "page", "pageSize"))
    ],
    openapi_extra={"x-roles": list(ROLES_LECTURA)},
)
def listar_partidas(
    conn: Db,
    usuario: Lector,
    estado: Literal["Abierta", "Liquidada"] | None = None,
    id_red: Annotated[int | None, Query(alias="idRed", gt=0, le=INT32_MAX)] = None,
    sentido: Literal["C", "P"] | None = None,
    page: Annotated[int, Query(ge=1, le=INT32_MAX)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> dict[str, Any]:
    datos = redes.listar_partidas(conn, estado, id_red, sentido, page, page_size)
    for item in datos["items"]:
        _texto(item)
    for fila in datos["abiertasPorRed"]:
        fila["porCobrar"] = f"{fila['porCobrar']:.2f}"
        fila["porPagar"] = f"{fila['porPagar']:.2f}"
    return datos
