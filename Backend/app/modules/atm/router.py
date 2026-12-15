"""ATM-01/09: autenticación y logout de sesiones ATM independientes de WorkOS."""

import asyncio
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.database.db import cooperativa, get_engine
from app.modules.atm import (
    auditoria,
    cambio_pin_service,
    movimientos,
    retiros_nucleo,
    reversos_nucleo,
    saldo_service,
    service,
    session,
    transferencias_nucleo,
)
from app.modules.atm.movimientos import AtmMovimiento
from app.modules.atm.retiros_nucleo import ComprobanteRetiro
from app.modules.atm.reversos_nucleo import ComprobanteReverso
from app.modules.atm.schemas import (
    ATMAuthRequest,
    ATMAuthResponse,
    AtmCambioPinRequest,
    AtmRetiroRequest,
    AtmReversoRequest,
    AtmSaldoRequest,
    AtmSaldoResponse,
    AtmTransferenciaRequest,
)
from app.modules.atm.terminal_auth import (
    TerminalAutenticado,
    require_terminal,
    revalidar_terminal,
)

_MAX_BODY_AUTH = 2048


class RutaATM(ProblemDetailsRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def manejar(request: Request):
            respuesta = await original(request)
            respuesta.headers["Cache-Control"] = "no-store"
            respuesta.headers["X-Content-Type-Options"] = "nosniff"
            return respuesta

        return manejar


router = APIRouter(
    prefix="/atm",
    tags=["ATM"],
    route_class=RutaATM,
    responses=RESPUESTAS_ERROR,
)


def _objeto_sin_duplicados(pares: list[tuple[str, Any]]) -> dict[str, Any]:
    datos: dict[str, Any] = {}
    for clave, valor in pares:
        if clave in datos:
            raise ValueError("JSON inválido")
        datos[clave] = valor
    return datos


async def _leer_cuerpo_operacion_atm(request: Request) -> bytearray:
    """Controles comunes, despues de autenticar y antes de parsear datos sensibles."""
    if request.query_params:
        raise problema(400, "DATOS_INVALIDOS", "La solicitud no admite parámetros.")
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        raise problema(415, "TIPO_CONTENIDO_INVALIDO", "Se requiere application/json.")
    cuerpo = bytearray()
    async for fragmento in request.stream():
        if len(cuerpo) + len(fragmento) > _MAX_BODY_AUTH:
            raise problema(
                413, "SOLICITUD_DEMASIADO_GRANDE", "La solicitud es demasiado grande."
            )
        cuerpo.extend(fragmento)
    return cuerpo


async def leer_auth_atm(request: Request) -> ATMAuthRequest:
    """No expone valores sensibles de errores JSON o Pydantic ni registra el body."""
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != (
        "application/json"
    ):
        raise problema(415, "TIPO_CONTENIDO_INVALIDO", "Se requiere application/json.")
    if request.query_params:
        raise problema(400, "DATOS_INVALIDOS", "La solicitud tiene datos inválidos.")

    cuerpo = bytearray()
    async for fragmento in request.stream():
        if len(cuerpo) + len(fragmento) > _MAX_BODY_AUTH:
            raise problema(
                413, "SOLICITUD_DEMASIADO_GRANDE", "La solicitud es demasiado grande."
            )
        cuerpo.extend(fragmento)
    try:
        datos = json.loads(cuerpo, object_pairs_hook=_objeto_sin_duplicados)
        return ATMAuthRequest.model_validate(datos)
    except (ValueError, ValidationError):
        raise problema(
            400, "DATOS_INVALIDOS", "La solicitud tiene datos inválidos."
        ) from None


@dataclass(frozen=True)
class SolicitudAutenticada:
    terminal: TerminalAutenticado
    entrada: ATMAuthRequest


async def leer_solicitud_autenticada(
    request: Request,
    terminal: Annotated[TerminalAutenticado, Depends(require_terminal)],
) -> SolicitudAutenticada:
    # El cuerpo sensible solo se lee después de validar HTTPS y la credencial.
    entrada = await leer_auth_atm(request)
    if entrada.codigo_atm != terminal.codigo_atm:
        raise problema(
            401, "TERMINAL_NO_AUTORIZADO", "No se pudo autenticar el terminal."
        )
    return SolicitudAutenticada(terminal, entrada)


@router.post(
    "/auth",
    response_model=ATMAuthResponse,
    operation_id="ATM01",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": ATMAuthRequest.model_json_schema()}
            },
        }
    },
)
def autenticar_atm(
    request: Request,
    solicitud: Annotated[SolicitudAutenticada, Depends(leer_solicitud_autenticada)],
) -> ATMAuthResponse:
    # FastAPI ejecuta este handler síncrono en un worker. Cada conexión SQL se
    # crea y usa en ese mismo hilo; no se bloquea el bucle ASGI con SQL/HSM/RSA.
    emisor = session.preparar_emisor_atm()
    revalidar_terminal(solicitud.terminal)
    ip = ip_cliente(request.scope)
    with get_engine("cooperativa").connect() as conn:
        try:
            acceso = asyncio.run(
                service.validar_acceso_atm(
                    conn,
                    solicitud.entrada,
                    usuario_bloqueo=solicitud.terminal.audit_user_id,
                    ip=ip,
                )
            )
        except HTTPException as exc:
            auditoria.auth_fallida(solicitud.terminal, exc, ip)
            raise
    revalidar_terminal(solicitud.terminal)
    return emisor.emitir(acceso)


