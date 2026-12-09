"""Horario de atención para abrir una jornada (E7-02).

Solo lo consulta la apertura: el cuadre, la devolución final y el cierre se permiten a
cualquier hora. El día de la semana, el feriado y la hora son los reales de la agencia; la
fecha contable, que cambia con el corte, la valida la apertura por separado.
"""

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.contabilidad import repository as contabilidad
from app.modules.parametros import feriados_repository as feriados
from app.modules.parametros import general, horarios

FUNCION = "FUNCION_CAJA_HORARIO"
_DIAS = ("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO")


def _no_configurado(clave: str) -> Exception:
    return problema(
        409,
        "HORARIO_NO_CONFIGURADO",
        f"No hay un horario válido para abrir la caja ({clave}).",
    )


def _activo(conn: Connection, ahora: datetime, agencia: str) -> bool:
    try:
        general.verificar_funcion(conn, FUNCION, ahora.date(), agencia)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        return False
    return True


def _valor(
    conn: Connection, clave: str, ahora: datetime, agencia: str | None
) -> object | None:
    try:
        return general.valor(conn, clave, ahora.date(), agencia)
    except HTTPException as error:
        if error.status_code == 404:
            return None
        if error.status_code == 422:
            raise _no_configurado(clave) from None
        raise


def _excepcion(
    conn: Connection, ahora: datetime, agencia: str
) -> horarios.Horario | None:
    """La de la agencia prevalece; si no tiene una para la fecha, rige la institucional."""
    for alcance in (agencia, None):
        valor = _valor(conn, horarios.EXCEPCIONES, ahora, alcance)
        if valor is None:
            continue
        excepciones = horarios.leer_excepciones(valor)
        if ahora.date() in excepciones:
            return excepciones[ahora.date()]
    return None


def _regular(conn: Connection, ahora: datetime, agencia: str) -> horarios.Horario:
    dia = contabilidad.obtener_por_fecha(conn, ahora.date())
    if dia is None:
        raise problema(
            409,
            "CALENDARIO_SIN_FECHA",
            "El calendario institucional no tiene cargada la fecha de hoy.",
        )
    feriado = dia["es_feriado"] or feriados.es_feriado_local(
        conn, ahora.date(), agencia
    )
    clave = horarios.PREFIJO + ("FERIADO" if feriado else _DIAS[ahora.weekday()])
    valor = _valor(conn, clave, ahora, agencia)
    if valor is None:
        raise _no_configurado(clave)
    return horarios.leer(valor)


def exigir(conn: Connection, agencia: str, ahora: datetime) -> None:
    """409 si la agencia no atiende en ese momento. Con la función apagada no restringe."""
    agencia = agencia.strip()
    if not _activo(conn, ahora, agencia):
        return
    horario = _excepcion(conn, ahora, agencia)
    if horario is None:
        horario = _regular(conn, ahora, agencia)
    if not any(inicio <= ahora.time() < fin for inicio, fin in horario):
        raise problema(
            409,
            "FUERA_DE_HORARIO",
            "La agencia no atiende en este momento; no se puede abrir la caja.",
        )
