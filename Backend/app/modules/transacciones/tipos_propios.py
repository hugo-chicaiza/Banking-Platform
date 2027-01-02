"""Tipos de transacción propios de una cooperativa (PAR-I04, #872).

Cada uno nace de un tipo del catálogo común y hereda todo lo que mueve dinero:
autorización, límites, comisiones, asiento, comprobante y reverso. La transacción se
registra con el tipo base; aquí se decide si el tipo propio puede usarse y se anota cuál fue.
"""

from dataclasses import dataclass

from sqlalchemy import Connection, text

from app.core.api.errors import problema

BASES = ("Deposito", "Retiro")
# Canales cuyo adaptador sabe ejecutar un tipo propio. Agregar uno exige programarlo.
CANALES = ("VENT",)

_TIPO = text("""
    SELECT t.Codigo, t.Nombre, t.CodigoTipoBase, t.Estado,
           CASE WHEN EXISTS (
               SELECT 1 FROM Transacciones.TipoTransaccionEntidadCanal AS c WITH (HOLDLOCK)
               WHERE c.IdEntidad=t.IdEntidad AND c.Codigo=t.Codigo AND c.IdCanal=:canal
           ) THEN 1 ELSE 0 END AS EnCanal,
           CASE WHEN NOT EXISTS (
               SELECT 1 FROM Transacciones.TipoTransaccionEntidadSubProducto AS s WITH (HOLDLOCK)
               WHERE s.IdEntidad=t.IdEntidad AND s.Codigo=t.Codigo
           ) OR EXISTS (
               SELECT 1 FROM Transacciones.TipoTransaccionEntidadSubProducto AS s WITH (HOLDLOCK)
               JOIN Cuentas.Cuenta AS cu
                 ON cu.IdEntidad=s.IdEntidad AND cu.IdSubProducto=s.IdSubProducto
               WHERE s.IdEntidad=t.IdEntidad AND s.Codigo=t.Codigo AND cu.IdCuenta=:cuenta
           ) THEN 1 ELSE 0 END AS AdmiteProducto
    FROM Transacciones.TipoTransaccionEntidad AS t WITH (HOLDLOCK)
    WHERE t.Codigo=:codigo
""")
_REGISTRAR = text("""
    INSERT Transacciones.TransaccionTipoEntidad (IdTransaccion,Codigo,Nombre)
    VALUES (:transaccion,:codigo,:nombre)
""")
_DE_TRANSACCION = text("""
    SELECT Codigo, Nombre FROM Transacciones.TransaccionTipoEntidad
    WHERE IdTransaccion=:transaccion
""")
_DE_CUENTA = text("""
    SELECT t.Codigo, t.Nombre, t.CodigoTipoBase
    FROM Cuentas.Cuenta AS cu
    JOIN Transacciones.TipoTransaccionEntidad AS t ON t.IdEntidad=cu.IdEntidad
    JOIN Transacciones.TipoTransaccionEntidadCanal AS c
      ON c.IdEntidad=t.IdEntidad AND c.Codigo=t.Codigo
    JOIN Canal.Canal AS canal ON canal.IdCanal=c.IdCanal
    WHERE cu.IdCuenta=:cuenta AND t.Estado='A'
      AND canal.CodigoCanal=:canal AND canal.Estado='A'
      AND (NOT EXISTS (
               SELECT 1 FROM Transacciones.TipoTransaccionEntidadSubProducto AS s
               WHERE s.IdEntidad=t.IdEntidad AND s.Codigo=t.Codigo)
           OR EXISTS (
               SELECT 1 FROM Transacciones.TipoTransaccionEntidadSubProducto AS s
               WHERE s.IdEntidad=t.IdEntidad AND s.Codigo=t.Codigo
                 AND s.IdSubProducto=cu.IdSubProducto))
    ORDER BY t.Nombre, t.Codigo
""")


@dataclass(frozen=True, slots=True)
class TipoPropio:
    codigo: str
    nombre: str


def exigir_utilizable(
    conn: Connection, codigo: str, base: str, id_canal: int, id_cuenta: int
) -> TipoPropio:
    """El tipo propio, si está activo y admite esta operación, este canal y esta cuenta."""
    fila = (
        conn.execute(_TIPO, {"codigo": codigo, "canal": id_canal, "cuenta": id_cuenta})
        .mappings()
        .one_or_none()
    )
    if fila is None or fila["Estado"] != "A" or fila["CodigoTipoBase"] != base:
        raise problema(
            422,
            "TIPO_PROPIO_NO_DISPONIBLE",
            "El tipo de transacción no está disponible para esta operación.",
        )
    if not fila["EnCanal"]:
        raise problema(
            422,
            "TIPO_PROPIO_NO_PERMITIDO_EN_CANAL",
            "El tipo de transacción no está habilitado en este canal.",
        )
    if not fila["AdmiteProducto"]:
        raise problema(
            422,
            "TIPO_PROPIO_NO_ADMITE_PRODUCTO",
            "El tipo de transacción no admite el producto de la cuenta.",
        )
    # El código guardado manda: la base no distingue mayúsculas.
    return TipoPropio(str(fila["Codigo"]), str(fila["Nombre"]))


def registrar(conn: Connection, id_transaccion: int, tipo: TipoPropio) -> None:
    conn.execute(
        _REGISTRAR,
        {"transaccion": id_transaccion, "codigo": tipo.codigo, "nombre": tipo.nombre},
    )


def de_transaccion(conn: Connection, id_transaccion: int) -> TipoPropio | None:
    """Tipo propio con el que se hizo la transacción, con el nombre de ese momento."""
    fila = (
        conn.execute(_DE_TRANSACCION, {"transaccion": id_transaccion})
        .mappings()
        .one_or_none()
    )
    return TipoPropio(str(fila["Codigo"]), str(fila["Nombre"])) if fila else None


def utilizables(
    conn: Connection, id_cuenta: int, codigo_canal: str
) -> list[dict[str, str]]:
    """Tipos activos que esa cuenta admite en el canal."""
    return [
        {
            "codigo": str(fila["Codigo"]),
            "nombre": str(fila["Nombre"]),
            "tipo_base": str(fila["CodigoTipoBase"]),
        }
        for fila in conn.execute(
            _DE_CUENTA, {"cuenta": id_cuenta, "canal": codigo_canal}
        ).mappings()
    ]
