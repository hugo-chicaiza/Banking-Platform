"""ATM-07: últimos movimientos de una cuenta de la sesión (solo lectura)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, Money
from app.modules.atm.session import SesionATM

LIMITE_MAXIMO = 10


class AtmMovimiento(CamelModel):
    id_movimiento: int
    id_transaccion: int
    numero_comprobante: str
    tipo_transaccion: str
    tipo_movimiento: Literal["C", "D"]
    rol_cuenta: str | None = None
    monto: Money
    saldo_anterior: Money
    saldo_posterior: Money
    fecha_contable: date | None = None
    fecha_hora_sistema: datetime
    id_canal: int


def ultimos(
    conn: Connection, sesion: SesionATM, id_cuenta: int, limite: int
) -> list[AtmMovimiento]:
    """Solo cuentas de la sesión (404 sin revelar otras); el más reciente primero."""
    if id_cuenta not in sesion.cuentas:
        raise problema(404, "CUENTA_NO_ENCONTRADA", "La cuenta no está disponible.")
    filas = conn.execute(
        text(
            "SELECT TOP (:limite) m.IdMovimiento, m.IdTransaccion, "
            "t.NumeroComprobante, t.TipoTransaccion, m.TipoMovimiento, m.RolCuenta, "
            "m.Monto, m.SaldoAnterior, m.SaldoPosterior, f.Fecha AS FechaContable, "
            "m.FechaHoraSistema, t.IdCanal "
            "FROM Cuentas.MovimientoTransaccion m "
            "JOIN Transacciones.Transaccion t ON t.IdTransaccion = m.IdTransaccion "
            "LEFT JOIN Contabilidad.FechaContable f ON f.IdFechaContable = m.IdFechaContable "
            "WHERE m.IdCuenta = :cuenta "
            "ORDER BY m.FechaHoraSistema DESC, m.IdMovimiento DESC"
        ),
        {"limite": min(max(limite, 1), LIMITE_MAXIMO), "cuenta": id_cuenta},
    ).mappings()
    return [
        AtmMovimiento(
            id_movimiento=f["IdMovimiento"],
            id_transaccion=f["IdTransaccion"],
            numero_comprobante=str(f["NumeroComprobante"]).strip(),
            tipo_transaccion=f["TipoTransaccion"],
            tipo_movimiento=str(f["TipoMovimiento"]).strip(),  # type: ignore[arg-type]
            rol_cuenta=f["RolCuenta"],
            monto=Decimal(str(f["Monto"])),
            saldo_anterior=Decimal(str(f["SaldoAnterior"])),
            saldo_posterior=Decimal(str(f["SaldoPosterior"])),
            fecha_contable=f["FechaContable"],
            fecha_hora_sistema=f["FechaHoraSistema"],
            id_canal=f["IdCanal"],
        )
        for f in filas
    ]
