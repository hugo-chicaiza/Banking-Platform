"""PAR-I01 · Operaciones autorizadas a la cooperativa según su segmento (COMF art. 194).

Manda la última fila vigente del segmento (ver `rige`); sin filas no hay restricción.
Suspender una operación es registrar otra fila con Permitida=0. No se siembran valores: los carga la
entidad según la autorización que le haya dado el organismo de control.
"""

from datetime import date
from typing import Any

from sqlalchemy import Connection, Select, column, insert, select, table
from sqlalchemy.exc import ProgrammingError

from app.core.api.errors import problema
from app.modules.organizacion import repository, segmento
from app.modules.parametros.service import hoy

_AUTORIZACION = table(
    "AutorizacionOperacion",
    column("IdAutorizacion"),
    column("Segmento"),
    column("CodigoTransaccion"),
    column("Permitida"),
    column("VigenteDesde"),
    column("Motivo"),
    column("RegistradoPor"),
    schema="Organizacion",
)


def _segmento(conn: Connection, fecha: date) -> int | None:
    return segmento.vigente(conn, fecha) or (
        repository.obtener_entidad(conn) or {}
    ).get("segmento")


def rige(
    conn: Connection, segmento: int, transaccion: str, fecha: date
) -> dict[str, Any] | None:
    """La autorización que manda ese día. Una suspensión solo la levanta una
    autorización registrada después que ella: lo programado antes no la anula.
    None: nada registrado (o la migración aún no está aplicada).
    """
    c = _AUTORIZACION.c
    consulta = (
        select(
            c.IdAutorizacion.label("id"),
            c.Segmento.label("segmento"),
            c.CodigoTransaccion.label("codigo_transaccion"),
            c.Permitida.label("permitida"),
            c.VigenteDesde.label("vigente_desde"),
            c.Motivo.label("motivo"),
        )
        .where(
            c.Segmento == segmento,
            c.CodigoTransaccion == transaccion,
            c.VigenteDesde <= fecha,
        )
        .order_by(c.VigenteDesde, c.IdAutorizacion)
        .with_hint(_AUTORIZACION, "WITH (HOLDLOCK)", dialect_name="mssql")
    )
    actual: dict[str, Any] | None = None
    for fila in _filas(conn, consulta):
        # Lo registrado antes de la suspensión no la levanta
        if (
            actual is None
            or actual["permitida"]
            or not fila["permitida"]
            or fila["id"] > actual["id"]
        ):
            actual = fila
    return actual


def _filas(conn: Connection, consulta: Select) -> list[dict[str, Any]]:
    try:
        return [dict(f) for f in conn.execute(consulta).mappings()]
    except ProgrammingError as error:
        # 42S02: la migración de PAR-I01 aún no está aplicada
        if "42S02" not in str(error.orig):
            raise
        return []


def _permitida(conn: Connection, transaccion: str, fecha: date) -> bool | None:
    """None: la entidad no ha registrado nada sobre la operación."""
    actual = _segmento(conn, fecha)
    if actual is None:
        return None
    fila = rige(conn, actual, transaccion, fecha)
    return None if fila is None else bool(fila["permitida"])


def exigir(conn: Connection, transaccion: str, fecha: date | None = None) -> None:
    permitida = _permitida(conn, transaccion, fecha or hoy())
    if permitida is not None and not permitida:
        raise problema(
            409,
            "OPERACION_NO_AUTORIZADA",
            f"La cooperativa no tiene autorizada la operación {transaccion} "
            "para su segmento.",
        )


def listar(
    conn: Connection, segmento: int | None = None, transaccion: str | None = None
) -> list[dict[str, Any]]:
    """Con segmento y transacción, solo la historia de esa operación."""
    c = _AUTORIZACION.c
    filtros = [] if segmento is None else [c.Segmento == segmento]
    if transaccion is not None:
        filtros.append(c.CodigoTransaccion == transaccion)
    return _filas(
        conn,
        select(
            c.Segmento.label("segmento"),
            c.CodigoTransaccion.label("codigo_transaccion"),
            c.Permitida.label("permitida"),
            c.VigenteDesde.label("vigente_desde"),
            c.Motivo.label("motivo"),
        )
        .where(*filtros)
        .order_by(
            c.Segmento,
            c.CodigoTransaccion,
            c.VigenteDesde.desc(),
            c.IdAutorizacion.desc(),
        ),
    )


def registrar(conn: Connection, datos: dict[str, Any], usuario: int) -> None:
    conn.execute(
        insert(_AUTORIZACION).values(
            Segmento=datos["segmento"],
            CodigoTransaccion=datos["codigo_transaccion"],
            Permitida=datos["permitida"],
            VigenteDesde=datos["vigente_desde"],
            Motivo=datos["motivo"],
            RegistradoPor=usuario,
        )
    )
