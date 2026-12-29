"""E7-14 · Órdenes interbancarias salientes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.security import exportaciones
from app.core.security.auth import UsuarioActual, require_auth
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.router import Actual, Cola
from app.modules.interbancarias import (
    archivo_recibido,
    lotes,
    ordenes,
    recepcion,
    resultados,
    transito,
)
from app.modules.interbancarias.contratos import (
    AltaAceptada,
    AltaOrden,
    AsignarTransito,
    CancelacionAceptada,
    CorteLote,
    DevolverTransito,
    EstadoRecibida,
    Institucion,
    Lote,
    LoteRecibido,
    MotivoRechazo,
    OrdenDetalle,
    OrdenResumen,
    RecibidaIndividual,
    RecibidaResumen,
    ResolucionTransitoDetalle,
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
IdRecibida = Annotated[int, Path(alias="idRecibida", gt=0, le=9223372036854775807)]
IdResolucion = Annotated[int, Path(alias="idResolucion", gt=0, le=9223372036854775807)]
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
        202: exportaciones.PENDIENTE,
        200: {
            "description": "Bytes inmutables de TIB-SIM-1",
            "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
            "headers": {
                "X-Export-Trace": {"schema": {"type": "string"}},
                "X-Content-SHA256": {"schema": {"type": "string"}},
            },
        },
    },
)
def archivo_lote(
    request: Request, id_lote: IdLote, usuario: UsuarioActual, actor: Actual, cola: Cola
) -> Response:
    with cola.cooperativa.begin() as conn:
        lote, archivo = lotes.descargar(conn, actor, _agencia(usuario, actor), id_lote)
    marca = exportaciones.controlar(
        usuario,
        ip_cliente(request.scope),
        f"tib-{id_lote}",
        "CSV",
        lote.cantidad,
        lote.sha256,
    )
    if isinstance(marca, Response):
        return marca
    return Response(
        archivo,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="tib-sim-1-{id_lote}.csv"',
            "X-Content-SHA256": lote.sha256,
            "X-Export-Trace": marca or lote.sha256,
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


def _lote_recibido(conn, actor: Actor, agencia: str, id_lote: int) -> LoteRecibido:
    lote, cola = recepcion.detalle(conn, actor, agencia, id_lote)
    tareas = {t["Tipo"]: t for t in cola}
    trabajo = tareas.get("Observar") or tareas.get("Publicar") or {}
    return LoteRecibido(
        id_lote=id_lote,
        estado=lote["Estado"],
        cantidad=lote["Cantidad"],
        monto_total=lote["MontoTotal"],
        sha256=bytes(lote["HashArchivo"]).hex(),
        version_formato=lote["VersionFormato"],
        id_solicitud=lote["IdSolicitudRecepcion"] or trabajo.get("IdSolicitud"),
        estado_aprobacion=trabajo.get("Resultado"),
        estado_recuperacion=trabajo.get("Estado"),
    )


def _presentar(
    cola: Cola, actor: Actor, agencia: str, clave: str, contenido: bytes
) -> LoteRecibido:
    with cola.cooperativa.begin() as conn:
        id_lote = recepcion.presentar(conn, actor, agencia, clave, contenido)
        return _lote_recibido(conn, actor, agencia, id_lote)


def _limite_archivo(cola: Cola, agencia: str) -> int:
    with cola.cooperativa.connect() as conn:
        return archivo_recibido.limites(conn, nucleo.reloj(conn).date(), agencia)[0]


@router.post(
    "/recibidas/lotes",
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["archivo"],
                        "properties": {
                            "archivo": {"type": "string", "format": "binary"}
                        },
                    },
                    "encoding": {"archivo": {"contentType": "text/csv"}},
                }
            },
        }
    },
)
async def recibir_lote(
    request: Request, usuario: UsuarioActual, actor: Actual, cola: Cola, clave: Clave
) -> LoteRecibido:
    agencia = _agencia(usuario, actor)
    recepcion.exigir_preparacion(actor, agencia)
    limite = await run_in_threadpool(_limite_archivo, cola, agencia)
    contenido = await archivo_recibido.recibir(request, limite)
    return await run_in_threadpool(_presentar, cola, actor, agencia, clave, contenido)


@router.post("/recibidas", status_code=202)
def recibir_individual(
    datos: RecibidaIndividual,
    usuario: UsuarioActual,
    actor: Actual,
    cola: Cola,
    clave: Clave,
) -> LoteRecibido:
    contenido = archivo_recibido.generar_individual(
        datos.cuenta_destino, datos.monto, datos.ordenante, datos.referencia
    )
    return _presentar(cola, actor, _agencia(usuario, actor), clave, contenido)


@router.get("/recibidas/lotes/{idLote}")
def lote_recibido(
    id_lote: IdLote, usuario: UsuarioActual, actor: Actual, cola: Cola
) -> LoteRecibido:
    with cola.cooperativa.connect() as conn:
        return _lote_recibido(conn, actor, _agencia(usuario, actor), id_lote)


@router.get("/recibidas")
def listar_recibidas(
    usuario: UsuarioActual,
    actor: Actual,
    cola: Cola,
    id_lote: Annotated[
        int | None, Query(alias="idLote", gt=0, le=9223372036854775807)
    ] = None,
    desde: Annotated[int, Query(alias="desdeId", ge=0, le=9223372036854775807)] = 0,
    estado: EstadoRecibida | None = None,
) -> list[RecibidaResumen]:
    agencia = _agencia(usuario, actor)
    ordenes.exigir(actor, agencia, recepcion.LECTURA)
    with cola.cooperativa.connect() as conn:
        filas = conn.execute(
            text("""
            SELECT TOP (100) IdRecibida AS id_recibida,IdLote AS id_lote,NumeroLinea AS numero_linea,
                   Monto AS monto,Estado AS estado,Validacion AS validacion,Motivo AS motivo
            FROM Transacciones.TransferenciaRecibida
            WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND IdRecibida>:desde
              AND Validacion IS NOT NULL AND (:lote IS NULL OR IdLote=:lote)
              AND (:estado IS NULL OR Estado=:estado)
            ORDER BY IdRecibida
            """),
            {
                "org": actor.organizacion,
                "agencia": agencia,
                "desde": desde,
                "lote": id_lote,
                "estado": estado,
            },
        ).mappings()
        return [RecibidaResumen.model_validate(dict(fila)) for fila in filas]


def _resolucion(
    conn, actor: Actor, agencia: str, id_: int
) -> ResolucionTransitoDetalle:
    fila = transito.buscar_resolucion(conn, actor.organizacion, agencia, id_)
    trabajo = (
        conn.execute(
            text("""
        SELECT TOP(1) Estado,Resultado,IdSolicitud,CodigoError FROM Transacciones.InterbancariaTrabajo
        WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND Correlacion=:corr
          AND Tipo IN ('Observar','Publicar')
        ORDER BY CASE WHEN Tipo='Observar' THEN 0 ELSE 1 END
        """),
            {
                "org": actor.organizacion,
                "agencia": agencia,
                "corr": str(fila["Correlacion"]),
            },
        )
        .mappings()
        .first()
    )
    trabajo = trabajo or {}
    return ResolucionTransitoDetalle(
        id_resolucion=id_,
        id_recibida=fila["IdRecibida"],
        tipo=fila["Tipo"],
        estado=fila["Estado"],
        id_solicitud=fila["IdSolicitud"] or trabajo.get("IdSolicitud"),
        estado_trabajo=trabajo.get("Estado"),
        estado_decision=trabajo.get("Resultado"),
        codigo_error=fila["CodigoError"] or trabajo.get("CodigoError"),
    )


def _preparar_resolucion(
    cola: Cola, actor: Actor, agencia: str, id_: int, clave: str, peticion: dict
) -> ResolucionTransitoDetalle:
    with cola.cooperativa.begin() as conn:
        id_res = transito.preparar(conn, actor, agencia, id_, clave, peticion)
        return _resolucion(conn, actor, agencia, id_res)


@router.post("/recibidas/{idRecibida}/asignacion", status_code=202)
def asignar_recibida(
    id_recibida: IdRecibida,
    datos: AsignarTransito,
    usuario: UsuarioActual,
    actor: Actual,
    cola: Cola,
    clave: Clave,
) -> ResolucionTransitoDetalle:
    return _preparar_resolucion(
        cola,
        actor,
        _agencia(usuario, actor),
        id_recibida,
        clave,
        {"cuenta": datos.id_cuenta_destino, "motivo": None, "referencia": None},
    )


@router.post("/recibidas/{idRecibida}/devolucion", status_code=202)
def devolver_recibida(
    id_recibida: IdRecibida,
    datos: DevolverTransito,
    usuario: UsuarioActual,
    actor: Actual,
    cola: Cola,
    clave: Clave,
) -> ResolucionTransitoDetalle:
    return _preparar_resolucion(
        cola,
        actor,
        _agencia(usuario, actor),
        id_recibida,
        clave,
        datos.model_dump() | {"cuenta": None},
    )


@router.get("/recibidas/resoluciones/{idResolucion}")
def resolucion_recibida(
    id_resolucion: IdResolucion, usuario: UsuarioActual, actor: Actual, cola: Cola
) -> ResolucionTransitoDetalle:
    agencia = _agencia(usuario, actor)
    ordenes.exigir(actor, agencia, recepcion.LECTURA)
    with cola.cooperativa.connect() as conn:
        return _resolucion(conn, actor, agencia, id_resolucion)
