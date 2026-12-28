"""Planificador unico de tareas programadas (E0-06), dentro de la app FastAPI.

Cada 60 s lee `Sistema.Tarea` (solo `Estado='A'`) y la ultima ejecucion de
`Sistema.TareaEjecucion`; las tareas activas y vencidas segun su cadencia
(`registro.CADENCIAS`) corren con el ejecutor existente (bloqueo SQL y registro), en un hilo.
Varias instancias o reinicios no duplican: manda la ultima ejecucion guardada en SQL y el
bloqueo por codigo. Se recorren las entidades activas, cada una con su configuracion,
sus intentos y su bloqueo; el fallo de una no detiene a las demas. Las tareas de un modulo
que la entidad no tiene contratado no se planifican.
"""

import asyncio
import logging
from collections.abc import Mapping
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime

from sqlalchemy import text

from app.core.database.db import get_engine
from app.core.database.entidad import (
    ENTIDAD_SQL,
    Entidad,
    en_entidad,
    entidades_activas,
)
from app.core.tareas import registro
from app.core.tareas.cadencia import con_horario, vencida
from app.core.tareas.catalogo import TAREAS_SQL, omitida, organizacion_de

logger = logging.getLogger(__name__)

CICLO_SEGUNDOS = 60
SIMULTANEAS = 4  # tope de tareas en paralelo (conexiones y arranque en frio)

_ACTIVAS = f"""
SELECT t.Codigo, (SELECT MAX(e.InicioUTC) FROM Sistema.TareaEjecucion e
    WHERE e.Codigo=t.Codigo AND e.IdEntidad={ENTIDAD_SQL})
FROM {TAREAS_SQL} WHERE t.Estado='A'
"""  # nosec B608 - solo constantes del codigo

_HORARIOS = f"""
SELECT Codigo, HorarioHora, HorarioIntervaloSeg FROM {TAREAS_SQL}
WHERE HorarioHora IS NOT NULL OR HorarioIntervaloSeg IS NOT NULL
"""  # nosec B608 - solo constantes del codigo


def ahora_utc() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def activas() -> dict[str, datetime | None]:
    with get_engine("seguridad").connect() as conn:
        return {str(c): u for c, u in conn.execute(text(_ACTIVAS)).all()}


def horarios() -> dict[str, tuple[str | None, int | None]]:
    """Horario editado por un ADMIN (hora, intervalo) de las tareas que lo tienen."""
    with get_engine("seguridad").connect() as conn:
        return {str(c): (h, i) for c, h, i in conn.execute(text(_HORARIOS)).all()}


def ejecutar_codigo(codigo: str, entidad: Entidad) -> None:
    """Corre en un hilo: la entidad se fija dentro de el."""
    from app.modules.aprobaciones import tareas as apr

    with en_entidad(entidad):
        if codigo in apr.CODIGOS:
            from app.modules.aprobaciones.router import servicio

            apr.ejecutar(servicio(), organizacion_de(entidad), codigo)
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


async def _correr(codigo: str, entidad: Entidad, cupo: asyncio.Semaphore) -> None:
    async with cupo:
        try:
            await asyncio.to_thread(ejecutar_codigo, codigo, entidad)
        except Exception as error:  # noqa: BLE001 - una tarea nunca tumba a las demas
            # Nunca SQL, parametros, sujetos ni el ID de la organizacion: solo el tipo.
            logger.warning(
                "tarea %s no completada entidad=%d tipo=%s",
                codigo,
                entidad.id,
                type(error).__name__,
            )


def _contratada(codigo: str, entidad: Entidad) -> bool:
    """Sin poder comprobar los módulos se omite esa tarea; las base siguen."""
    try:
        return not omitida(codigo)
    except Exception as error:  # noqa: BLE001
        logger.warning(
            "planificador: sin leer los modulos tarea=%s entidad=%d tipo=%s",
            codigo,
            entidad.id,
            type(error).__name__,
        )
        return False


def _leer(entidad: Entidad):
    with en_entidad(entidad):
        en_bd = {c: u for c, u in activas().items() if _contratada(c, entidad)}
        return en_bd, horarios()


async def ciclo_unico(intentos: dict[int, dict[str, datetime]]) -> None:
    try:
        entidades = await asyncio.to_thread(entidades_activas)
    except Exception as error:  # noqa: BLE001
        logger.warning(
            "planificador: sin registro de entidades tipo=%s", type(error).__name__
        )
        return
    ahora = ahora_utc()
    por_correr: list[tuple[str, Entidad]] = []
    for entidad in entidades:
        try:
            en_bd, editados = await asyncio.to_thread(_leer, entidad)
        except Exception as error:  # noqa: BLE001
            logger.warning(
                "planificador: sin leer Sistema.Tarea entidad=%d tipo=%s",
                entidad.id,
                type(error).__name__,
            )
            continue
        propios = intentos.setdefault(entidad.id, {})
        for codigo in pendientes(en_bd, propios, ahora, editados):
            propios[codigo] = ahora
            por_correr.append((codigo, entidad))
    cupo = asyncio.Semaphore(SIMULTANEAS)
    await asyncio.gather(*(_correr(c, e, cupo) for c, e in por_correr))


async def ciclo() -> None:
    intentos: dict[int, dict[str, datetime]] = {}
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