async def leer_logout_atm(
    request: Request,
    sesion: Annotated[session.SesionATM, Depends(session.autenticar_sesion_atm)],
) -> session.SesionATM:
    if request.query_params:
        raise problema(
            400, "DATOS_INVALIDOS", "La solicitud no admite parámetros ni cuerpo."
        )
    async for fragmento in request.stream():
        if fragmento:
            raise problema(
                400, "DATOS_INVALIDOS", "La solicitud no admite parámetros ni cuerpo."
            )
    return sesion


@router.post(
    "/logout",
    status_code=204,
    response_class=Response,
    operation_id="ATM09",
    responses={
        503: {
            "description": "No se pudo comprobar o revocar la sesión ATM.",
            "content": RESPUESTAS_ERROR[500]["content"],
        }
    },
)
def cerrar_sesion_atm(
    sesion: Annotated[session.SesionATM, Depends(leer_logout_atm)],
) -> Response:
    # Un JWT ya revocado sigue siendo válido para repetir logout mientras no venza.
    session.revocar_sesion_atm(sesion)
    return Response(status_code=204)


@router.post(
    "/consulta-saldo",
    response_model=AtmSaldoResponse,
    operation_id="ATM02",
    # Tupla para reemplazar (no concatenar) las alternativas generadas por FastAPI.
    # Un único objeto expresa AND: sesión y credencial del terminal.
    openapi_extra={"security": ({"SesionATM": [], "APIKeyHeader": []},)},
    responses={
        503: {
            "description": "No se pudo confirmar la consulta de saldo.",
            "content": RESPUESTAS_ERROR[500]["content"],
        }
    },
)
def consultar_saldo_atm(
    request: Request,
    sesion: Annotated[session.SesionATM, Depends(session.require_sesion_operativa)],
    terminal: Annotated[TerminalAutenticado, Depends(require_terminal)],
    entrada: AtmSaldoRequest,
) -> AtmSaldoResponse:
    if request.query_params:
        raise problema(400, "DATOS_INVALIDOS", "La solicitud no admite parámetros.")
    try:
        with get_engine("cooperativa").connect() as conn:
            return saldo_service.consultar_saldo(
                conn,
                sesion,
                terminal,
                entrada,
                ip_cliente(request.scope),
            )
    except SQLAlchemyError:
        raise saldo_service._no_disponible() from None


@router.get(
    "/movimientos",
    response_model=list[AtmMovimiento],
    response_model_by_alias=True,
    operation_id="ATM07",
    openapi_extra={"security": ({"SesionATM": [], "APIKeyHeader": []},)},
    description="ATM-07: últimos movimientos (máx. 10) de una cuenta de la sesión.",
)
def movimientos_atm(
    request: Request,
    sesion: Annotated[session.SesionATM, Depends(session.require_sesion_operativa)],
    terminal: Annotated[TerminalAutenticado, Depends(require_terminal)],
    conn: Annotated[Connection, Depends(cooperativa)],
    id_cuenta: Annotated[int, Query(alias="idCuenta", gt=0, le=2147483647)],
    limite: Annotated[int, Query(ge=1, le=10)] = 10,
) -> list[AtmMovimiento]:
    if set(request.query_params) - {"idCuenta", "limite"}:
        raise problema(
            400, "DATOS_INVALIDOS", "La solicitud tiene parámetros no admitidos."
        )
    revalidar_terminal(terminal)
    with conn.begin():
        service.validar_terminal(conn, terminal.codigo_atm)
        return movimientos.ultimos(conn, sesion, id_cuenta, limite)


@dataclass(frozen=True, repr=False)
class CambioPinAutenticado:
    sesion: session.SesionATM
    terminal: TerminalAutenticado
    entrada: AtmCambioPinRequest


