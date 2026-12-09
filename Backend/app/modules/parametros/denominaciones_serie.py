"""`CAJ_SERIES_DENOMINACIONES`: billetes cuya serie se registra (CAJ-10, E7-03).

El valor es una lista JSON de valores faciales en texto, por ejemplo `["100.00"]`. Cada uno
debe ser un billete activo de `Catalogo.Denominacion`, la única fuente de denominaciones:
aquí no hay valores faciales fijos. `Boveda.usp_RegistrarSeriesBilletes` aplica la misma
regla en SQL.
"""

import re
from decimal import Decimal

from sqlalchemy import Connection, bindparam, text

CLAVE = "CAJ_SERIES_DENOMINACIONES"
_FACIAL = re.compile(r"(0|[1-9][0-9]{0,7})(\.[0-9]{1,2})?", re.ASCII)


def leer(valor: object) -> frozenset[Decimal]:
    """Valores faciales de la lista. ValueError si el formato no es válido."""
    if not isinstance(valor, list) or not all(isinstance(x, str) for x in valor):
        raise ValueError("Se espera una lista de valores faciales en texto.")
    faciales: set[Decimal] = set()
    for texto in valor:
        if not _FACIAL.fullmatch(texto):
            raise ValueError("Valor facial con formato no válido.")
        facial = Decimal(texto)
        if facial <= 0 or facial in faciales:
            raise ValueError("Valor facial no positivo o repetido.")
        faciales.add(facial)
    return frozenset(faciales)


def validar(clave: str, valor: object) -> None:
    """Formato, sin base de datos; lo usa la conversión estricta de E0-09."""
    if clave == CLAVE:
        leer(valor)


def billetes_activos(
    conn: Connection, faciales: frozenset[Decimal]
) -> dict[int, Decimal]:
    """IdDenominacion → valor de los billetes activos del catálogo con esos valores."""
    if not faciales:
        return {}
    filas = conn.execute(
        text("""
            SELECT IdDenominacion, Valor FROM Catalogo.Denominacion
            WHERE TipoPieza = 'Billete' AND Estado = 'A' AND Valor IN :valores
        """).bindparams(bindparam("valores", expanding=True)),
        {"valores": sorted(faciales)},
    ).mappings()
    return {int(f["IdDenominacion"]): Decimal(str(f["Valor"])) for f in filas}


def faltantes(conn: Connection, faciales: frozenset[Decimal]) -> list[Decimal]:
    """Valores de la lista que no son un billete activo del catálogo."""
    presentes = set(billetes_activos(conn, faciales).values())
    return sorted(f for f in faciales if f not in presentes)
