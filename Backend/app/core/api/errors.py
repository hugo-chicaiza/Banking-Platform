"""Formato de errores de F-04 (RFC 7807) y traducción de los THROW de la BD.

Se activa router por router con route_class=ProblemDetailsRoute. Los módulos que no lo
usan siguen con su formato hasta que migren.
"""

import json
import logging
import re
from collections.abc import Callable, Coroutine, Mapping
from http import HTTPStatus
from typing import Any

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.api.middleware import obtener_trace_id
from app.core.api.schemas import DecimalJSON

logger = logging.getLogger(__name__)

_MEDIA_TYPE = "application/problem+json"

# pyodbc cierra cada error con "(número nativo) (función ODBC)":
#   "... no permitido. (52005) (SQLExecDirectW)"
# Solo se lee ese número. El texto puede traer valores de la fila entre paréntesis
# ("The duplicate key value is (51234)") que no deben confundirse con un THROW.
_DB_NUMERO_RE = re.compile(r"\((\d+)\) \(SQL\w+\)")
# Violación de UNIQUE KEY (2627) y de índice único (2601) en SQL Server
_DB_DUPLICADO = frozenset({2627, 2601})
# Tabla de F-04. 52004 no aparece allí, pero lo necesita TAR-01
_DB_ERRORES: dict[int, tuple[int, str, str]] = {
    # Disparadores de 202611201000_cuentas_producto (H-17, D-14, D-15) y de la
    # versión de tarifa de scripts/sql/e112/004 (porcentaje sobre 100)
    57283: (
        422,
        "COMISION_FUERA_DE_NORMA",
        (
            "La comisión está fuera de norma: un servicio básico no se cobra, un cargo "
            "no supera su máximo autorizado y una tarifa porcentual no supera el 100 %."
        ),
    ),
    # Alta de comisiones sin la versión inicial de tarifa (scripts/sql/e112/004)
    57291: (
        503,
        "CONFIGURACION_INCOMPLETA",
        "Falta la versión inicial de la tarifa de comisiones (E1-12).",
    ),
    56327: (
        422,
        "CUENTA_RESERVADA_CIERRE",
        "La cuenta está reservada para el cierre autorizado del ejercicio.",
    ),
    56328: (
        422,
        "NIVEL_CONTABLE_NO_HABILITADO",
        "El nivel de la cuenta no permite imputación contable.",
    ),
    59010: (
        409,
        "SOLICITUD_MOVIMIENTO_INMUTABLE",
        "La solicitud y sus datos no se pueden modificar ni eliminar.",
    ),
    59021: (
        409,
        "EFECTIVO_RESERVADO_BOVEDA",
        "La operación consumiría efectivo reservado para una solicitud de bóveda.",
    ),
    59022: (
        409,
        "CUPO_RESERVADO_BOVEDA",
        "La operación afectaría la capacidad de bóveda reservada para una solicitud.",
    ),
    # Contabilidad responde lo mismo cuando lo detecta en Python (CON-02)
    51016: (
        500,
        "CALENDARIO_SIN_FECHA",
        "El calendario contable no tiene fechas cargadas para este período",
    ),
    52001: (409, "CLIENTE_NO_ACTIVO", "El cliente no está Activo."),
    52002: (409, "CUENTA_NO_ACTIVA", "La cuenta no está Activa."),
    52003: (422, "CUPO_EXCEDE_PRODUCTO", "El cupo excede el del producto."),
    52004: (422, "BIN_INVALIDO", "El BIN no corresponde al subproducto."),
    52005: (
        409,
        "TRANSICION_INVALIDA",
        "El cambio de estado de la tarjeta no está permitido.",
    ),
    52101: (409, "CLIENTE_NO_ACTIVO", "El cliente no está Activo."),
    52102: (409, "CLIENTE_NO_ACTIVO", "El cliente no está Activo."),
    52103: (422, "PRODUCTO_NO_ES_CUENTA", "El subproducto no es válido."),
    52104: (422, "PRODUCTO_NO_ES_CUENTA", "El subproducto no es de una cuenta."),
    52105: (
        422,
        "MONTO_APERTURA_INSUFICIENTE",
        "El monto inicial no cubre el mínimo de apertura.",
    ),
    57001: (409, "REGISTRO_INMUTABLE", "El registro histórico no se puede modificar."),
    # E4-06 (#384): fallo al obtener el bloqueo común de contabilización.
    56106: (
        503,
        "CONTABILIZACION_OCUPADA",
        "No se pudo obtener el bloqueo contable. Vuelve a intentar en unos momentos.",
    ),
    # E4-06 (#384): trg_AsientoContable_DiaCerrado (día CERRADO o EN_CIERRE)
    56110: (409, "DIA_CERRADO", "El día contable está cerrado o en cierre."),
    # CAJ-07: errores del procedimiento de dotaciones.
    51005: (404, "DB_51005", "La jornada no existe."),
    51006: (409, "DB_51006", "La jornada no está ABIERTA."),
    51007: (409, "DB_51007", "Quien autoriza debe ser distinto del cajero."),
    51008: (409, "DB_51008", "La jornada ya tiene dotación INICIAL."),
    51009: (409, "DB_51009", "Falta la dotación INICIAL."),
    51011: (404, "DB_51011", "La bóveda no existe."),
    51012: (409, "DB_51012", "La bóveda no está activa."),
    51013: (409, "DB_51013", "La bóveda es de otra agencia."),
    # CAJ-15: Caja.usp_RegistrarDevolucionCaja
    51104: (404, "DB_51104", "La jornada no existe."),
    51105: (409, "DB_51105", "La jornada está CANCELADA."),
    51106: (409, "DB_51106", "Quien recibe debe ser distinto del cajero."),
    51107: (409, "DB_51107", "El cuadre no pertenece a la jornada."),
    51108: (409, "DB_51108", "La bóveda de destino no es válida."),
    51109: (409, "DB_51109", "La bóveda de destino no está activa."),
    51110: (409, "DB_51110", "La bóveda de destino es de otra agencia."),
    51111: (409, "DB_51111", "El cuadre no tiene conteo físico."),
    51113: (409, "DB_51113", "El cuadre ya tiene devolución."),
    51114: (422, "CLAVE_IDEMPOTENCIA_REQUERIDA", "Se requiere Idempotency-Key."),
    51115: (
        409,
        "CLAVE_IDEMPOTENCIA_REUTILIZADA",
        "La clave ya corresponde a otra devolución.",
    ),
    51116: (409, "CUADRE_YA_EXISTE", "La devolución parcial debe preceder al cuadre."),
    51117: (
        409,
        "EFECTIVO_INSUFICIENTE",
        "El efectivo disponible no cubre la devolución.",
    ),
    51118: (
        409,
        "JORNADA_FUERA_DE_CORTE",
        "La jornada superó su corte. Debe cerrarla.",
    ),
    # CAJ-10: Boveda.usp_RegistrarSeriesBilletes según CAJ_SERIES_DENOMINACIONES.
    51204: (
        422,
        "SERIES_NO_ADMITIDAS_EN_OPERACION",
        "El tipo de operación no admite el registro de series de billetes.",
    ),
    51207: (
        422,
        "SERIE_INVALIDA",
        "Cada serie debe tener entre 1 y 20 caracteres.",
    ),
    51208: (
        422,
        "SERIES_REPETIDAS",
        "Hay series repetidas; no se distinguen mayúsculas de minúsculas.",
    ),
    51209: (
        422,
        "SERIES_NO_COINCIDEN_CON_CANTIDAD",
        "La cantidad de series no es igual a la cantidad de billetes declarada.",
    ),
    51210: (
        422,
        "SERIES_SUPERAN_MONTO",
        "El valor de los billetes con serie supera el monto de la operación.",
    ),
    51211: (
        422,
        "SERIE_YA_REGISTRADA",
        "Alguna de las series ya está registrada en esta operación.",
    ),
    51206: (
        422,
        "DENOMINACION_NO_VALIDA",
        "La denominación debe ser un billete activo del catálogo.",
    ),
    51212: (
        503,
        "CONFIGURACION_INCOMPLETA",
        "La lista de series no corresponde a billetes activos del catálogo.",
    ),
    51213: (
        422,
        "DENOMINACION_SIN_SERIE",
        "La política vigente no exige registrar series de esa denominación.",
    ),
    51214: (
        422,
        "SERIES_SUPERAN_DESGLOSE",
        "Las series superan los billetes de esa denominación en el depósito.",
    ),
}

