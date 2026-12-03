"""E4-09 (#506) · SQL del Seguro de Depósitos. Solo lectura, consultas parametrizadas.

Definiciones tomadas de los datos, no del código:
- Depósitos sujetos al seguro: cuentas de los tipos de producto que tienen la clase
  contable DEPOSITO_NO_CUBIERTO (E3-05: ahorro y corriente, entre otros).
- Cuenta de la contribución por pagar: las cuentas que acredita la plantilla vigente
  CON_PRIMA_SEGURO_DEPOSITOS (hoy 25059015).
- Cuentas de no cubiertos: las asignadas a la clase DEPOSITO_NO_CUBIERTO (hoy 740405).

Los asientos se cuentan como el mayor: CONTABILIZADO y REVERSADO (el reverso tiene su
propio asiento).
"""

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text

PLANTILLA_PRIMA = "CON_PRIMA_SEGURO_DEPOSITOS"
ROL_NO_CUBIERTO = "DEPOSITO_NO_CUBIERTO"


def ultimo_dia_contable(conn: Connection, desde: date, hasta: date) -> date | None:
    """El último día contable del mes: la fecha de corte del cálculo."""
    return conn.execute(
        text(
            """
            SELECT MAX(Fecha) FROM Contabilidad.FechaContable
            WHERE EsDiaContable = 1 AND Fecha BETWEEN :desde AND :hasta
            """
        ),
        {"desde": desde, "hasta": hasta},
    ).scalar()


def contribucion_pendiente(
    conn: Connection, desde: date, hasta: date
) -> Decimal | None:
    """Contribución de meses anteriores sin pagar al terminar el mes.

    Créditos a la cuenta de la contribución con fecha anterior al mes, menos los débitos
    (pagos) hasta el fin del mes. None si no hay plantilla vigente de la prima (no se
    sabe qué cuenta revisar).
    """
    fila = (
        conn.execute(
            text(
                """
                WITH cuentas AS (
                    SELECT DISTINCT d.IdCuentaContable
                    FROM Contabilidad.PlantillaAsiento AS p
                    JOIN Contabilidad.PlantillaAsientoDetalle AS d
                      ON d.IdPlantillaAsiento = p.IdPlantillaAsiento
                    WHERE p.CodigoPlantilla = :plantilla AND p.Estado = 1
                      AND p.VigenciaDesde <= :hasta
                      AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta >= :hasta)
                      AND d.TipoMovimiento = 'CREDITO' AND d.IdCuentaContable IS NOT NULL
                )
                SELECT (SELECT COUNT(*) FROM cuentas) AS cuentas,
                       ISNULL(SUM(CASE WHEN m.TipoMovimiento = 'CREDITO'
                                        AND a.FechaAsiento < :desde
                                       THEN m.Monto ELSE 0 END), 0)
                     - ISNULL(SUM(CASE WHEN m.TipoMovimiento = 'DEBITO'
                                       THEN m.Monto ELSE 0 END), 0) AS pendiente
                FROM Contabilidad.MovimientosContables AS m
                JOIN Contabilidad.AsientoContable AS a
                  ON a.IdAsientoContable = m.IdAsientoContable
                WHERE m.IdCuentaContable IN (SELECT IdCuentaContable FROM cuentas)
                  AND a.Estado IN ('CONTABILIZADO', 'REVERSADO')
                  AND a.FechaAsiento <= :hasta
                """
            ),
            {"plantilla": PLANTILLA_PRIMA, "desde": desde, "hasta": hasta},
        )
        .mappings()
        .one()
    )
    if not fila["cuentas"]:
        return None
    return Decimal(fila["pendiente"] or 0)


