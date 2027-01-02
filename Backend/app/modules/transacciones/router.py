"""TRX-01..TRX-03 · Consulta y reverso supervisado de transacciones."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy import Connection, text

from app.core.api.errors import (
    RESPUESTAS_ERROR,
    ProblemDetailsRoute,
    problema,
    solo_parametros,
)
from app.core.api.middleware import ip_cliente
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa
from app.core.pdf.respuesta import respuesta_pdf, respuestas_pdf
from app.core.security.auth import Usuario, require_auth, require_permiso, require_roles
from app.core.security.operador import IdInterno, exigir_agencia, exigir_id_interno
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.caja.schemas import INT32_MAX, Texto500
from app.modules.catalogos import motivos_reverso
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.creditos import pagos as pagos_credito
from app.modules.parametros.banderas import requiere_funcion
from app.modules.parametros.funciones import funcion_pendiente
from app.modules.transacciones import (
    comprobante_verificacion,
    comprobantes,
    reversos,
    reversos_vista,
    service,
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
    dependencies=[
        Depends(require_auth),
        Depends(_sin_cache),
        trazar(
            "TRX",
            "Transacciones.Transaccion",
            auditar=frozenset({"/transacciones", "/transacciones/{idTransaccion}"}),
            referenciar_fallos=False,
        ),
    ],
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
    "/motivos-reverso",
    operation_id="TRXMOTIVOSREVERSO",
    openapi_extra={
        "x-roles": ["CAJERO", "SUPERVISOR"],
        "x-permissions": ["trx-reversar"],
    },
)
def consultar_motivos_reverso(
    usuario: Annotated[Usuario, Depends(require_roles("CAJERO", "SUPERVISOR"))],
    conn: Conexion,
) -> list[motivos_reverso.MotivoVigente]:
    if "trx-reversar" not in usuario.permisos:
        raise problema(
            403,
            "SIN_PERMISO",
            "Falta el permiso efectivo para solicitar esta operación.",
        )
    return motivos_reverso.vigentes(conn, ahora_ecuador().date())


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


@router.post(
    "/comprobantes/verificar",
    operation_id="TRXCOMPROBANTEVERIFICAR",
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-permissions": ["trx-comprobante"]},
)
def verificar_comprobante(
    datos: comprobante_verificacion.VerificarComprobante,
    usuario: Annotated[Usuario, Depends(require_permiso("trx-comprobante"))],
    conn: Conexion,
) -> comprobante_verificacion.Verificacion:
    return comprobante_verificacion.verificar(conn, usuario, datos)


@router.post(
    "/{idTransaccion}/comprobante/envio-simulado",
    operation_id="TRXCOMPROBANTEENVIOSIMULADO",
    dependencies=[Depends(solo_parametros())],
    openapi_extra={"x-permissions": ["trx-comprobante"]},
)
def simular_envio_comprobante(
    request: Request,
    usuario: Annotated[Usuario, Depends(require_permiso("trx-comprobante"))],
    id_transaccion: IdTransaccion,
    conn: Conexion,
) -> comprobante_verificacion.EnvioSimulado:
    return comprobante_verificacion.simular_envio(
        conn, usuario, id_transaccion, ip_cliente(request.scope)
    )


# --- TRX-03: reverso de transacciones ----------


class SolicitudReverso(reversos.MotivoReverso):
    """El pago de crédito (E9) conserva su motivo de 500 caracteres; ventanilla, 300."""

    motivo: Texto500


def _como_validacion(error: ValidationError) -> RequestValidationError:
    """Mismo 400 DATOS_INVALIDOS que la validación del cuerpo."""
    return RequestValidationError(
        [{**e, "loc": ("body", *e["loc"])} for e in error.errors()]
    )


@router.post(
    "/{idTransaccion}/reverso",
    # Dos respuestas con modelos distintos: cada una se declara en `responses`.
    response_model=None,
    status_code=202,
    operation_id="TRX03",
    responses={
        201: {
            "model": Transaccion,
            "description": "Pago de crédito (E9): reverso supervisado registrado.",
        },
        202: {
            "model": SolicitudAceptada,
            "description": "Ventanilla (E7-08): solicitud pendiente de aprobación E0-08.",
        },
        409: {
            "description": "YA_REVERSADA, SALDO_INSUFICIENTE_REVERSO, JORNADA_REQUERIDA, SOLICITUD_YA_PENDIENTE o reverso no soportado. Pago de crédito: CANAL_NO_DISPONIBLE o TRANSACCION_YA_REVERSADA."
        },
        503: {
            "description": "INVENTARIO_DENOMINACIONES_PENDIENTE o configuración del circuito no disponible."
        },
    },
)
def reversar(
    request: Request,
    response: Response,
    usuario: Annotated[
        Usuario,
        Depends(require_roles("CAJERO", "SUPERVISOR")),
    ],
    id_interno: IdInterno,
    id_transaccion: IdTransaccion,
    datos: SolicitudReverso,
    conn: Conexion,
) -> SolicitudAceptada | Transaccion:
    """Ventanilla: solicita el reverso para aprobarlo en E0-08. Pago de crédito: E9."""
    tipo = conn.execute(
        text(
            "SELECT TipoTransaccion FROM Transacciones.Transaccion "
            "WHERE IdTransaccion=:id"
        ),
        {"id": id_transaccion},
    ).scalar_one_or_none()
    conn.rollback()
    if tipo == pagos_credito.TIPO_PAGO:
        response.status_code = 201
        return _reversar_pago_credito(
            request, usuario, id_interno, id_transaccion, datos, conn
        )
    return _solicitar_reverso(request, usuario, id_transaccion, datos, conn)


@router.get(
    "/{idTransaccion}/reverso/vista-previa",
    operation_id="TRXREVERSOVISTAPREVIA",
    responses={
        409: {
            "description": "YA_REVERSADA, SALDO_INSUFICIENTE_REVERSO, PERIODO_CONTABLE_NO_ABIERTO, INTERES_YA_PAGADO, SALDO_HISTORICO_INSUFICIENTE o reverso no soportado."
        },
        422: {"description": "FECHA_VALOR_INVALIDA."},
    },
)
def previsualizar_reverso(
    usuario: Annotated[Usuario, Depends(require_roles("CAJERO", "SUPERVISOR"))],
    _parametros: Annotated[None, Depends(solo_parametros("fechaValor"))],
    id_transaccion: IdTransaccion,
    conn: Conexion,
    fecha_valor: Annotated[date | None, Query(alias="fechaValor")] = None,
) -> reversos_vista.VistaPreviaReverso:
    """Saldo, interés y asiento que dejaría el reverso. No registra nada."""
    requiere_funcion("FUNCION_TRANSACCION_REVERSO")(conn, usuario)
    return reversos_vista.consultar(
        conn, id_transaccion, exigir_agencia(usuario), fecha_valor
    )


def _reversar_pago_credito(
    request: Request,
    usuario: Usuario,
    id_interno: int | None,
    id_transaccion: int,
    datos: SolicitudReverso,
    conn: Connection,
) -> Transaccion:
    """Reverso supervisado de E9-09, sin cambios: SUPERVISOR, canal SIS y sin desglose."""
    require_roles("SUPERVISOR")(usuario, request)
    if datos.desglose is not None:
        raise RequestValidationError(
            [
                {
                    "type": "extra_forbidden",
                    "loc": ("body", "desglose"),
                    "msg": "Extra inputs are not permitted",
                    "input": None,
                }
            ]
        )
    if datos.codigo_motivo is not None:
        raise problema(
            400,
            "DATOS_INVALIDOS",
            "El código del motivo aplica al reverso de ventanilla.",
        )
    if datos.fecha_valor is not None:
        raise problema(
            400,
            "DATOS_INVALIDOS",
            "La fecha valor aplica al reverso de ventanilla.",
        )
    with (
        funcion_pendiente("FUNCION_TRANSACCION_REVERSO", conn, usuario),
        conn.begin(),
    ):
        canal_sis = conn.execute(
            text(
                "SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS' AND Estado='A'"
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
            id_credito=pagos_credito.credito_de_transaccion(conn, id_transaccion),
            id_transaccion=id_transaccion,
            motivo=datos.motivo,
            ip=ip_cliente(request.scope),
            canal=int(canal_sis),
        )


def _solicitar_reverso(
    request: Request,
    usuario: Usuario,
    id_transaccion: int,
    datos: SolicitudReverso,
    conn: Connection,
) -> SolicitudAceptada:
    """Solicita el reverso. Otra persona debe aprobarlo en la cola E0-08."""
    from app.modules.aprobaciones import router as aprobaciones

    try:
        motivo = reversos.MotivoReverso.model_validate(datos.model_dump(by_alias=True))
    except ValidationError as error:
        raise _como_validacion(error) from None
    requiere_funcion("FUNCION_TRANSACCION_REVERSO")(conn, usuario)
    reversos.exigir_control_denominaciones(conn)
    actor = aprobaciones.actual(usuario)
    objetivo = Objetivo(reversos.OBJETIVO, str(id_transaccion), exigir_agencia(usuario))
    propuesta = reversos.PropuestaReverso(
        motivo=motivo.motivo,
        codigo_motivo=motivo.codigo_motivo,
        desglose=motivo.desglose,
        fecha_valor=motivo.fecha_valor,
        id_solicitante=actor.id_interno,
        organizacion=actor.organizacion,
        ip=ip_cliente(request.scope) or "",
    )
    contenido = propuesta.model_dump(mode="json", by_alias=True)
    for opcional in ("codigoMotivo", "fechaValor", "ajustesInteres"):
        if contenido[opcional] is None:
            del contenido[opcional]
    id_solicitud = aprobaciones.servicio().solicitar(
        actor,
        reversos.CODIGO,
        objetivo,
        contenido,
        ahora_ecuador().date(),
        aprobaciones.contexto(request, usuario),
        conexion_objetivo=conn,
    )
    return SolicitudAceptada(id_solicitud=id_solicitud)