_ESQUEMA_PROBLEMA: dict[str, Any] = {
    "type": "object",
    "required": ["type", "title", "status", "code", "detail", "traceId"],
    "properties": {
        "type": {"type": "string"},
        "title": {"type": "string"},
        "status": {"type": "integer"},
        "code": {"type": "string"},
        "detail": {"type": "string"},
        "traceId": {"type": "string"},
        "bloqueos": {"type": "array", "items": {"type": "string"}},
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "message": {"type": "string"},
                },
            },
        },
    },
}
# Para que /api/docs muestre el formato real de los errores
RESPUESTAS_ERROR: dict[int | str, dict[str, Any]] = {
    estado: {
        "description": HTTPStatus(estado).phrase,
        "content": {_MEDIA_TYPE: {"schema": _ESQUEMA_PROBLEMA}},
    }
    for estado in (400, 401, 403, 404, 409, 422, 429, 500, 503)
}


# Código del último problema de la petición, para la traza del grupo (trazas.py)
CODIGO_ERROR = "codigo_error"


def respuesta_problema(
    scope: Mapping[str, Any],
    status: int,
    code: str,
    detail: str,
    errors: list[dict[str, str]] | None = None,
    headers: Mapping[str, str] | None = None,
    bloqueos: list[str] | None = None,
    monto_requerido: str | None = None,
) -> JSONResponse:
    estado = scope.get("state")
    if isinstance(estado, dict):
        estado[CODIGO_ERROR] = code
    contenido: dict[str, Any] = {
        "type": "about:blank",
        "title": HTTPStatus(status).phrase,
        "status": status,
        "code": code,
        "detail": detail,
        "traceId": obtener_trace_id(scope),
    }
    if bloqueos is not None:
        contenido["bloqueos"] = bloqueos
    if monto_requerido is not None:
        contenido["montoRequerido"] = monto_requerido
    if errors:
        contenido["errors"] = errors
    return JSONResponse(
        contenido,
        status_code=status,
        media_type=_MEDIA_TYPE,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            **(headers or {}),
        },
    )


