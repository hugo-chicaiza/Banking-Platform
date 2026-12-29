"""PIN pad simulado (componente seguro de captura). Solo desarrollo y pruebas.

El artefacto de producción no lleva este archivo (.github/empaquetar.py).
"""

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import SecretStr
from sqlalchemy import Connection

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.config.settings import get_settings
from app.core.database.db import seguridad
from app.core.security.auth import require_auth, require_roles
from app.core.security.modulos import require_modulo
from app.modules.tarjetas import service
from app.modules.tarjetas.router import MAX_INT, Db, _leer_json, _sin_cache
from app.modules.tarjetas.schemas import PinBlockPrueba, PinBlockPruebaEntrada


def _solo_fuera_de_produccion() -> None:
    """El PIN pad simulado solo responde en development/test."""
    if get_settings().app_env not in ("development", "test"):
        raise problema(404, "NO_ENCONTRADO", "El recurso no existe.")


async def _leer_pin_prueba(request: Request) -> tuple[int, SecretStr]:
    """PIN pad simulado: lee {idTarjeta, pin} sin repetir el PIN en los errores."""
    error = problema(400, "PIN_INVALIDO", "Envíe idTarjeta y un PIN de 4 dígitos.")
    datos = await _leer_json(request, error)
    if set(datos) != {"idTarjeta", "pin"}:
        raise error
    id_tarjeta, pin = datos["idTarjeta"], datos["pin"]
    if (
        type(id_tarjeta) is not int
        or not 0 < id_tarjeta <= MAX_INT
        or not isinstance(pin, str)
        or not re.fullmatch(r"[0-9]{4}", pin)
    ):
        raise error
    return id_tarjeta, SecretStr(pin)


# PIN pad simulado (componente seguro de captura). Solo desarrollo y pruebas.
router_pruebas = APIRouter(
    prefix="/pruebas",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    tags=["pruebas"],
    include_in_schema=False,
    dependencies=[
        # Primero: en producción sigue siendo 404 aun sin sesión
        Depends(_solo_fuera_de_produccion),
        Depends(require_auth),
        Depends(require_modulo("tarjetas")),
        Depends(_sin_cache),
    ],
)


@router_pruebas.post(
    "/pin-block",
    response_model=PinBlockPrueba,
    dependencies=[Depends(require_roles("ADMIN"))],
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": PinBlockPruebaEntrada.model_json_schema(by_alias=True)
                }
            },
        }
    },
)
def pin_block_prueba(
    entrada: Annotated[tuple[int, SecretStr], Depends(_leer_pin_prueba)],
    conn: Db,
    conn_seguridad: Annotated[Connection, Depends(seguridad)],
) -> Any:
    """Arma el PIN Block ISO-4 cifrado de una tarjeta, como lo haría el PIN pad, para
    usarlo en TAR-05 (o ATM-01). Solo en development/test.
    """
    id_tarjeta, pin = entrada
    return service.construir_pin_block_prueba(conn, conn_seguridad, id_tarjeta, pin)
