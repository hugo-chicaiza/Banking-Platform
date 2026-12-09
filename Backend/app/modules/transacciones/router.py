"""TRX-01..TRX-03 · Consulta y reverso supervisado de transacciones."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy import Connection, text

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    problema,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa
from app.core.pdf.respuesta import respuesta_pdf, respuestas_pdf
from app.core.security.auth import Usuario, require_auth, require_permiso, require_roles
from app.core.security.operador import IdInterno, exigir_id_interno
from app.modules.caja.schemas import INT32_MAX, ReversoRequest
from app.modules.creditos import pagos as pagos_credito
from app.modules.parametros.funciones import funcion_pendiente
from app.modules.transacciones import comprobantes, service
from app.modules.transacciones.dependencias import (
    DependenciasOperacion,
    dependencias_operacion,
)
from app.modules.transacciones.schemas import (
    PageTransaccion,
    Transaccion,
    TransaccionDetalle,
)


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
                "idCajero",
                "idJornadaCaja",
                "numeroComprobante",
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
    id_cajero: Annotated[
        int | None, Query(alias="idCajero", gt=0, le=INT32_MAX)
    ] = None,
    id_jornada: Annotated[
        int | None, Query(alias="idJornadaCaja", gt=0, le=INT32_MAX)
    ] = None,
    numero_comprobante: Annotated[
        str | None,
        Query(
            alias="numeroComprobante",
            min_length=1,
            max_length=30,
            pattern=r"^[A-Za-z0-9-]+$",
        ),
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
        id_cajero=id_cajero,
        id_jornada=id_jornada,
        numero_comprobante=numero_comprobante,
    )


# --- TRX-02: detalle de transacción ----------


@router.get(
    "/{idTransaccion}",
    response_model=TransaccionDetalle,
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
) -> TransaccionDetalle:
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


# TRX-03. Roles: SUPERVISOR
@router.post(
    "/{idTransaccion}/reverso",
    response_model=Transaccion,
    status_code=201,
    operation_id="TRX03",
)
def reversar(
    request: Request,
    usuario: Annotated[
        Usuario,
        Depends(require_roles("SUPERVISOR")),
    ],
    id_interno: IdInterno,
    id_transaccion: IdTransaccion,
    datos: ReversoRequest,
    conn: Conexion,
    deps: Annotated[
        DependenciasOperacion,
        Depends(dependencias_operacion),
    ],
) -> Transaccion:
    """Registra el reverso con movimientos y asiento inverso."""
    with funcion_pendiente("FUNCION_TRANSACCION_REVERSO", conn, usuario):
        tipo = conn.execute(
            text(
                "SELECT TipoTransaccion FROM Transacciones.Transaccion "
                "WHERE IdTransaccion=:id"
            ),
            {"id": id_transaccion},
        ).scalar_one_or_none()
        conn.rollback()

        if tipo == pagos_credito.TIPO_PAGO:
            with conn.begin():
                canal_sis = conn.execute(
                    text(
                        "SELECT IdCanal FROM Canal.Canal "
                        "WHERE CodigoCanal='SIS' AND Estado='A'"
                    )
                ).scalar_one_or_none()
                if canal_sis is None:
                    raise problema(
                        409,
                        "CANAL_NO_DISPONIBLE",
                        "El canal SIS no está configurado para reversar pagos.",
                    )
                return pagos_credito.reversar_pago(
                    conn,
                    usuario,
                    exigir_id_interno(id_interno),
                    id_credito=pagos_credito.credito_de_transaccion(
                        conn, id_transaccion
                    ),
                    id_transaccion=id_transaccion,
                    motivo=datos.motivo,
                    ip=ip_cliente(request.scope),
                    canal=int(canal_sis),
                )
        return service.reversar(
            conn,
            usuario,
            id_interno,
            id_transaccion,
            datos.motivo,
            ip_cliente(request.scope),
            deps,
        )
