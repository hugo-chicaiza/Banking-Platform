"""Conciliación de los auxiliares antes de cancelar la cartera original."""

from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema


def auxiliares_para_cancelacion(
    conn: Connection, id_credito: int, capital: Decimal
) -> dict[int, Decimal]:
    def inconsistente():
        return problema(
            409,
            "CARTERA_CANCELACION_NO_CONCILIADA",
            "El capital pendiente no coincide con los auxiliares del crédito.",
        )

    origen = conn.execute(
        text("""
            SELECT m.IdCuentaContable, SUM(m.Monto) AS Capital
            FROM Credito.CreditoDesembolso d WITH (HOLDLOCK)
            JOIN Contabilidad.AsientoContable a WITH (HOLDLOCK)
              ON a.IdTransaccion=d.IdTransaccionDesembolso
             AND a.ClaveEventoContable=CONCAT('CRE-DESEMBOLSO:',d.IdTransaccionDesembolso)
            JOIN Contabilidad.MovimientosContables m WITH (HOLDLOCK)
              ON m.IdAsientoContable=a.IdAsientoContable
            WHERE d.IdCredito=:credito AND d.Estado='DESEMBOLSADO'
              AND a.Estado='CONTABILIZADO' AND a.TotalDebito=a.TotalCredito
              AND m.TipoMovimiento='DEBITO'
              AND 1=(SELECT COUNT(*) FROM Credito.CreditoDesembolso d2 WITH (HOLDLOCK)
                     WHERE d2.IdCredito=d.IdCredito AND d2.Estado='DESEMBOLSADO')
            GROUP BY m.IdCuentaContable
        """),
        {"credito": id_credito},
    ).all()
    if not origen:
        raise inconsistente()

    pendientes = {int(fila.IdCuentaContable): Decimal(fila.Capital) for fila in origen}
    pagos = conn.execute(
        text("""
            SELECT p.IdTransaccion, SUM(p.Capital) AS Capital
            FROM Credito.CreditoCuotaPago p WITH (HOLDLOCK)
            JOIN Credito.CreditoCuota q WITH (HOLDLOCK) ON q.IdCuota=p.IdCuota
            WHERE q.IdCredito=:credito AND p.Capital>0
              AND NOT EXISTS (
                  SELECT 1 FROM Credito.CreditoCuotaPagoReverso r WITH (HOLDLOCK)
                  WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
              )
            GROUP BY p.IdTransaccion
        """),
        {"credito": id_credito},
    ).all()
    for pago in pagos:
        lineas = conn.execute(
            text("""
                SELECT m.IdCuentaContable, SUM(m.Monto) AS Capital
                FROM Contabilidad.AsientoContable a WITH (HOLDLOCK)
                JOIN Contabilidad.MovimientosContables m WITH (HOLDLOCK)
                  ON m.IdAsientoContable=a.IdAsientoContable
                WHERE a.IdTransaccion=:pago
                  AND a.ClaveEventoContable=CONCAT('CRE-PAGO:',:pago)
                  AND a.Estado='CONTABILIZADO' AND a.TotalDebito=a.TotalCredito
                  AND m.TipoMovimiento='CREDITO'
                GROUP BY m.IdCuentaContable
            """),
            {"pago": pago.IdTransaccion},
        ).all()
        capital_por_auxiliar = {
            int(linea.IdCuentaContable): Decimal(linea.Capital)
            for linea in lineas
            if int(linea.IdCuentaContable) in pendientes
        }
        if sum(capital_por_auxiliar.values(), Decimal(0)) != pago.Capital:
            raise inconsistente()
        for auxiliar, aplicado in capital_por_auxiliar.items():
            pendientes[auxiliar] -= aplicado
            if pendientes[auxiliar] < 0:
                raise inconsistente()

    if sum(pendientes.values(), Decimal(0)) != capital:
        raise inconsistente()
    return {auxiliar: monto for auxiliar, monto in pendientes.items() if monto > 0}
