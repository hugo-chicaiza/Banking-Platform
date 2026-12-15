"""Datos históricos y acumulados del interés de ahorros."""

from datetime import date
from decimal import Decimal

from sqlalchemy import Connection, text


def instalado(conn: Connection) -> bool:
    return bool(
        conn.execute(text("SELECT OBJECT_ID(N'Cuentas.InteresDia',N'U')")).scalar()
    )


def rango_procesado(conn: Connection) -> tuple[date | None, date | None]:
    fila = conn.execute(
        text("SELECT MIN(Fecha), MAX(Fecha) FROM Cuentas.InteresDia")
    ).one()
    return fila[0], fila[1]


def cuenta(conn: Connection, id_cuenta: int, agencia: str):
    return conn.execute(
        text("""
            SELECT c.IdCuenta, c.IdSubProducto, c.Estado, c.FechaActivacion,
                   RTRIM(c.IdAgencia) AS Agencia, p.TipoCuenta
            FROM Cuentas.Cuenta c
            JOIN ProductosFinancieros.Producto p ON p.IdProducto=c.IdProducto
            WHERE c.IdCuenta=:cuenta AND c.IdAgencia=:agencia
        """),
        {"cuenta": id_cuenta, "agencia": agencia},
    ).one_or_none()


def al_corte(conn: Connection, fecha: date):
    """Reconstruye saldo y subproducto con los movimientos y eventos fechados.

    La activación es UTC. El cierre registra la hora de Ecuador. Los movimientos
    corresponden a su fecha contable, aunque se hayan confirmado otro día.
    """
    return conn.execute(
        text("""
            SELECT c.IdCuenta, RTRIM(c.IdAgencia) AS Agencia, c.IdSubProducto AS SubproductoActual,
                   CASE WHEN cambio.IdCuentaEvento IS NULL THEN c.IdSubProducto
                        WHEN CHARINDEX(' a ',cambio.Detalle)>13 THEN
                             TRY_CONVERT(int,SUBSTRING(cambio.Detalle,13,CHARINDEX(' a ',cambio.Detalle)-13))
                   END AS Subproducto,
                   COALESCE(anterior.SaldoPosterior, posterior.SaldoAnterior, c.Saldo) AS Saldo
            FROM Cuentas.Cuenta c WITH (HOLDLOCK)
            JOIN ProductosFinancieros.Producto p ON p.IdProducto=c.IdProducto
            OUTER APPLY (
                SELECT TOP (1) m.SaldoPosterior
                FROM Cuentas.MovimientoTransaccion m
                JOIN Contabilidad.FechaContable f ON f.IdFechaContable=m.IdFechaContable
                WHERE m.IdCuenta=c.IdCuenta AND f.Fecha<=:fecha
                ORDER BY f.Fecha DESC,m.IdMovimiento DESC
            ) anterior
            OUTER APPLY (
                SELECT TOP (1) m.SaldoAnterior
                FROM Cuentas.MovimientoTransaccion m
                JOIN Contabilidad.FechaContable f ON f.IdFechaContable=m.IdFechaContable
                WHERE m.IdCuenta=c.IdCuenta AND f.Fecha>:fecha
                ORDER BY f.Fecha,m.IdMovimiento
            ) posterior
            OUTER APPLY (
                SELECT TOP (1) e.IdCuentaEvento,e.Detalle
                FROM Cuentas.CuentaEvento e
                WHERE e.IdCuenta=c.IdCuenta AND e.TipoEvento='CambioSubProducto'
                  AND e.FechaEvento>=DATEADD(hour,5,DATEADD(day,1,CAST(:fecha AS datetime2)))
                ORDER BY e.FechaEvento,e.IdCuentaEvento
            ) cambio
            WHERE p.TipoCuenta='Ahorro'
              AND c.FechaActivacion<DATEADD(hour,5,DATEADD(day,1,CAST(:fecha AS datetime2)))
              AND (c.Estado IN ('Activa','Inactiva','Bloqueada')
                   OR (c.Estado='Cerrada' AND CONVERT(date,c.FechaCierre)>:fecha))
            ORDER BY c.IdCuenta
        """),
        {"fecha": fecha},
    ).all()


