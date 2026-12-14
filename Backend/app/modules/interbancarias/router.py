"""E7-14 · Órdenes interbancarias salientes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Response
from sqlalchemy import text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.security.auth import UsuarioActual, require_auth
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.router import Actual, Cola
from app.modules.interbancarias import lotes, ordenes, resultados
from app.modules.interbancarias.contratos import (
    AltaAceptada,
    AltaOrden,
    CancelacionAceptada,
    CorteLote,
    Institucion,
    Lote,
    MotivoRechazo,
    OrdenDetalle,
    OrdenResumen,
    ResultadoAceptado,
    ResultadoOrden,
)
from app.modules.transacciones import nucleo


def sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/interbancarias",
    tags=["Interbancarias"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[Depends(require_auth), Depends(sin_cache)],
)
IdOrden = Annotated[int, Path(alias="idOrden", gt=0, le=9223372036854775807)]
IdLote = Annotated[int, Path(alias="idLote", gt=0, le=9223372036854775807)]
Clave = Annotated[
    str, Header(alias="Idempotency-Key", pattern=r"^[a-zA-Z0-9_.:-]{1,80}$")
]


def _agencia(usuario: UsuarioActual, actor: Actor) -> str:
    agencia = usuario.agencia()
    if agencia is None or agencia not in actor.agencias:
        raise problema(403, "AGENCIA_NO_AUTORIZADA", "Seleccione una agencia asignada.")
    return agencia


@router.get("/instituciones")
def instituciones(
    usuario: UsuarioActual, actor: Actual, cola: Cola
) -> list[Institucion]:
    ordenes.exigir(actor, _agencia(usuario, actor), ordenes.LECTURA)
    with cola.cooperativa.connect() as conn:
        filas = conn.execute(
            text("""
            SELECT IdInstitucion AS id_institucion,Codigo AS codigo,Nombre AS nombre
            FROM Catalogo.InstitucionFinanciera WHERE Activa=1 ORDER BY Nombre,IdInstitucion
        """)
        ).mappings()
        return [Institucion.model_validate(dict(fila)) for fila in filas]


@router.post("/ordenes", status_code=202)
def crear(
    datos: AltaOrden,
    usuario: UsuarioActual,
    actor: Actual,
    cola: Cola,
    clave: Clave,
) -> AltaAceptada:
    with cola.cooperativa.begin() as conn:
        return ordenes.alta(conn, actor, _agencia(usuario, actor), clave, datos)


@router.get("/ordenes")
def lista(
    usuario: UsuarioActual,
    actor: Actual,
    cola: Cola,
    desde: Annotated[int, Query(alias="desdeId", ge=0, le=9223372036854775807)] = 0,
) -> list[OrdenResumen]:
    with cola.cooperativa.connect() as conn:
        return ordenes.listar(conn, actor, _agencia(usuario, actor), desde)


@router.get("/intenciones/{idIntencion}")
def intencion(
    id_intencion: Annotated[UUID, Path(alias="idIntencion")],
    usuario: UsuarioActual,
    actor: Actual,
    cola: Cola,
) -> AltaAceptada:
    with cola.cooperativa.connect() as conn:
        return ordenes.consultar_intencion(
            conn, actor, _agencia(usuario, actor), id_intencion
        )


@router.get("/ordenes/{idOrden}")
def detalle(
    id_orden: IdOrden, usuario: UsuarioActual, actor: Actual, cola: Cola
) -> OrdenDetalle:
    with cola.cooperativa.connect() as conn:
        return ordenes.detalle(conn, actor, _agencia(usuario, actor), id_orden)


@router.post("/ordenes/{idOrden}/cancelacion", status_code=202)
def cancelar(
    id_orden: IdOrden, usuario: UsuarioActual, actor: Actual, cola: Cola
) -> CancelacionAceptada:
    with cola.cooperativa.begin() as conn:
        return CancelacionAceptada(
            id_orden=id_orden,
            id_trabajo=ordenes.cancelar(
                conn, actor, _agencia(usuario, actor), id_orden
            ),
        )


@router.post("/lotes")
def generar_lote(
    datos: CorteLote, usuario: UsuarioActual, actor: Actual, cola: Cola, clave: Clave
) -> Lote:
    with cola.cooperativa.begin() as conn:
        return lotes.generar(conn, actor, _agencia(usuario, actor), clave, datos.corte)


@router.get(
    "/lotes/{idLote}/archivo",
    response_class=Response,
    responses={
        200: {
            "description": "Bytes inmutables de TIB-SIM-1",
            "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
            "headers": {"X-Content-SHA256": {"schema": {"type": "string"}}},
        }
    },
)
def archivo_lote(
    id_lote: IdLote, usuario: UsuarioActual, actor: Actual, cola: Cola
) -> Response:
    with cola.cooperativa.begin() as conn:
        lote, archivo = lotes.descargar(conn, actor, _agencia(usuario, actor), id_lote)
    return Response(
        archivo,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="tib-sim-1-{id_lote}.csv"',
            "X-Content-SHA256": lote.sha256,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/motivos-rechazo")
def motivos_rechazo(
    usuario: UsuarioActual, actor: Actual, cola: Cola
) -> list[MotivoRechazo]:
    ordenes.exigir(actor, _agencia(usuario, actor), lotes.OPERAR)
    with cola.cooperativa.connect() as conn:
        filas = conn.execute(
            text("""
            SELECT Codigo AS codigo,Descripcion AS descripcion
            FROM Catalogo.InterbancariaMotivoRechazo WHERE Activo=1 ORDER BY Codigo
            """)
        ).mappings()
        return [MotivoRechazo.model_validate(dict(fila)) for fila in filas]


@router.post("/ordenes/{idOrden}/resultado", status_code=202)
def resultado_orden(
    id_orden: IdOrden,
    datos: ResultadoOrden,
    usuario: UsuarioActual,
    actor: Actual,
    cola: Cola,
    clave: Clave,
) -> ResultadoAceptado:
    with cola.cooperativa.begin() as conn:
        return resultados.solicitar(
            conn, actor, _agencia(usuario, actor), id_orden, clave, datos
        )
