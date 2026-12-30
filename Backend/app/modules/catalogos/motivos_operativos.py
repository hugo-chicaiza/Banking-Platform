"""Vigencia de los motivos comunes al iniciar una nueva operación."""

from collections.abc import Sequence
from typing import Any, Literal, cast

from sqlalchemy import Connection, RowMapping, column, or_, select, table
from sqlalchemy.sql.expression import ColumnClause, Select, TableClause

from app.modules.catalogos import vigencias
from app.modules.parametros.service import hoy

Motivo = Literal["bloqueo_cuenta", "rechazo_interbancario"]
_BLOQUEO = table(
    "MotivoBloqueoCuenta",
    column("Codigo"),
    column("Nombre"),
    column("Estado"),
    column("VigenciaDesde"),
    column("VigenciaHasta"),
    schema="Catalogo",
)
_RECHAZO = table(
    "InterbancariaMotivoRechazo",
    column("Codigo"),
    column("Descripcion"),
    column("Activo"),
    column("VigenciaDesde"),
    column("VigenciaHasta"),
    schema="Catalogo",
)
_MOTIVOS = {
    "bloqueo_cuenta": (_BLOQUEO, _BLOQUEO.c.Nombre, _BLOQUEO.c.Estado == "A"),
    "rechazo_interbancario": (_RECHAZO, _RECHAZO.c.Descripcion, _RECHAZO.c.Activo == 1),
}


def _vigentes(
    conn: Connection, motivo: Motivo
) -> tuple[TableClause, ColumnClause[Any], Select[tuple[Any, Any]]]:
    fuente, etiqueta, activo = _MOTIVOS[motivo]
    consulta = select(
        fuente.c.Codigo.label("codigo"), etiqueta.label("etiqueta")
    ).where(activo)
    if vigencias.instalada(conn, fuente.fullname):
        fecha = hoy()
        consulta = consulta.where(
            or_(fuente.c.VigenciaDesde.is_(None), fuente.c.VigenciaDesde <= fecha),
            or_(fuente.c.VigenciaHasta.is_(None), fuente.c.VigenciaHasta >= fecha),
        )
    return fuente, etiqueta, consulta


def seleccionables(conn: Connection, motivo: Motivo) -> Sequence[RowMapping]:
    fuente, etiqueta, consulta = _vigentes(conn, motivo)
    orden = (
        (etiqueta, fuente.c.Codigo)
        if motivo == "bloqueo_cuenta"
        else (fuente.c.Codigo,)
    )
    return conn.execute(consulta.order_by(*orden)).mappings().all()


def etiqueta_vigente(conn: Connection, motivo: Motivo, codigo: str) -> str | None:
    fuente, etiqueta, consulta = _vigentes(conn, motivo)
    consulta = consulta.with_only_columns(etiqueta).where(fuente.c.Codigo == codigo)
    return cast(
        str | None, conn.scalar(consulta.with_hint(fuente, "WITH (HOLDLOCK)", "mssql"))
    )