async def leer_cambio_pin_atm(
    request: Request,
    sesion: Annotated[session.SesionATM, Depends(session.require_sesion_atm)],
    terminal: Annotated[TerminalAutenticado, Depends(require_terminal)],
) -> CambioPinAutenticado:
    # Validar sesión y credencial antes de consumir el cuerpo sensible.
    cuerpo = await _leer_cuerpo_operacion_atm(request)
    try:
        entrada = AtmCambioPinRequest.model_validate(
            json.loads(cuerpo, object_pairs_hook=_objeto_sin_duplicados)
        )
    except ValidationError as exc:
        bloque_invalido = any(
            error["type"] == "value_error"
            and error["loc"]
            in (("encryptedPinBlockActual",), ("encryptedPinBlockNuevo",))
            for error in exc.errors(
                include_input=False, include_context=False, include_url=False
            )
        )
        raise problema(
            422,
            "PIN_BLOCK_INVALIDO" if bloque_invalido else "DATOS_INVALIDOS",
            "El PIN Block no es válido."
            if bloque_invalido
            else "La solicitud tiene datos inválidos.",
        ) from None
    except ValueError:
        raise problema(
            422, "DATOS_INVALIDOS", "La solicitud tiene datos inválidos."
        ) from None
    return CambioPinAutenticado(sesion, terminal, entrada)


@router.post(
    "/cambio-pin",
    status_code=204,
    response_class=Response,
    operation_id="ATM06",
    openapi_extra={
        "security": ({"SesionATM": [], "APIKeyHeader": []},),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": AtmCambioPinRequest.model_json_schema()}
            },
        },
    },
    responses={
        503: {
            "description": "Cambio no confirmado; requiere reconciliación.",
            "content": RESPUESTAS_ERROR[500]["content"],
        }
    },
)
def cambiar_pin_atm(
    request: Request,
    solicitud: Annotated[CambioPinAutenticado, Depends(leer_cambio_pin_atm)],
) -> Response:
    ip = ip_cliente(request.scope)
    try:
        cambio_pin_service.cambiar_pin(
            solicitud.sesion, solicitud.terminal, solicitud.entrada, ip
        )
    except HTTPException as exc:
        auditoria.cambio_pin(solicitud.terminal, ip, exc)
        raise
    auditoria.cambio_pin(solicitud.terminal, ip)
    return Response(status_code=204)


@dataclass(frozen=True, repr=False)
class TransferenciaAutenticada:
    sesion: session.SesionATM
    terminal: TerminalAutenticado
    entrada: AtmTransferenciaRequest


async def leer_transferencia_atm(
    request: Request,
    sesion: Annotated[session.SesionATM, Depends(session.require_sesion_operativa)],
    terminal: Annotated[TerminalAutenticado, Depends(require_terminal)],
) -> TransferenciaAutenticada:
    cuerpo = await _leer_cuerpo_operacion_atm(request)
    try:
        # Evitar convertir primero a float y perder centavos en importes grandes.
        entrada = AtmTransferenciaRequest.model_validate(
            json.loads(
                cuerpo, parse_float=Decimal, object_pairs_hook=_objeto_sin_duplicados
            )
        )
    except (ValueError, ValidationError):
        raise problema(
            400, "DATOS_INVALIDOS", "La solicitud tiene datos inválidos."
        ) from None
    return TransferenciaAutenticada(sesion, terminal, entrada)


@router.post(
    "/transferencias",
    status_code=201,
    response_model=ComprobanteRetiro,
    response_model_by_alias=False,
    operation_id="ATM05",
    description=(
        "ATM-05: transferencia entre cuentas del mismo propietario por el núcleo de "
        "operaciones. Un reintento con el mismo registroUnico devuelve el comprobante "
        "original con 200 e Idempotent-Replay: true. Cerrada (404) mientras "
        "FUNCION_ATM_TRANSFERENCIA no esté habilitada."
    ),
    openapi_extra={
        "security": ({"SesionATM": [], "APIKeyHeader": []},),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": AtmTransferenciaRequest.model_json_schema()
                }
            },
        },
    },
    responses={
        200: {"description": "Reintento: comprobante original."},
        409: RESPUESTAS_ERROR[409],
        422: RESPUESTAS_ERROR[422],
    },
)
def transferir_atm(
    request: Request,
    solicitud: Annotated[TransferenciaAutenticada, Depends(leer_transferencia_atm)],
    conn: Annotated[Connection, Depends(cooperativa)],
) -> Response:
    comprobante, repeticion = transferencias_nucleo.ejecutar_transferencia(
        conn,
        solicitud.sesion,
        solicitud.terminal,
        solicitud.entrada,
        ip_cliente(request.scope),
    )
    return JSONResponse(
        content=jsonable_encoder(comprobante, by_alias=True),
        status_code=200 if repeticion else 201,
        headers={"Idempotent-Replay": "true"} if repeticion else None,
    )


