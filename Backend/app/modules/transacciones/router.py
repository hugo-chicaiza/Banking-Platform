"""TRX-01..TRX-03 · Consulta y reverso supervisado de transacciones."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, solo_parametros
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.pdf.respuesta import respuesta_pdf, respuestas_pdf
from app.core.security.auth import Usuario, require_auth, require_permiso, require_roles
from app.core.security.operador import exigir_agencia
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.caja.schemas import INT32_MAX
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.parametros.banderas import requiere_funcion
from app.modules.transacciones import comprobantes, reversos, service
from app.modules.transacciones.schemas import PageTransaccion, Transaccion


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"


router = APIRouter(
    prefix="/transacciones",
    tags=["Transacciones"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    # Igual que el resto de routers: sin usuario registrado y Activo en
    # Organizacion.Usuarios (KeyUsuario), 403 antes de consultar transacciones.
    dependencies=[Depends(require_auth), Depends(_sin_cache)],
)

Conexion = Annotated[Connection, Depends(cooperativa)]

IdTransaccion = Annotated[
    int,
    Path(alias="idTransaccion", gt=0, le=9_223_372_036_854_775_807),
]


# TRX-01. Roles: SUPERVISOR (su agencia), AUDITOR, CONTADOR, ADMIN
@router.get("", response_model=PageTransaccion, operation_id="TRX01")
def listar_transacciones(
    usuario: Annotated[
        Usuario,
        Depends(require_roles("SUPERVISOR", "AUDITOR", "CONTADOR", "ADMIN")),
    ],
    _parametros: Annotated[
        None,
        Depends(
            solo_parametros(
                "idCuenta",
                "tipoTransaccion",
                "estado",
                "idCanal",
                "idAgencia",
                "desde",
                "hasta",
                "page",
                "pageSize",
                "sort",
            )
        ),
    ],
    conn: Conexion,
    desde: date,
    hasta: date,
    id_cuenta: Annotated[
        int | None, Query(alias="idCuenta", gt=0, le=INT32_MAX)
    ] = None,
    tipo_transaccion: Annotated[
        str | None, Query(alias="tipoTransaccion", min_length=1, max_length=30)
    ] = None,
    estado: Annotated[str | None, Query(min_length=1, max_length=12)] = None,
    id_canal: Annotated[int | None, Query(alias="idCanal", gt=0, le=INT32_MAX)] = None,
    id_agencia: Annotated[
        str | None,
        Query(alias="idAgencia", min_length=3, max_length=3, pattern=r"^\d{3}$"),
    ] = None,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    sort: Annotated[str | None, Query(max_length=40)] = None,
) -> PageTransaccion:
    return service.listar_transacciones(
        conn,
        usuario,
        id_cuenta,
        tipo_transaccion,
        estado,
        id_canal,
        id_agencia,
        desde,
        hasta,
        page,
        page_size,
        sort,
    )


# --- TRX-02: detalle de transacción ----------


@router.get(
    "/{idTransaccion}",
    response_model=Transaccion,
    operation_id="TRX02",
)
def obtener_transaccion(
    usuario: Annotated[
        Usuario,
        Depends(require_roles("SUPERVISOR", "AUDITOR", "CONTADOR", "ADMIN")),
    ],
    _parametros: Annotated[None, Depends(solo_parametros())],
    id_transaccion: IdTransaccion,
    conn: Conexion,
) -> Transaccion:
    return service.obtener_transaccion(
        conn,
        usuario,
        id_transaccion,
    )


@router.get(
    "/{idTransaccion}/comprobante",
    operation_id="TRXCOMPROBANTE",
    response_class=Response,
    responses=respuestas_pdf("Comprobante de ventanilla en PDF"),
)
def imprimir_comprobante(
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("trx-comprobante"))],
    _parametros: Annotated[None, Depends(solo_parametros())],
    id_transaccion: IdTransaccion,
    conn: Conexion,
) -> Response:
    contenido = comprobantes.imprimir(
        conn, usuario, id_transaccion, ip_cliente(request.scope)
    )
    return respuesta_pdf(contenido, f"comprobante-{id_transaccion}")


# --- TRX-03: reverso de transacciones ----------


@router.post(
    "/{idTransaccion}/reverso",
    response_model=SolicitudAceptada,
    status_code=202,
    operation_id="TRX03",
    responses={
        409: {
            "description": "YA_REVERSADA, SALDO_INSUFICIENTE_REVERSO, JORNADA_REQUERIDA, SOLICITUD_YA_PENDIENTE o reverso no soportado."
        },
        503: {
            "description": "INVENTARIO_DENOMINACIONES_PENDIENTE o configuración del circuito no disponible."
        },
    },
)
def reversar(
    request: Request,
    usuario: Annotated[
        Usuario,
        Depends(require_roles("CAJERO", "SUPERVISOR")),
    ],
    id_transaccion: IdTransaccion,
    datos: reversos.MotivoReverso,
    conn: Conexion,
) -> SolicitudAceptada:
    """Solicita el reverso. Otra persona debe aprobarlo en la cola E0-08."""
    from app.modules.aprobaciones import router as aprobaciones

    requiere_funcion("FUNCION_TRANSACCION_REVERSO")(conn, usuario)
    reversos.exigir_control_denominaciones(conn)
    actor = aprobaciones.actual(usuario)
    objetivo = Objetivo(reversos.OBJETIVO, str(id_transaccion), exigir_agencia(usuario))
    propuesta = reversos.PropuestaReverso(
        motivo=datos.motivo,
        desglose=datos.desglose,
        id_solicitante=actor.id_interno,
        organizacion=actor.organizacion,
        ip=ip_cliente(request.scope) or "",
    )
    id_solicitud = aprobaciones.servicio().solicitar(
        actor,
        reversos.CODIGO,
        objetivo,
        propuesta.model_dump(mode="json", by_alias=True),
        ahora_ecuador().date(),
        aprobaciones.contexto(request, usuario),
        conexion_objetivo=conn,
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)
