"""Tablas del canal. El DDL de CooperativaDB es la autoridad para SQL Server."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
)

esquema = MetaData(schema="Clientes")


def tabla(nombre: str, *columnas, historial: bool = False) -> Table:
    return Table(
        "Socio" + nombre,
        esquema,
        Column("IdEntidad", Integer, nullable=False, primary_key=not historial),
        Column("IdCliente", Integer, nullable=False, primary_key=not historial),
        *([Column("Id", Integer, primary_key=True)] if historial else []),
        *columnas,
    )


acceso = tabla(
    "Acceso",
    Column("Alias", String(64), nullable=False),
    UniqueConstraint("IdEntidad", "Alias"),
    Column("DocumentoMac", String(64), nullable=False),
    Column("Invitacion", String(64)),
    Column("AltaHasta", BigInteger, nullable=False),
    Column("Clave", String(255)),
    Column("Cambio", BigInteger),
    Column("Compromiso", Boolean, nullable=False, default=False),
    Column("Fallos", Integer, nullable=False, default=0),
    Column("FallosCodigo", Integer, nullable=False, default=0),
    Column("Bloqueo", BigInteger),
    Column("UltimoEnvio", BigInteger),
    Column("Sesion", String(64)),
    Column("Actividad", BigInteger),
    Column("Dispositivo", String(64)),
    Column("Celular", String(512), nullable=False),
    Column("Correo", String(768), nullable=False),
)
anterior = tabla(
    "ClaveAnterior",
    Column("Clave", String(255)),
    Column("Cambio", BigInteger),
    historial=True,
)
equipo = tabla(
    "Dispositivo",
    Column("Huella", String(64), primary_key=True),
    Column("Alta", BigInteger),
    Column("Cambio", BigInteger),
    Column("UltimoUso", BigInteger),
    Column("Revocado", BigInteger),
    Column("Origen", String(32)),
)
restriccion = tabla(
    "Restriccion",
    Column("Motivo", String(40)),
    Column("Desde", BigInteger),
    Column("Hasta", BigInteger),
    historial=True,
)
reto = tabla(
    "Reto",
    Column("Referencia", String(64)),
    UniqueConstraint("IdEntidad", "Referencia"),
    Column("Accion", String(20)),
    Column("CodigoMac", String(64)),
    Column("ExtraMac", String(64)),
    Column("Vence", BigInteger),
    Column("ExtraVence", BigInteger),
    Column("Datos", String(2048)),
    Column("Vinculo", String(64)),
    Column("Equipo", String(64)),
)
evento = tabla(
    "Evento",
    Column("Evento", String(48)),
    Column("Instante", BigInteger),
    Column("Referencia", String(64)),
    historial=True,
)