def problema(
    status: int,
    code: str,
    message: str,
    *,
    bloqueos: list[str] | None = None,
    monto_requerido: str | None = None,
) -> HTTPException:
    """Error de negocio que ProblemDetailsRoute convierte en ProblemDetails.

    El mensaje lo ve el usuario: que sea fijo, sin ids ni datos de la petición.
    """
    detalle: dict[str, Any] = {"code": code, "message": message}
    if bloqueos is not None:
        detalle["bloqueos"] = bloqueos
    if monto_requerido is not None:
        detalle["montoRequerido"] = monto_requerido
    return HTTPException(status_code=status, detail=detalle)


def traducir_error_bd(
    exc: DBAPIError, *, operacion: str | None = None
) -> HTTPException:
    """Convierte un error de BD en HTTPException.

    Solo se lee exc.orig para sacar el número del THROW: str(exc) trae el SQL y sus
    parámetros, que pueden ser tokens o hashes.
    """
    mensaje_bd = str(exc.orig)
    numeros = [int(n) for n in _DB_NUMERO_RE.findall(mensaje_bd)]

    # CTA-08 publica otro nombre para el mismo THROW; los consumidores existentes
    # conservan CUPO_EXCEDE_PRODUCTO. Las traducciones siguen centralizadas aquí.
    if operacion == "CTA08" and 52003 in numeros:
        return problema(
            422,
            "CUPO_SOBRE_TOPE",
            "El cupo supera el máximo del subproducto en ese canal.",
        )

    duplicado = next((n for n in numeros if n in _DB_DUPLICADO), None)
    if duplicado is not None:
        # El mensaje de SQL Server trae el valor repetido (una cédula, por ejemplo):
        # solo se registra el número
        logger.warning("registro duplicado db_code=%s", duplicado)
        if "'UX_Cliente_EmailPrincipal'" in mensaje_bd:
            return problema(409, "EMAIL_DUPLICADO", "Ese correo ya está registrado.")
        return problema(409, "REGISTRO_DUPLICADO", "El registro ya existe.")

    numero = next((n for n in numeros if 50000 <= n <= 59999), None)
    if numero is not None:
        status, code, mensaje = _DB_ERRORES.get(
            numero,
            (422, f"DB_{numero}", "La operación no cumple una regla de negocio."),
        )
        if status >= 500:
            logger.error("error de BD db_code=%s", numero)
        else:
            logger.warning("error de negocio en BD db_code=%s", numero)
        return problema(status, code, mensaje)
    logger.error("fallo de BD tipo=%s", type(exc.orig).__name__)
    return problema(500, "ERROR_INTERNO", "Error interno del servidor.")


