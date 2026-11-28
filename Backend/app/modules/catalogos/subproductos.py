"""Tipo de tarjeta de un subproducto (CAT-07 y TAR-01).

Desde la migración 202611291000 el tipo vive en el producto (Producto.TipoTarjeta:
Débito o Crédito). Los productos anteriores, sin esa columna, lo definen por el prefijo
del código del subproducto (TDB/TCR, F-07).
"""

from typing import Literal

TipoTarjeta = Literal["Debito", "Credito"]

PREFIJO_TIPO_TARJETA: dict[str, TipoTarjeta] = {"TDB": "Debito", "TCR": "Credito"}


def tipo_tarjeta_de(
    codigo_sub_producto: str, tipo_del_producto: str | None = None
) -> TipoTarjeta | None:
    """El tipo del producto si lo tiene; si no, Debito (TDB…), Credito (TCR…) o None."""
    if tipo_del_producto == "Debito":
        return "Debito"
    if tipo_del_producto == "Credito":
        return "Credito"
    return PREFIJO_TIPO_TARJETA.get(codigo_sub_producto[:3].upper())
