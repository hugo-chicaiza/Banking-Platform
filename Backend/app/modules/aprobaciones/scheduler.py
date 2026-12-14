"""Disparo local del ejecutor registrado; el bloqueo SQL coordina varias instancias."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from time import monotonic
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.integrations.workos_client import get_organizacion_id
from app.modules.aprobaciones.tareas import (
    ejecutar,
    recuperar_interbancarias_si_instalada,
)

logger = logging.getLogger(__name__)


async def ciclo() -> None:
    from app.modules.aprobaciones.router import servicio

    ultimo_resumen = None
    ultima_anulacion = None
    siguiente_tib: dict[str, float] = {}
    while True:
        await asyncio.sleep(60)
        try:
            org = get_organizacion_id()
            cola = servicio()
            for codigo in ("APR_RECUPERACION", "APR_AUD_RELEVO"):
                await asyncio.to_thread(ejecutar, cola, org, codigo)
            hoy = datetime.now(ZoneInfo("America/Guayaquil")).date()
            if ultimo_resumen != hoy:
                await asyncio.to_thread(ejecutar, cola, org, "APR_RESUMEN_ANTIGUAS")
                ultimo_resumen = hoy
            if ultima_anulacion != hoy:
                await asyncio.to_thread(ejecutar, cola, org, "CTA_ANULAR_SIN_DEPOSITO")
                ultima_anulacion = hoy
        except (HTTPException, SQLAlchemyError, RuntimeError, ValueError) as error:
            # Nunca imprimir SQL, parametros, sujetos ni el ID de la organizacion.
            logger.warning(
                "aprobaciones: tarea no completada tipo=%s", type(error).__name__
            )
        for codigo, intervalo in (
            ("TIB_RECUPERACION", 60),
            ("TIB_RESULTADOS", 60),
            ("TIB_RECORDATORIO_NO_ENVIADAS", 300),
            ("TIB_CONCILIACION", 900),
            ("TIB_CONCILIACION_TRANSITO", 900),
        ):
            ahora = monotonic()
            if ahora < siguiente_tib.get(codigo, 0):
                continue
            siguiente_tib[codigo] = ahora + intervalo
            try:
                await asyncio.to_thread(
                    recuperar_interbancarias_si_instalada,
                    servicio(),
                    get_organizacion_id(),
                    codigo,
                )
            except (HTTPException, SQLAlchemyError, RuntimeError, ValueError) as error:
                logger.warning(
                    "interbancarias: tarea %s no completada tipo=%s",
                    codigo,
                    type(error).__name__,
                )


@asynccontextmanager
async def lifespan(_app):
    tarea = asyncio.create_task(ciclo())
    try:
        yield
    finally:
        tarea.cancel()
        with suppress(asyncio.CancelledError):
            await tarea
