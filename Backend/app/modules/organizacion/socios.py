"""PAR-I01 · Intermediación solo con socios (COMF art. 445).

Socio: titular con una cuenta activa de certificados de aportación. Rige lo que sea
intermediación nueva (captar o colocar); devolver o cobrar lo ya contratado no pasa por
aquí. Sin tipo de cooperativa registrado no se restringe nada.
"""

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.organizacion import repository

_APORTACIONES = """
    FROM Cuentas.Cuenta AS c
    JOIN ProductosFinancieros.SubProducto AS s ON s.IdSubProducto=c.IdSubProducto
    JOIN ProductosFinancieros.Producto AS p ON p.IdProducto=s.IdProducto
    JOIN ProductosFinancieros.TipoProducto AS t ON t.IdTipoProducto=p.IdTipoProducto
    WHERE t.Codigo='CERTIFICADO_APORTACION' AND s.CodigoSubProducto='APO001-STD'
"""
_ES_SOCIO = text(
    f"SELECT COUNT(*){_APORTACIONES} AND c.IdCliente=:cliente AND c.Estado='Activa'"  # nosec B608 - constante
)
_ES_APORTACIONES = text(
    f"SELECT COUNT(*){_APORTACIONES} AND c.IdCuenta=:cuenta"  # nosec B608 - constante
)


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