def pendientes(conn: Connection, fecha: date, id_cuenta: int | None = None):
    """Saldo exacto y contable por auxiliar, descontando capitalizaciones efectivas."""
    return conn.execute(
        text("""
            WITH saldos AS (
                SELECT IdCuenta,IdPasivo,Interes AS Exacto,Contabilizado AS Contabilizado
                FROM Cuentas.InteresDevengado
                WHERE Fecha<=:fecha AND (:cuenta IS NULL OR IdCuenta=:cuenta)
                UNION ALL
                SELECT p.IdCuenta,d.IdPasivo,-d.Monto,-d.Monto
                FROM Cuentas.InteresCapitalizacion p
                JOIN Cuentas.InteresCapitalizacionDetalle d ON d.IdCapitalizacion=p.IdCapitalizacion
                WHERE p.FechaCorte<=:fecha AND (:cuenta IS NULL OR p.IdCuenta=:cuenta)
            )
            SELECT IdCuenta,IdPasivo,SUM(Exacto) AS Exacto,SUM(Contabilizado) AS Contabilizado
            FROM saldos
            GROUP BY IdCuenta,IdPasivo
        """),
        {"fecha": fecha, "cuenta": id_cuenta},
    ).all()


def guardar_dia(conn: Connection, fecha: date, id_contable: int) -> None:
    conn.execute(
        text(
            "INSERT Cuentas.InteresDia(Fecha,IdFechaContable) VALUES (:fecha,:contable)"
        ),
        {"fecha": fecha, "contable": id_contable},
    )


def guardar_devengos(conn: Connection, filas: list[dict]) -> None:
    if filas:
        conn.execute(
            text("""
                INSERT Cuentas.InteresDevengado
                    (IdCuenta,Fecha,IdCondicion,IdSubProducto,IdPasivo,SaldoBase,Tasa,Interes,Contabilizado,IdAsiento)
                VALUES (:cuenta,:fecha,:condicion,:subproducto,:pasivo,:saldo,:tasa,:interes,:contabilizado,:asiento)
            """),
            filas,
        )


def guardar_pago(
    conn: Connection,
    cuenta_id: int,
    fecha: date,
    id_contable: int,
    transaccion: int | None,
    asiento: int,
    retencion: Decimal,
    pasivos: dict[int, Decimal],
) -> int:
    id_pago = conn.execute(
        text("""
            INSERT Cuentas.InteresCapitalizacion
                (IdCuenta,FechaCorte,IdFechaContable,IdTransaccion,IdAsiento,Bruto,Retencion)
            OUTPUT INSERTED.IdCapitalizacion
            VALUES (:cuenta,:fecha,:contable,:transaccion,:asiento,:bruto,:retencion)
        """),
        {
            "cuenta": cuenta_id,
            "fecha": fecha,
            "contable": id_contable,
            "transaccion": transaccion,
            "asiento": asiento,
            "bruto": sum(pasivos.values()),
            "retencion": retencion,
        },
    ).scalar_one()
    conn.execute(
        text("""
            INSERT Cuentas.InteresCapitalizacionDetalle(IdCapitalizacion,IdPasivo,Monto)
            VALUES (:pago,:pasivo,:monto)
        """),
        [
            {"pago": id_pago, "pasivo": pasivo, "monto": monto}
            for pasivo, monto in pasivos.items()
        ],
    )
    return id_pago


def periodos(conn: Connection, cuenta_id: int):
    return conn.execute(
        text("""
            WITH movimientos AS (
                SELECT DATEFROMPARTS(YEAR(Fecha),MONTH(Fecha),1) AS Periodo,
                       Interes AS Devengado,CAST(0 AS decimal(18,2)) AS Bruto,
                       CAST(0 AS decimal(18,2)) AS Retencion
                FROM Cuentas.InteresDevengado WHERE IdCuenta=:cuenta
                UNION ALL
                SELECT DATEFROMPARTS(YEAR(FechaCorte),MONTH(FechaCorte),1),0,Bruto,Retencion
                FROM Cuentas.InteresCapitalizacion WHERE IdCuenta=:cuenta
            )
            SELECT TOP (24) Periodo,SUM(Devengado) AS Devengado,
                   SUM(Bruto) AS Bruto,SUM(Retencion) AS Retencion
            FROM movimientos GROUP BY Periodo ORDER BY Periodo DESC
        """),
        {"cuenta": cuenta_id},
    ).all()
