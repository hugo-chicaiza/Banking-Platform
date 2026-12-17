"""Apoyo del simulador de ATM del panel: arma el PIN Block con el HSM simulado.

Solo en development. El navegador no puede cifrar el PIN Block ISO-4 sin la clave del
simulador, así que el personal con atm-operar lo pide aquí. El PIN y el PAN no se
guardan ni se registran, y la respuesta no se cachea.
"""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from pydantic import ConfigDict, Field, SecretStr
from sqlalchemy.engine import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.schemas import CamelModel
from app.core.config.settings import get_settings
from app.core.database.db import seguridad
from app.core.security.auth import Usuario, require_permiso
from app.core.security.hsm import ErrorHsm, obtener_hsm
from app.modules.tarjetas.service import pan_de_prueba

router = APIRouter(
    prefix="/atm/simulador",
    tags=["ATM"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
)


class PinBlockSimuladoRequest(CamelModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_by_name=False)

    numero_tarjeta: SecretStr = Field(repr=False)
    pin: SecretStr = Field(repr=False)


class PinBlockSimuladoResponse(CamelModel):
    encrypted_pin_block: str
    key_reference: str


@router.post(
    "/pin-block",
    response_model=PinBlockSimuladoResponse,
    response_model_by_alias=True,
    operation_id="ATMSimuladorPinBlock",
    description="Simulador de ATM: PIN Block ISO-4 con el HSM simulado. Solo development.",
)
def pin_block_simulado(
    entrada: PinBlockSimuladoRequest,
    response: Response,
    _: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
) -> PinBlockSimuladoResponse:
    response.headers["Cache-Control"] = "no-store"
    if get_settings().app_env != "development":
        raise problema(404, "FUNCION_NO_DISPONIBLE", "La funcion no esta disponible.")
    pan = entrada.numero_tarjeta.get_secret_value()
    pin = entrada.pin.get_secret_value()
    if (
        re.fullmatch(r"[0-9]{12,19}", pan) is None
        or re.fullmatch(r"[0-9]{4}", pin) is None
    ):
        raise problema(400, "DATOS_INVALIDOS", "La solicitud tiene datos inválidos.")
    try:
        bloque, referencia = obtener_hsm().construir_pin_block(pin, pan)
    except ErrorHsm:
        raise problema(
            503, "HSM_NO_DISPONIBLE", "El HSM simulado no está disponible."
        ) from None
    return PinBlockSimuladoResponse(
        encrypted_pin_block=bloque, key_reference=referencia
    )


class PanPruebaResponse(CamelModel):
    numero_tarjeta: str


@router.get(
    "/pan-prueba/{idTarjeta}",
    response_model=PanPruebaResponse,
    response_model_by_alias=True,
    operation_id="ATMSimuladorPanPrueba",
    description="Simulador de ATM: PAN ficticio de una tarjeta de prueba, solo development.",
)
def pan_prueba(
    idTarjeta: int,
    response: Response,
    _: Annotated[Usuario, Depends(require_permiso("atm-operar"))],
    conn_seguridad: Annotated[Connection, Depends(seguridad)],
) -> PanPruebaResponse:
    response.headers["Cache-Control"] = "no-store"
    if get_settings().app_env != "development":
        raise problema(404, "FUNCION_NO_DISPONIBLE", "La funcion no esta disponible.")
    return PanPruebaResponse(
        numero_tarjeta=pan_de_prueba(conn_seguridad, idTarjeta, obtener_hsm())
    )
