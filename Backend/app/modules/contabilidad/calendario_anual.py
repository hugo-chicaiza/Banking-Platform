"""E4-05 (#2357) · Generación anual del calendario contable.

Sin el año siguiente cargado, desde el corte del 31 de diciembre no hay fecha contable
(CALENDARIO_SIN_FECHA). Aquí se agregan sus días y sus 12 períodos, con los feriados
nacionales ya registrados. Solo se genera el año que sigue al último cargado, y nunca uno
sin feriados: quedarían como días contables. La alerta CALENDARIO_POR_VENCER avisa antes.
"""

from datetime import date
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.core.api.schemas import CamelModel
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.modules.contabilidad import calendario_anual_repository as repo
from app.modules.contabilidad import repository

TABLA = "Contabilidad.FechaContable"
MESES = 12

Impedimento = Literal[
    "CALENDARIO_SIN_BASE", "CALENDARIO_INCOMPLETO", "FERIADOS_SIN_REGISTRAR"
]


class CalendarioContable(CamelModel):
    """Hasta cuándo hay calendario y si ya se puede generar el año que sigue."""

    ultima_fecha: date | None
    siguiente_anio: int | None
    feriados_nacionales: int
    impedimento: Impedimento | None


class CalendarioGenerado(CamelModel):
    anio: int
    dias: int
    dias_contables: int
    dias_feriados: int
    periodos: int


def _estado(conn: Connection) -> CalendarioContable:
    ultima = repo.ultima_fecha(conn)
    if ultima is None:
        return CalendarioContable(
            ultima_fecha=None,
            siguiente_anio=None,
            feriados_nacionales=0,
            impedimento="CALENDARIO_SIN_BASE",
        )
    siguiente = ultima.year + 1
    feriados = repo.contar_feriados_nacionales(conn, siguiente)
    impedimento: Impedimento | None = None
    if (ultima.month, ultima.day) != (12, 31):
        impedimento = "CALENDARIO_INCOMPLETO"
    elif not feriados:
        impedimento = "FERIADOS_SIN_REGISTRAR"
    return CalendarioContable(
        ultima_fecha=ultima,
        siguiente_anio=siguiente,
        feriados_nacionales=feriados,
        impedimento=impedimento,
    )


def consultar(conn: Connection) -> CalendarioContable:
    with conn.begin():
        return _estado(conn)


def _conflicto(codigo: str, detalle: str) -> HTTPException:
    return problema(409, codigo, detalle)


def _exigir_generable(estado: CalendarioContable, anio: int) -> date:
    """La última fecha cargada, si `anio` es el que sigue y no le falta nada."""
    ultima, siguiente = estado.ultima_fecha, estado.siguiente_anio
    if ultima is None or siguiente is None:
        raise _conflicto(
            "CALENDARIO_SIN_BASE", "La cooperativa aún no tiene calendario contable."
        )
    if anio < siguiente:
        raise _conflicto(
            "CALENDARIO_EXISTENTE", f"El calendario contable de {anio} ya existe."
        )
    if anio > siguiente:
        raise _conflicto(
            "CALENDARIO_NO_CONSECUTIVO", f"Primero genere el calendario de {siguiente}."
        )
    if estado.impedimento == "CALENDARIO_INCOMPLETO":
        raise _conflicto(
            "CALENDARIO_INCOMPLETO",
            f"El calendario de {ultima.year} no llega al 31 de diciembre.",
        )
    if estado.impedimento == "FERIADOS_SIN_REGISTRAR":
        raise _conflicto(
            "FERIADOS_SIN_REGISTRAR",
            f"Registre primero los feriados nacionales de {anio}.",
        )
    return ultima


def generar(
    conn: Connection, usuario: Usuario, ip: str, anio: int
) -> CalendarioGenerado:
    """Agrega los días y los períodos de `anio`; 201. Con el applock de contabilización,
    el mismo de los feriados: ninguno cambia mientras se genera."""
    with auditar(
        "CON_CALENDARIO_GENERADO", TABLA, usuario, ip, f"anio={anio}", str(anio)
    ) as auditado:
        try:
            with conn.begin():
                repository.bloquear_contabilizacion(conn)
                ultima = _exigir_generable(_estado(conn), anio)
                repo.insertar_dias(conn, anio, ultima)
                repo.insertar_periodos(conn, anio)
                hecho: dict[str, Any] = repo.resumen(conn, anio)
                esperados = (date(anio + 1, 1, 1) - date(anio, 1, 1)).days
                if (hecho["dias"], hecho["periodos"]) != (esperados, MESES):
                    raise RuntimeError("calendario anual incompleto")
                auditado.detalle = (
                    f"anio={anio} dias={hecho['dias']} "
                    f"dias_feriados={hecho['dias_feriados']}"
                )
                auditado.confirmar(conn)
        except DBAPIError as exc:
            raise traducir_error_bd(exc) from None
    return CalendarioGenerado(anio=anio, **hecho)
