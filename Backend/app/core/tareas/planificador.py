"""Planificador unico de tareas programadas (E0-06), dentro de la app FastAPI.

Cada 60 s lee `Sistema.Tarea` (solo `Estado='A'`) y la ultima ejecucion de
`Sistema.TareaEjecucion`; las tareas activas y vencidas segun su cadencia
(`registro.CADENCIAS`) corren con el ejecutor existente (bloqueo SQL y registro), en un hilo.
Varias instancias o reinicios no duplican: manda la ultima ejecucion guardada en SQL y el
bloqueo por codigo.
"""

import asyncio
import logging
from collections.abc import Mapping
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime

from sqlalchemy import text

from app.core.database.db import get_engine
from app.core.tareas import registro
from app.core.tareas.cadencia import con_horario, vencida

logger = logging.getLogger(__name__)

CICLO_SEGUNDOS = 60
SIMULTANEAS = 4  # tope de tareas en paralelo (conexiones y arranque en frio)

_ACTIVAS = """
SELECT t.Codigo, (SELECT MAX(e.InicioUTC) FROM Sistema.TareaEjecucion e WHERE e.Codigo=t.Codigo)
FROM Sistema.Tarea t WHERE t.Estado='A'
"""

_HORARIOS = """
SELECT Codigo, HorarioHora, HorarioIntervaloSeg FROM Sistema.Tarea
WHERE HorarioHora IS NOT NULL OR HorarioIntervaloSeg IS NOT NULL
"""


def ahora_utc() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def activas() -> dict[str, datetime | None]:
    with get_engine("seguridad").connect() as conn:
        return {str(c): u for c, u in conn.execute(text(_ACTIVAS)).all()}


def horarios() -> dict[str, tuple[str | None, int | None]]:
    """Horario editado por un ADMIN (hora, intervalo) de las tareas que lo tienen."""
    with get_engine("seguridad").connect() as conn:
        return {str(c): (h, i) for c, h, i in conn.execute(text(_HORARIOS)).all()}


def ejecutar_codigo(codigo: str) -> None:
    from app.modules.aprobaciones import tareas as apr

    if codigo in apr.CODIGOS:
        from app.integrations.workos_client import get_organizacion_id
        from app.modules.aprobaciones.router import servicio

        apr.ejecutar(servicio(), get_organizacion_id(), codigo)
    else:
        from app.core.tareas.ejecutor import ejecutar

        ejecutar(registro.TAREAS[codigo])


def pendientes(
    en_bd: Mapping[str, datetime | None],
    intentos: dict[str, datetime],
    ahora: datetime,
    editados: Mapping[str, tuple[str | None, int | None]] | None = None,
) -> list[str]:
    """Codigos activos del registro cuya ventana esta vencida. `intentos` evita repetir
    en el mismo proceso una tarea que no llego a dejar fila (bloqueada o rechazada)."""
    resultado = []
    for codigo, cadencia in registro.CADENCIAS.items():
        if codigo not in en_bd:
            continue
        condicion = registro.CONDICIONES.get(codigo)
        if condicion is not None and not condicion():
            continue
        ultima = max(filter(None, (en_bd[codigo], intentos.get(codigo))), default=None)
        hora, segundos = (editados or {}).get(codigo, (None, None))
        if vencida(con_horario(cadencia, segundos, hora), ahora, ultima):
            resultado.append(codigo)
    return resultado


async def _correr(codigo: str, cupo: asyncio.Semaphore) -> None:
    async with cupo:
        try:
            await asyncio.to_thread(ejecutar_codigo, codigo)
        except Exception as error:  # noqa: BLE001 - una tarea nunca tumba a las demas
            # Nunca SQL, parametros, sujetos ni el ID de la organizacion: solo el tipo.
            logger.warning(
                "tarea %s no completada tipo=%s", codigo, type(error).__name__
            )


async def ciclo_unico(intentos: dict[str, datetime]) -> None:
    try:
        en_bd = await asyncio.to_thread(activas)
        editados = await asyncio.to_thread(horarios)
    except Exception as error:  # noqa: BLE001
        logger.warning(
            "planificador: sin leer Sistema.Tarea tipo=%s", type(error).__name__
        )
        return
    ahora = ahora_utc()
    codigos = pendientes(en_bd, intentos, ahora, editados)
    for codigo in codigos:
        intentos[codigo] = ahora
    cupo = asyncio.Semaphore(SIMULTANEAS)
    await asyncio.gather(*(_correr(c, cupo) for c in codigos))


async def ciclo() -> None:
    intentos: dict[str, datetime] = {}
    while True:
        await asyncio.sleep(CICLO_SEGUNDOS)
        await ciclo_unico(intentos)


@asynccontextmanager
async def lifespan(_app):
    tarea = asyncio.create_task(ciclo())
    try:
        yield
    finally:
        tarea.cancel()
        with suppress(asyncio.CancelledError):
            await tarea