def solo_parametros(*permitidos: str) -> Callable[[Request], None]:
    """Responde 400 si la consulta trae parámetros repetidos o que la ruta no conoce."""

    def verificar(request: Request) -> None:
        nombres = [nombre for nombre, _ in request.query_params.multi_items()]
        if len(nombres) != len(set(nombres)) or not set(nombres) <= set(permitidos):
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "PARAMETRO_INVALIDO",
                    "message": "La consulta tiene parámetros repetidos o desconocidos.",
                },
            )

    return verificar


def _campos_invalidos(exc: RequestValidationError) -> list[dict[str, str]]:
    """Solo campo y motivo. Pydantic también trae el valor recibido en input."""
    campos = []
    for error in exc.errors():
        ubicacion = error.get("loc", ())
        if error.get("type") == "json_invalid":
            campos.append({"field": "body", "message": "JSON mal formado"})
            continue
        ruta = ubicacion[1:] or ubicacion
        campos.append(
            {
                "field": ".".join(str(parte) for parte in ruta),
                "message": str(error.get("msg", "Valor inválido")),
            }
        )
    return campos


def _respuesta_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detalle: Any = exc.detail
    bloqueos = None
    monto_requerido = None
    if isinstance(detalle, dict):
        bloqueos = detalle.get("bloqueos")
        monto_requerido = detalle.get("montoRequerido")
        code = str(detalle.get("code", f"HTTP_{exc.status_code}"))
        mensaje = str(detalle.get("message", HTTPStatus(exc.status_code).phrase))
    else:
        code = f"HTTP_{exc.status_code}"
        mensaje = str(detalle)
    return respuesta_problema(
        request.scope,
        exc.status_code,
        code,
        mensaje,
        headers=exc.headers,
        bloqueos=bloqueos,
        monto_requerido=monto_requerido,
    )


def _constante_json(valor: str) -> None:
    raise json.JSONDecodeError("Constante numérica no admitida", valor, 0)


class _SolicitudJSON(Request):
    async def json(self) -> Any:
        if not hasattr(self, "_json"):
            self._json = json.loads(
                await self.body(),
                parse_float=DecimalJSON,
                parse_constant=_constante_json,
            )
        return self._json


class ProblemDetailsRoute(APIRoute):
    """Devuelve ProblemDetails ante cualquier error en las rutas del router."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def manejar(request: Request) -> Response:
            try:
                respuesta = await original(
                    _SolicitudJSON(request.scope, request.receive)
                )
                ocultos = getattr(request.state, "campos_ocultos", None)
                if (
                    ocultos
                    and respuesta.status_code < 300
                    and respuesta.status_code != 204
                ):
                    from app.modules.seguridad.politicas import campos

                    if not (respuesta.media_type or "").startswith(
                        "application/json"
                    ) or not hasattr(respuesta, "body"):
                        raise problema(
                            403,
                            "CAMPO_RESTRINGIDO",
                            "No se admite este formato para campos protegidos.",
                        )
                    datos = json.loads(bytes(respuesta.body))
                    if campos(datos, ocultos, ocultar=True):
                        respuesta.body = json.dumps(datos, ensure_ascii=False).encode()
                        respuesta.headers["content-length"] = str(len(respuesta.body))
                return respuesta
            except RequestValidationError as exc:
                return respuesta_problema(
                    request.scope,
                    400,
                    "DATOS_INVALIDOS",
                    "La solicitud tiene datos inválidos.",
                    errors=_campos_invalidos(exc),
                )
            except StarletteHTTPException as exc:
                # La línea de la petición no dice por qué se rechazó; esta sí, con el
                # mismo traceId
                detalle: Any = exc.detail
                if isinstance(detalle, dict):
                    logger.info(
                        "operacion rechazada status=%s code=%s",
                        exc.status_code,
                        detalle.get("code"),
                    )
                return _respuesta_http(request, exc)
            except DBAPIError as exc:
                return _respuesta_http(request, traducir_error_bd(exc))
            except SQLAlchemyError as exc:
                logger.error("fallo de BD tipo=%s", type(exc).__name__)
            except Exception as exc:  # noqa: BLE001 - lo que llegue aquí sale como 500 genérico
                logger.error(
                    "error inesperado tipo=%s trace_id=%s",
                    type(exc).__name__,
                    obtener_trace_id(request.scope),
                )
            return respuesta_problema(
                request.scope, 500, "ERROR_INTERNO", "Error interno del servidor."
            )

        return manejar