@dataclass(frozen=True, repr=False)
class ReversoAutenticado:
    sesion: session.SesionATM
    terminal: TerminalAutenticado
    entrada: AtmReversoRequest


async def leer_reverso_atm(
    request: Request,
    sesion: Annotated[session.SesionATM, Depends(session.require_sesion_operativa)],
    terminal: Annotated[TerminalAutenticado, Depends(require_terminal)],
) -> ReversoAutenticado:
    cuerpo = await _leer_cuerpo_operacion_atm(request)
    try:
        entrada = AtmReversoRequest.model_validate(
            json.loads(cuerpo, object_pairs_hook=_objeto_sin_duplicados)
        )
    except (ValueError, ValidationError):
        raise problema(
            400, "DATOS_INVALIDOS", "La solicitud tiene datos inválidos."
        ) from None
    return ReversoAutenticado(sesion, terminal, entrada)


@router.post(
    "/reversos",
    status_code=201,
    response_model=ComprobanteReverso,
    response_model_by_alias=False,
    operation_id="ATM08",
    description=(
        "ATM-08: reverso iniciado por el terminal sobre un retiro propio. Idempotente por "
        "la transacción original: repetirlo devuelve el mismo comprobante con 200 e "
        "Idempotent-Replay: true. Cerrado (404) mientras FUNCION_ATM_REVERSO no esté habilitada."
    ),
    openapi_extra={
        "security": ({"SesionATM": [], "APIKeyHeader": []},),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": AtmReversoRequest.model_json_schema()}
            },
        },
    },
    responses={
        200: {"description": "Reintento: comprobante del reverso original."},
        409: RESPUESTAS_ERROR[409],
    },
)
def reversar_atm(
    request: Request,
    solicitud: Annotated[ReversoAutenticado, Depends(leer_reverso_atm)],
    conn: Annotated[Connection, Depends(cooperativa)],
) -> Response:
    comprobante, repeticion = reversos_nucleo.reversar_retiro(
        conn,
        solicitud.sesion,
        solicitud.terminal,
        solicitud.entrada,
        ip_cliente(request.scope),
    )
    return JSONResponse(
        content=jsonable_encoder(comprobante, by_alias=True),
        status_code=200 if repeticion else 201,
        headers={"Idempotent-Replay": "true"} if repeticion else None,
    )


@dataclass(frozen=True, repr=False)
class RetiroAutenticado:
    sesion: session.SesionATM
    terminal: TerminalAutenticado
    entrada: AtmRetiroRequest


async def leer_retiro_atm(
    request: Request,
    sesion: Annotated[session.SesionATM, Depends(session.require_sesion_operativa)],
    terminal: Annotated[TerminalAutenticado, Depends(require_terminal)],
) -> RetiroAutenticado:
    cuerpo = await _leer_cuerpo_operacion_atm(request)
    try:
        entrada = AtmRetiroRequest.model_validate(
            json.loads(
                cuerpo, parse_float=Decimal, object_pairs_hook=_objeto_sin_duplicados
            )
        )
    except (ValueError, ValidationError):
        raise problema(
            400, "DATOS_INVALIDOS", "La solicitud tiene datos inválidos."
        ) from None
    return RetiroAutenticado(sesion, terminal, entrada)


@router.post(
    "/retiros",
    status_code=201,
    response_model=ComprobanteRetiro,
    response_model_by_alias=False,
    operation_id="ATM03",
    description=(
        "ATM-03: retiro por el núcleo de operaciones. Un reintento con el mismo "
        "registroUnico devuelve el comprobante original con 200 e Idempotent-Replay: true. "
        "Permanece cerrado (404) mientras FUNCION_ATM_RETIRO no esté habilitada."
    ),
    openapi_extra={
        "security": ({"SesionATM": [], "APIKeyHeader": []},),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": AtmRetiroRequest.model_json_schema()}
            },
        },
    },
    responses={
        200: {"description": "Reintento: comprobante original."},
        409: RESPUESTAS_ERROR[409],
        422: RESPUESTAS_ERROR[422],
    },
)
def retirar_atm(
    request: Request,
    solicitud: Annotated[RetiroAutenticado, Depends(leer_retiro_atm)],
    conn: Annotated[Connection, Depends(cooperativa)],
) -> Response:
    comprobante, repeticion = retiros_nucleo.ejecutar_retiro(
        conn,
        solicitud.sesion,
        solicitud.terminal,
        solicitud.entrada,
        ip_cliente(request.scope),
    )
    return JSONResponse(
        content=jsonable_encoder(comprobante, by_alias=True),
        status_code=200 if repeticion else 201,
        headers={"Idempotent-Replay": "true"} if repeticion else None,
    )