def depositos_por_cliente(conn: Connection, corte: date) -> list[dict[str, Any]]:
    """Saldo de los depósitos sujetos al seguro de cada cliente al final del día `corte`.

    El saldo al corte es el saldo actual menos el efecto (SaldoPosterior -
    SaldoAnterior) de los movimientos con fecha contable posterior. Solo suman las
    cuentas con saldo positivo (un sobregiro no es un depósito).
    """
    filas = conn.execute(
        text(
            """
            WITH sujetas AS (
                SELECT c.IdCuenta, c.IdCliente, c.Saldo
                FROM Cuentas.Cuenta AS c
                LEFT JOIN ProductosFinancieros.SubProducto AS sp
                       ON sp.IdSubProducto = c.IdSubProducto
                JOIN ProductosFinancieros.Producto AS p
                  ON p.IdProducto = COALESCE(c.IdProducto, sp.IdProducto)
                WHERE EXISTS (
                    SELECT 1 FROM Contabilidad.ClaseCuentaProducto AS k
                    WHERE k.IdTipoProducto = p.IdTipoProducto
                      AND k.CodigoRol = :rol AND k.Estado = 'A')
            ),
            posteriores AS (
                SELECT mt.IdCuenta, SUM(mt.SaldoPosterior - mt.SaldoAnterior) AS efecto
                FROM Cuentas.MovimientoTransaccion AS mt
                JOIN Contabilidad.FechaContable AS f
                  ON f.IdFechaContable = mt.IdFechaContable
                WHERE f.Fecha > :corte
                  AND mt.IdCuenta IN (SELECT IdCuenta FROM sujetas)
                GROUP BY mt.IdCuenta
            ),
            al_corte AS (
                SELECT s.IdCliente, s.Saldo - ISNULL(po.efecto, 0) AS saldo
                FROM sujetas AS s
                LEFT JOIN posteriores AS po ON po.IdCuenta = s.IdCuenta
            )
            SELECT IdCliente AS id_cliente, COUNT(*) AS cuentas, SUM(saldo) AS saldo
            FROM al_corte
            WHERE saldo > 0
            GROUP BY IdCliente
            ORDER BY IdCliente
            """
        ),
        {"rol": ROL_NO_CUBIERTO, "corte": corte},
    ).mappings()
    return [
        {
            "id_cliente": int(f["id_cliente"]),
            "cuentas": int(f["cuentas"]),
            "saldo": Decimal(f["saldo"]),
        }
        for f in filas
    ]


def saldo_no_cubiertos(conn: Connection, antes_de: date) -> Decimal:
    """Saldo contable (acreedor) de las cuentas de no cubiertos con asientos anteriores
    a `antes_de`: el saldo antes del ajuste del mes."""
    valor = conn.execute(
        text(
            """
            SELECT ISNULL(SUM(CASE WHEN m.TipoMovimiento = 'CREDITO'
                                   THEN m.Monto ELSE -m.Monto END), 0)
            FROM Contabilidad.MovimientosContables AS m
            JOIN Contabilidad.AsientoContable AS a
              ON a.IdAsientoContable = m.IdAsientoContable
            WHERE a.Estado IN ('CONTABILIZADO', 'REVERSADO')
              AND a.FechaAsiento < :antes_de
              AND m.IdCuentaContable IN (
                  SELECT v.IdCuentaContable
                  FROM Contabilidad.CuentaProducto AS v
                  JOIN Contabilidad.ClaseCuentaProducto AS k ON k.IdClase = v.IdClase
                  WHERE k.CodigoRol = :rol AND v.Estado = 'A')
            """
        ),
        {"rol": ROL_NO_CUBIERTO, "antes_de": antes_de},
    ).scalar()
    return Decimal(valor or 0)


def asientos_por_clave(
    conn: Connection, clave_prima: str, clave_no_cubiertos: str
) -> dict[str, dict[str, Any]]:
    """Asientos ya registrados con esas claves de evento (el paso es idempotente)."""
    filas = conn.execute(
        text(
            """
            SELECT ClaveEventoContable AS clave, IdAsientoContable AS id_asiento,
                   NumeroAsiento AS numero_asiento, Estado AS estado
            FROM Contabilidad.AsientoContable
            WHERE ClaveEventoContable IN (:clave_prima, :clave_no_cubiertos)
            """
        ),
        {"clave_prima": clave_prima, "clave_no_cubiertos": clave_no_cubiertos},
    ).mappings()
    return {f["clave"]: dict(f) for f in filas}
