"""Preferencias y altas o bajas de envíos de un cliente. Nada hace commit."""

from collections.abc import Mapping
from typing import Any

from sqlalchemy import (
    Connection,
    DateTime,
    String,
    Time,
    Unicode,
    column,
    func,
    insert,
    literal_column,
    null,
    select,
    table,
    update,
)

from app.core.database.entidad import ENTIDAD_SQL
from app.modules.notificaciones.modelos import Canal

_EN_CURSO = literal_column(ENTIDAD_SQL)

_PREFERENCIA = table(
    "PreferenciaAviso",
    column("IdEntidad"),
    column("IdCliente"),
    column("Canal", String),
    column("Activo"),
    column("HoraDesde", Time),
    column("HoraHasta", Time),
    column("MontoMinimo"),
    column("ActualizadoPor"),
    column("ActualizadoUtc", DateTime),
    schema="Notificaciones",
)
_SUSCRIPCION = table(
    "Suscripcion",
    column("IdEntidad"),
    column("IdSuscripcion"),
    column("IdCliente"),
    column("TipoEnvio", String),
    column("Accion", String),
    column("Medio", String),
    column("Referencia", Unicode),
    column("VersionTexto", Unicode),
    column("Otorgante", String),
    column("IdRepresentante"),
    column("RegistradoPor"),
    column("RegistradoUtc", DateTime),
    schema="Notificaciones",
)


def preferencias(conn: Connection, id_cliente: int) -> dict[Canal, dict[str, Any]]:
    p = _PREFERENCIA.c
    filas = (
        conn.execute(
            select(
                p.Canal,
                p.Activo,
                p.HoraDesde,
                p.HoraHasta,
                p.MontoMinimo,
                p.ActualizadoUtc,
            ).where(p.IdEntidad == _EN_CURSO, p.IdCliente == id_cliente)
        )
        .mappings()
        .all()
    )
    return {f["Canal"]: {str(k): v for k, v in f.items()} for f in filas}


def guardar(
    conn: Connection, id_cliente: int, canal: Canal, valores: Mapping[str, Any]
) -> None:
    """Quien llama ya bloqueó la fila del cliente: dos ediciones se turnan."""
    p = _PREFERENCIA.c
    fila = (p.IdEntidad == _EN_CURSO, p.IdCliente == id_cliente, p.Canal == canal)
    datos = {
        **{k: null() if v is None else v for k, v in valores.items()},
        "ActualizadoUtc": func.sysutcdatetime(),
    }
    if conn.execute(select(p.Canal).where(*fila)).scalar_one_or_none() is None:
        conn.execute(
            insert(_PREFERENCIA).values(IdCliente=id_cliente, Canal=canal, **datos)
        )
    else:
        conn.execute(update(_PREFERENCIA).where(*fila).values(**datos))


def ultima_accion(conn: Connection, id_cliente: int, tipo: str) -> str | None:
    """Rige la última registrada: una baja vale desde que se guarda."""
    s = _SUSCRIPCION.c
    return conn.execute(
        select(s.Accion)
        .where(s.IdEntidad == _EN_CURSO, s.IdCliente == id_cliente, s.TipoEnvio == tipo)
        .order_by(s.IdSuscripcion.desc())
        .limit(1)
    ).scalar_one_or_none()


def altas_recientes(conn: Connection, id_cliente: int, tipo: str) -> int:
    """Las altas del último día. Se cuentan en la base: valen para todas las instancias."""
    s = _SUSCRIPCION.c
    desde = func.dateadd(literal_column("hour"), -24, func.sysutcdatetime())
    return conn.execute(
        select(func.count()).where(
            s.IdEntidad == _EN_CURSO,
            s.IdCliente == id_cliente,
            s.TipoEnvio == tipo,
            s.Accion == "ALTA",
            s.RegistradoUtc > desde,
        )
    ).scalar_one()


def version_aceptada(conn: Connection, id_cliente: int, tipo: str) -> str | None:
    """La versión del texto que consta en el último registro."""
    s = _SUSCRIPCION.c
    return conn.execute(
        select(s.VersionTexto)
        .where(s.IdEntidad == _EN_CURSO, s.IdCliente == id_cliente, s.TipoEnvio == tipo)
        .order_by(s.IdSuscripcion.desc())
        .limit(1)
    ).scalar_one_or_none()


def historial(conn: Connection, id_cliente: int) -> list[dict[str, Any]]:
    s = _SUSCRIPCION.c
    filas = (
        conn.execute(
            select(
                s.TipoEnvio,
                s.Accion,
                s.Medio,
                s.Referencia,
                s.VersionTexto,
                s.Otorgante,
                s.RegistradoUtc,
            )
            .where(s.IdEntidad == _EN_CURSO, s.IdCliente == id_cliente)
            .order_by(s.IdSuscripcion.desc())
            .limit(100)
        )
        .mappings()
        .all()
    )
    return [{str(k): v for k, v in f.items()} for f in filas]


def registrar(
    conn: Connection,
    id_cliente: int,
    *,
    tipo: str,
    accion: str,
    medio: str,
    referencia: str | None,
    version_texto: str | None,
    otorgante: str | None,
    id_representante: int | None,
    por: int,
) -> None:
    conn.execute(
        insert(_SUSCRIPCION).values(
            IdCliente=id_cliente,
            TipoEnvio=tipo,
            Accion=accion,
            Medio=medio,
            Referencia=null() if referencia is None else referencia,
            VersionTexto=null() if version_texto is None else version_texto,
            Otorgante=null() if otorgante is None else otorgante,
            IdRepresentante=null() if id_representante is None else id_representante,
            RegistradoPor=por,
        )
    )
