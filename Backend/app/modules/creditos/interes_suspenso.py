"""Reconstrucci?n de la imputaci?n hist?rica de las cuentas de orden C08."""

from datetime import date
from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema


def _inconsistente():
    return problema(
        409,
        "DEVENGO_CARTERA_NO_CONCILIADA",
        "No fue posible conciliar los movimientos hist?ricos de inter?s suspendido.",
    )


def saldo_previo_fifo(
    saldo_inicial: Decimal, movimientos: list[tuple[int, int | None, Decimal]]
) -> Decimal:
    saldo = saldo_inicial
    aplicaciones: dict[int, tuple[Decimal, Decimal]] = {}
    for asiento, original, monto in movimientos:
        if original is None:
            if asiento in aplicaciones or monto <= 0:
                raise _inconsistente()
            anterior = min(saldo, monto)
            aplicaciones[asiento] = (monto, anterior)
            saldo -= anterior
        else:
            devuelto = aplicaciones.pop(original, None)
            if devuelto is None or monto != -devuelto[0]:
                raise _inconsistente()
            saldo += devuelto[1]
    return saldo


def saldo_fifo_orden(
    conn: Connection,
    *,
    credito: int,
    codigo_plantilla: str,
    asiento_suspension: int,
    cuenta_orden: int,
    fecha: date,
    saldo_inicial: Decimal,
    asiento_limite: int | None = None,
) -> Decimal:
    """Aplica primero el saldo m?s antiguo y conserva la imputaci?n de cada espejo."""
    historico = conn.execute(
        text("""
        WITH Pagos AS (
            SELECT DISTINCT a.IdAsientoContable
            FROM Credito.CreditoCuota q
            JOIN Credito.CreditoCuotaPago p ON p.IdCuota=q.IdCuota
            JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=p.IdTransaccion
              AND a.ClaveEventoContable=CONCAT('CRE-PAGO:',p.IdTransaccion)
            JOIN Contabilidad.PlantillaAsiento pa ON pa.IdPlantillaAsiento=a.IdPlantillaAsiento
            WHERE q.IdCredito=:credito AND pa.CodigoPlantilla=:plantilla
              AND  a.IdAsientoContable>:desde
              AND (:hasta IS NULL OR a.IdAsientoContable<:hasta)
        ), Asientos AS (
            SELECT IdAsientoContable,CAST(NULL AS int) AS Original FROM Pagos
            UNION ALL
            SELECT a.IdAsientoContable,a.IdAsientoReversion FROM Contabilidad.AsientoContable a
            JOIN Pagos p ON p.IdAsientoContable=a.IdAsientoReversion
            WHERE :hasta IS NULL OR a.IdAsientoContable<:hasta
        )
        SELECT i.IdAsientoContable,i.Original,
               SUM(CASE m.TipoMovimiento WHEN 'CREDITO' THEN m.Monto ELSE -m.Monto END) AS Monto
        FROM Asientos i JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=i.IdAsientoContable
        JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=i.IdAsientoContable
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=a.IdFechaContable
        WHERE m.IdCuentaContable=:cuenta AND f.Fecha<=:fecha AND a.Estado IN ('CONTABILIZADO','REVERSADO')
        GROUP BY i.IdAsientoContable,i.Original
        ORDER BY i.IdAsientoContable
        """),
        {
            "credito": credito,
            "plantilla": codigo_plantilla,
            "desde": asiento_suspension,
            "hasta": asiento_limite,
            "cuenta": cuenta_orden,
            "fecha": fecha,
        },
    ).all()
    return saldo_previo_fifo(
        saldo_inicial,
        [(fila.IdAsientoContable, fila.Original, fila.Monto) for fila in historico],
    )
