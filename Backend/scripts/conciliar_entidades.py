"""Conciliación de conteos y saldos por cooperativa (AIS-I02.6). Solo lee.

    python -m scripts.conciliar_entidades

Por cada cooperativa activa: cuentas, saldo total, cuentas cuyo saldo no es la suma de
sus movimientos y asientos contabilizados descuadrados. Además, las columnas
`IdEntidad` que admiten filas sin cooperativa (debe no haber ninguna). Ejecutada antes
y después de un cambio de datos, las dos salidas deben coincidir.
"""

import sys
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import text

from app.core.database.db import get_engine
from app.core.database.entidad import Entidad, en_entidad, entidades_activas

_SIN_ENTIDAD = text(
    "SELECT COUNT(*) FROM sys.columns AS c "
    "JOIN sys.tables AS t ON t.object_id = c.object_id "
    "JOIN sys.extended_properties AS p ON p.class = 1 AND p.major_id = t.object_id "
    "AND p.minor_id = 0 AND p.name = N'multientidad' "
    "WHERE c.name = N'IdEntidad' AND c.is_nullable = 1 "
    "AND CONVERT(nvarchar(40), p.value) = N'Propia'"
)
_CUENTAS = text(
    "SELECT COUNT(*), ISNULL(SUM(Saldo), 0) FROM Cuentas.Cuenta WHERE IdEntidad = :e"
)
_SALDOS = text(
    "SELECT COUNT(*) FROM Cuentas.Cuenta AS c OUTER APPLY ("
    "SELECT ISNULL(SUM(CASE WHEN m.TipoMovimiento = 'C' THEN m.Monto "
    "ELSE -m.Monto END), 0) AS Neto FROM Cuentas.MovimientoTransaccion AS m "
    "WHERE m.IdCuenta = c.IdCuenta) AS s "
    "WHERE c.IdEntidad = :e AND c.Saldo <> s.Neto"
)
_ASIENTOS = text(
    "SELECT COUNT(*) FROM Contabilidad.AsientoContable WHERE IdEntidad = :e "
    "AND Estado = 'CONTABILIZADO' AND TotalDebito <> TotalCredito"
)


@dataclass(frozen=True)
class Conciliacion:
    cuentas: int
    saldo: Decimal
    saldos_distintos: int
    asientos_descuadrados: int


def sin_entidad() -> int:
    """Columnas de tablas propias que admiten filas sin cooperativa, en las dos bases."""
    total = 0
    for base in ("cooperativa", "seguridad"):
        with get_engine(base).connect() as conn:  # pyright: ignore[reportArgumentType]
            total += conn.execute(_SIN_ENTIDAD).scalar_one()
    return total


def conciliar(entidad: Entidad) -> Conciliacion:
    with en_entidad(entidad), get_engine("cooperativa").connect() as conn:
        de = {"e": entidad.id}
        cuentas, saldo = conn.execute(_CUENTAS, de).one()
        return Conciliacion(
            cuentas,
            saldo,
            conn.execute(_SALDOS, de).scalar_one(),
            conn.execute(_ASIENTOS, de).scalar_one(),
        )


def main() -> int:
    nulas = sin_entidad()
    print(f"columnas que admiten filas sin cooperativa: {nulas}")
    for entidad in entidades_activas():
        r = conciliar(entidad)
        print(
            f"cooperativa {entidad.id}: {r.cuentas} cuentas, saldo {r.saldo}, "
            f"{r.saldos_distintos} con saldo distinto de sus movimientos, "
            f"{r.asientos_descuadrados} asientos descuadrados"
        )
    return 1 if nulas else 0


if __name__ == "__main__":
    sys.exit(main())
