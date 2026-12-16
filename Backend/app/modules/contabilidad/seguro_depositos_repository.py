"""E4-09 (#506) · SQL del Seguro de Depósitos. Solo lectura, consultas parametrizadas.

Definiciones tomadas de los datos, no del código:
- Depósitos sujetos al seguro: cuentas de los tipos de producto que tienen la clase
  contable DEPOSITO_NO_CUBIERTO (E3-05: hoy ahorro, corriente y depósito a plazo).
- Cuenta de la contribución por pagar: las cuentas que acredita la plantilla
  CON_PRIMA_SEGURO_DEPOSITOS en sus versiones aprobadas (hoy 25059015).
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


def agencia_matriz(conn: Connection) -> str | None:
    """La agencia de los asientos del mes: la matriz activa."""
    return conn.execute(
        text(
            """
            SELECT TOP (1) IdAgencia FROM Organizacion.Agencia
            WHERE TipoAgencia = 'Matriz' AND Estado = 'A'
            ORDER BY IdAgencia
            """
        )
    ).scalar()


def movimientos_contribucion(
    conn: Connection, hasta: date
) -> list[dict[str, Any]] | None:
    """Créditos y débitos de la cuenta de la contribución hasta `hasta`, por fecha.

    La cuenta es la que acredita cualquier versión aprobada de la plantilla de la prima,
    sin mirar su vigencia: un mes anterior a la plantilla también se revisa (sin
    movimientos, queda en cero). None si la plantilla no existe o no está aprobada.
    """
    cuentas = conn.execute(
        text(
            """
            SELECT COUNT(DISTINCT d.IdCuentaContable)
            FROM Contabilidad.PlantillaAsiento AS p
            JOIN Contabilidad.PlantillaAsientoDetalle AS d
              ON d.IdPlantillaAsiento = p.IdPlantillaAsiento
            WHERE p.CodigoPlantilla = :plantilla AND p.Estado = 1
              AND d.TipoMovimiento = 'CREDITO' AND d.IdCuentaContable IS NOT NULL
            """
        ),
        {"plantilla": PLANTILLA_PRIMA},
    ).scalar()
    if not cuentas:
        return None
    filas = conn.execute(
        text(
            """
            WITH cuentas AS (
                SELECT DISTINCT d.IdCuentaContable
                FROM Contabilidad.PlantillaAsiento AS p
                JOIN Contabilidad.PlantillaAsientoDetalle AS d
                  ON d.IdPlantillaAsiento = p.IdPlantillaAsiento
                WHERE p.CodigoPlantilla = :plantilla AND p.Estado = 1
                  AND d.TipoMovimiento = 'CREDITO' AND d.IdCuentaContable IS NOT NULL
            )
            SELECT a.FechaAsiento AS fecha, m.TipoMovimiento AS tipo,
                   SUM(m.Monto) AS monto
            FROM Contabilidad.MovimientosContables AS m
            JOIN Contabilidad.AsientoContable AS a
              ON a.IdAsientoContable = m.IdAsientoContable
            WHERE m.IdCuentaContable IN (SELECT IdCuentaContable FROM cuentas)
              AND a.Estado IN ('CONTABILIZADO', 'REVERSADO')
              AND a.FechaAsiento <= :hasta
            GROUP BY a.FechaAsiento, m.TipoMovimiento
            ORDER BY a.FechaAsiento
            """
        ),
        {"plantilla": PLANTILLA_PRIMA, "hasta": hasta},
    ).mappings()
    return [
        {"fecha": f["fecha"], "tipo": f["tipo"], "monto": Decimal(f["monto"])}
        for f in filas
    ]


def depositos_por_cuenta(conn: Connection, corte: date) -> list[dict[str, Any]]:
    """Saldo de cada cuenta sujeta al seguro al final del día `corte`.

    El saldo al corte es el saldo actual menos el efecto (SaldoPosterior -
    SaldoAnterior) de los movimientos con fecha contable posterior. Solo vienen las
    cuentas con saldo positivo (un sobregiro no es un depósito).
    """
    filas = conn.execute(
        text(
            """
            WITH sujetas AS (
                SELECT c.IdCuenta, c.IdCliente, c.IdSubProducto, c.Saldo
                FROM Cuentas.Cuenta AS c
                JOIN ProductosFinancieros.Producto AS p ON p.IdProducto = c.IdProducto
                JOIN ProductosFinancieros.TipoProducto AS tp ON tp.IdTipoProducto=p.IdTipoProducto
                WHERE tp.Codigo<>'CERTIFICADO_APORTACION' AND EXISTS (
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
                SELECT s.IdCuenta, s.IdCliente, s.IdSubProducto,
                       s.Saldo - ISNULL(po.efecto, 0) AS saldo
                FROM sujetas AS s
                LEFT JOIN posteriores AS po ON po.IdCuenta = s.IdCuenta
            )
            SELECT IdCuenta AS id_cuenta, IdCliente AS id_cliente,
                   IdSubProducto AS id_subproducto, saldo
            FROM al_corte
            WHERE saldo > 0
            ORDER BY IdCliente, IdCuenta
            """
        ),
        {"rol": ROL_NO_CUBIERTO, "corte": corte},
    ).mappings()
    return [
        {
            "id_cuenta": int(f["id_cuenta"]),
            "id_cliente": int(f["id_cliente"]),
            "id_subproducto": int(f["id_subproducto"]),
            "saldo": Decimal(f["saldo"]),
        }
        for f in filas
    ]


def subproductos_sujetos(conn: Connection) -> list[int]:
    """Subproductos de los tipos de producto con la clase DEPOSITO_NO_CUBIERTO."""
    return [
        int(v)
        for v in conn.execute(
            text(
                """
                SELECT s.IdSubProducto
                FROM ProductosFinancieros.SubProducto AS s
                JOIN ProductosFinancieros.Producto AS p ON p.IdProducto = s.IdProducto
                JOIN ProductosFinancieros.TipoProducto AS tp ON tp.IdTipoProducto=p.IdTipoProducto
                WHERE tp.Codigo<>'CERTIFICADO_APORTACION' AND EXISTS (
                    SELECT 1 FROM Contabilidad.ClaseCuentaProducto AS k
                    WHERE k.IdTipoProducto = p.IdTipoProducto
                      AND k.CodigoRol = :rol AND k.Estado = 'A')
                ORDER BY s.IdSubProducto
                """
            ),
            {"rol": ROL_NO_CUBIERTO},
        ).scalars()
    ]


def saldos_no_cubiertos(conn: Connection, antes_de: date) -> dict[int, Decimal]:
    """Saldo contable (acreedor) de cada cuenta de no cubiertos con asientos anteriores
    a `antes_de`: el saldo antes del ajuste del mes."""
    filas = conn.execute(
        text(
            """
            SELECT m.IdCuentaContable AS cuenta,
                   SUM(CASE WHEN m.TipoMovimiento = 'CREDITO'
                            THEN m.Monto ELSE -m.Monto END) AS saldo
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
            GROUP BY m.IdCuentaContable
            """
        ),
        {"rol": ROL_NO_CUBIERTO, "antes_de": antes_de},
    ).mappings()
    return {int(f["cuenta"]): Decimal(f["saldo"] or 0) for f in filas}


def asientos_del_mes(
    conn: Connection, clave_prima: str, prefijo_no_cubiertos: str
) -> dict[str, dict[str, Any]]:
    """Asientos ya registrados con las claves de evento del mes (el paso es
    idempotente): la de la prima y las que empiezan con `prefijo_no_cubiertos`."""
    patron = prefijo_no_cubiertos.replace("[", "[[]").replace("_", "[_]") + "%"
    filas = conn.execute(
        text(
            """
            SELECT ClaveEventoContable AS clave, IdAsientoContable AS id_asiento,
                   NumeroAsiento AS numero_asiento, Estado AS estado
            FROM Contabilidad.AsientoContable
            WHERE ClaveEventoContable = :clave_prima
               OR ClaveEventoContable LIKE :patron
            """
        ),
        {"clave_prima": clave_prima, "patron": patron},
    ).mappings()
    return {f["clave"]: dict(f) for f in filas}
