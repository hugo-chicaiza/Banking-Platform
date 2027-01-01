"""PAR-I01 · Intermediación solo con socios (COMF art. 445).

Socio: titular de una cuenta de certificados de aportación ni cerrada ni redimida. Rige lo que sea
intermediación nueva (captar o colocar); devolver o cobrar lo ya contratado no pasa por
aquí. Sin tipo de cooperativa registrado no se restringe nada.
"""

from datetime import UTC, date
from zoneinfo import ZoneInfo

from sqlalchemy import (
    Connection,
    DateTime,
    Integer,
    bindparam,
    column,
    func,
    select,
    text,
)

from app.core.api.errors import problema
from app.modules.organizacion import repository

_ECUADOR = ZoneInfo("America/Guayaquil")

# Socio mientras su cuenta de certificados no esté cerrada ni redimida del todo:
# inactiva o bloqueada sigue siéndolo; pendiente del primer aporte, todavía no.
_SOCIOS = (
    text("""
    SELECT c.IdCliente, c.FechaActivacion
    FROM Cuentas.Cuenta AS c
    JOIN ProductosFinancieros.SubProducto AS s ON s.IdSubProducto=c.IdSubProducto
    JOIN ProductosFinancieros.Producto AS p ON p.IdProducto=s.IdProducto
    JOIN ProductosFinancieros.TipoProducto AS t ON t.IdTipoProducto=p.IdTipoProducto
    WHERE t.Codigo='CERTIFICADO_APORTACION' AND s.CodigoSubProducto='APO001-STD'
      AND c.Estado NOT IN ('Cerrada','Anulada','PendienteDeposito')
      AND NOT EXISTS (SELECT 1 FROM Cuentas.RedencionAportes AS r
                      WHERE r.IdCuenta=c.IdCuenta AND r.MontoPagado>=r.MontoNeto)
""")
    .columns(column("IdCliente", Integer), column("FechaActivacion", DateTime))
    .subquery("socio")
)
_DEL_CLIENTE = _SOCIOS.c.IdCliente == bindparam("cliente", type_=Integer)
_ES_SOCIO = select(func.count()).select_from(_SOCIOS).where(_DEL_CLIENTE)
_TOTAL = select(func.count(_SOCIOS.c.IdCliente.distinct()))
_DESDE = select(func.min(_SOCIOS.c.FechaActivacion)).where(_DEL_CLIENTE)
_ES_APORTACIONES = text("""
    SELECT COUNT(*)
    FROM Cuentas.Cuenta AS c
    JOIN ProductosFinancieros.SubProducto AS s ON s.IdSubProducto=c.IdSubProducto
    JOIN ProductosFinancieros.Producto AS p ON p.IdProducto=s.IdProducto
    JOIN ProductosFinancieros.TipoProducto AS t ON t.IdTipoProducto=p.IdTipoProducto
    WHERE t.Codigo='CERTIFICADO_APORTACION' AND s.CodigoSubProducto='APO001-STD'
      AND c.IdCuenta=:cuenta
""")


def total(conn: Connection) -> int:
    """Cuántos socios tiene hoy la cooperativa."""
    return int(conn.execute(_TOTAL).scalar() or 0)


def socio_desde(conn: Connection, id_cliente: int) -> date | None:
    """Día de Ecuador en que se activó su cuenta de aportaciones. None: no es socio o
    no consta la fecha."""
    activacion = conn.execute(_DESDE, {"cliente": id_cliente}).scalar()
    if activacion is None:
        return None
    return activacion.replace(tzinfo=UTC).astimezone(_ECUADOR).date()


def desde_de(conn: Connection, clientes: list[int]) -> dict[int, date]:
    """`socio_desde` de varios a la vez; quien no consta no sale."""
    cliente = _SOCIOS.c.IdCliente
    consulta = (
        select(cliente, func.min(_SOCIOS.c.FechaActivacion))
        .where(cliente.in_(clientes))
        .group_by(cliente)
    )
    return {
        id_: activacion.replace(tzinfo=UTC).astimezone(_ECUADOR).date()
        for id_, activacion in conn.execute(consulta)
        if activacion is not None
    }


def _regla(conn: Connection) -> tuple[str | None, str | None]:
    """(tipo de cooperativa, referencia de la autorización para operar con terceros)."""
    entidad = repository.obtener_entidad(conn) or {}
    return (
        entidad.get("tipo_cooperativa"),
        entidad.get("referencia_autorizacion_terceros"),
    )


def es_cuenta_de_aportaciones(conn: Connection, id_cuenta: int) -> bool:
    """Operar sobre ella es hacerse socio: nunca se restringe."""
    return bool(conn.execute(_ES_APORTACIONES, {"cuenta": id_cuenta}).scalar())


def exigir(conn: Connection, id_cliente: int | None) -> None:
    """409 si la cooperativa no puede intermediar con ese cliente."""
    tipo, autorizacion = _regla(conn)
    if tipo is None or id_cliente is None:
        return
    if conn.execute(_ES_SOCIO, {"cliente": id_cliente}).scalar():
        return
    if tipo == "Cerrada":
        raise problema(
            409,
            "OPERACION_SOLO_SOCIOS",
            "Cooperativa cerrada: el cliente debe hacerse socio (cuenta de "
            "certificados de aportación) para operar.",
        )
    if not autorizacion:
        raise problema(
            409,
            "AUTORIZACION_TERCEROS_REQUERIDA",
            "Operar con quien no es socio exige registrar en la ficha la "
            "autorización de la Superintendencia.",
        )


def exigir_por_cuenta(conn: Connection, id_cuenta: int, id_titular: int | None) -> None:
    """Para un abono: exento el aporte a la propia cuenta de certificados."""
    if _regla(conn)[0] is None or es_cuenta_de_aportaciones(conn, id_cuenta):
        return
    exigir(conn, id_titular)
