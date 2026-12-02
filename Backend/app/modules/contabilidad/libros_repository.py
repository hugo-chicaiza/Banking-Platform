"""E4-02 (#453, #454) · SQL del libro mayor y del balance de comprobación.

Solo cuentan los movimientos de asientos CONTABILIZADO y REVERSADO (el reverso es
otro asiento contabilizado con los montos invertidos: los dos se compensan). La fecha
de un movimiento es la FechaAsiento de su asiento; la agencia, la del movimiento.
Los importes salen como débitos y créditos crudos: el signo por naturaleza lo pone el
servicio. El nivel de una cuenta es LEN(CodigoCuenta) (1, 2, 4, 6, 8 o 10).
"""

from datetime import date
from typing import Any

from sqlalchemy import Connection, text


def cuenta(conn: Connection, id_cuenta: int) -> dict[str, Any] | None:
    """La cuenta con su naturaleza y si tiene hijas; None si no existe."""
    fila = (
        conn.execute(
            text(
                """
                SELECT c.IdCuentaContable AS id_cuenta_contable,
                       c.CodigoCuenta     AS codigo_cuenta,
                       c.NombreCuenta     AS nombre_cuenta,
                       c.Naturaleza       AS naturaleza,
                       CAST(CASE WHEN EXISTS (
                           SELECT 1 FROM Contabilidad.CuentasContables AS h
                           WHERE h.IdCuentaSuperior = c.IdCuentaContable
                       ) THEN 1 ELSE 0 END AS bit) AS es_grupo
                FROM Contabilidad.CuentasContables AS c
                WHERE c.IdCuentaContable = :id
                """
            ),
            {"id": id_cuenta},
        )
        .mappings()
        .first()
    )
    return dict(fila) if fila else None


def resumen_mayor(
    conn: Connection, id_cuenta: int, desde: date, hasta: date, agencia: str | None
) -> dict[str, Any]:
    """Totales del mayor de la cuenta y de todas sus descendientes: débitos y
    créditos anteriores a `desde` (saldo inicial), los del rango y cuántos
    movimientos hay en el rango."""
    fila = (
        conn.execute(
            text(
                """
                WITH arbol AS (
                    SELECT IdCuentaContable
                    FROM Contabilidad.CuentasContables
                    WHERE IdCuentaContable = :id
                    UNION ALL
                    SELECT h.IdCuentaContable
                    FROM Contabilidad.CuentasContables AS h
                    JOIN arbol AS t ON h.IdCuentaSuperior = t.IdCuentaContable
                )
                SELECT
                    ISNULL(SUM(CASE WHEN a.FechaAsiento < :desde
                                     AND m.TipoMovimiento = 'DEBITO'
                                    THEN m.Monto END), 0)      AS debitos_antes,
                    ISNULL(SUM(CASE WHEN a.FechaAsiento < :desde
                                     AND m.TipoMovimiento = 'CREDITO'
                                    THEN m.Monto END), 0)      AS creditos_antes,
                    ISNULL(SUM(CASE WHEN a.FechaAsiento >= :desde
                                     AND m.TipoMovimiento = 'DEBITO'
                                    THEN m.Monto END), 0)      AS debitos,
                    ISNULL(SUM(CASE WHEN a.FechaAsiento >= :desde
                                     AND m.TipoMovimiento = 'CREDITO'
                                    THEN m.Monto END), 0)      AS creditos,
                    COUNT(CASE WHEN a.FechaAsiento >= :desde THEN 1 END) AS total
                FROM Contabilidad.MovimientosContables AS m
                JOIN arbol AS t ON t.IdCuentaContable = m.IdCuentaContable
                JOIN Contabilidad.AsientoContable AS a
                  ON a.IdAsientoContable = m.IdAsientoContable
                WHERE a.Estado IN ('CONTABILIZADO', 'REVERSADO')
                  AND a.FechaAsiento <= :hasta
                  AND (:agencia IS NULL OR m.IdAgencia = :agencia)
                """
            ),
            {"id": id_cuenta, "desde": desde, "hasta": hasta, "agencia": agencia},
        )
        .mappings()
        .one()
    )
    return dict(fila)


def movimientos_mayor(
    conn: Connection,
    id_cuenta: int,
    desde: date,
    hasta: date,
    agencia: str | None,
    offset: int,
    limite: int,
) -> list[dict[str, Any]]:
    """Una página de movimientos del rango, en orden. `acumulado` (débitos −
    créditos desde el inicio del rango) se calcula con una ventana ANTES de
    OFFSET/FETCH: la página 2 continúa el saldo de la página 1."""
    filas = conn.execute(
        text(
            """
            WITH arbol AS (
                SELECT IdCuentaContable
                FROM Contabilidad.CuentasContables
                WHERE IdCuentaContable = :id
                UNION ALL
                SELECT h.IdCuentaContable
                FROM Contabilidad.CuentasContables AS h
                JOIN arbol AS t ON h.IdCuentaSuperior = t.IdCuentaContable
            )
            SELECT a.FechaAsiento          AS fecha_asiento,
                   a.IdAsientoContable     AS id_asiento_contable,
                   a.NumeroAsiento         AS numero_asiento,
                   a.Concepto              AS concepto,
                   c.CodigoCuenta          AS codigo_cuenta,
                   m.TipoMovimiento        AS tipo_movimiento,
                   m.Monto                 AS monto,
                   m.IdAgencia             AS id_agencia,
                   SUM(CASE WHEN m.TipoMovimiento = 'DEBITO' THEN m.Monto
                            ELSE -m.Monto END)
                       OVER (ORDER BY a.FechaAsiento, a.NumeroAsiento,
                                      m.IdMovimientoContable
                             ROWS UNBOUNDED PRECEDING) AS acumulado
            FROM Contabilidad.MovimientosContables AS m
            JOIN arbol AS t ON t.IdCuentaContable = m.IdCuentaContable
            JOIN Contabilidad.CuentasContables AS c
              ON c.IdCuentaContable = m.IdCuentaContable
            JOIN Contabilidad.AsientoContable AS a
              ON a.IdAsientoContable = m.IdAsientoContable
            WHERE a.Estado IN ('CONTABILIZADO', 'REVERSADO')
              AND a.FechaAsiento BETWEEN :desde AND :hasta
              AND (:agencia IS NULL OR m.IdAgencia = :agencia)
            ORDER BY a.FechaAsiento, a.NumeroAsiento, m.IdMovimientoContable
            OFFSET :offset ROWS FETCH NEXT :limite ROWS ONLY
            """
        ),
        {
            "id": id_cuenta,
            "desde": desde,
            "hasta": hasta,
            "agencia": agencia,
            "offset": offset,
            "limite": limite,
        },
    ).mappings()
    return [dict(f) for f in filas]


def balance(
    conn: Connection, desde: date, hasta: date, agencia: str | None, nivel: int
) -> list[dict[str, Any]]:
    """Débitos y créditos por cuenta al nivel pedido: cada movimiento se asigna a
    su ancestro más profundo cuyo código no pasa de `nivel` dígitos (si la cuenta ya
    es de ese nivel o menos, a sí misma). Así un movimiento cargado en una cuenta de
    grupo (#457) queda en esa cuenta y la suma de débitos sigue igual a la de
    créditos. Solo cuentas con movimientos hasta `hasta`."""
    filas = conn.execute(
        text(
            """
            WITH ancestros AS (
                SELECT IdCuentaContable AS IdCuenta,
                       IdCuentaContable AS IdAncestro,
                       IdCuentaSuperior AS IdSiguiente
                FROM Contabilidad.CuentasContables
                UNION ALL
                SELECT x.IdCuenta, p.IdCuentaContable, p.IdCuentaSuperior
                FROM ancestros AS x
                JOIN Contabilidad.CuentasContables AS p
                  ON p.IdCuentaContable = x.IdSiguiente
            ),
            destino AS (
                SELECT IdCuenta, IdAncestro
                FROM (
                    SELECT x.IdCuenta, x.IdAncestro,
                           ROW_NUMBER() OVER (PARTITION BY x.IdCuenta
                                              ORDER BY LEN(c.CodigoCuenta) DESC) AS orden
                    FROM ancestros AS x
                    JOIN Contabilidad.CuentasContables AS c
                      ON c.IdCuentaContable = x.IdAncestro
                    WHERE LEN(c.CodigoCuenta) <= :nivel
                ) AS candidatos
                WHERE orden = 1
            ),
            movs AS (
                SELECT d.IdAncestro,
                       CASE WHEN a.FechaAsiento < :desde THEN 1 ELSE 0 END AS antes,
                       m.TipoMovimiento,
                       m.Monto
                FROM Contabilidad.MovimientosContables AS m
                JOIN Contabilidad.AsientoContable AS a
                  ON a.IdAsientoContable = m.IdAsientoContable
                JOIN destino AS d ON d.IdCuenta = m.IdCuentaContable
                WHERE a.Estado IN ('CONTABILIZADO', 'REVERSADO')
                  AND a.FechaAsiento <= :hasta
                  AND (:agencia IS NULL OR m.IdAgencia = :agencia)
            )
            SELECT c.IdCuentaContable   AS id_cuenta_contable,
                   c.CodigoCuenta       AS codigo_cuenta,
                   c.NombreCuenta       AS nombre_cuenta,
                   c.Naturaleza         AS naturaleza,
                   LEN(c.CodigoCuenta)  AS nivel,
                   SUM(CASE WHEN movs.antes = 1 AND movs.TipoMovimiento = 'DEBITO'
                            THEN movs.Monto ELSE 0 END)  AS debitos_antes,
                   SUM(CASE WHEN movs.antes = 1 AND movs.TipoMovimiento = 'CREDITO'
                            THEN movs.Monto ELSE 0 END)  AS creditos_antes,
                   SUM(CASE WHEN movs.antes = 0 AND movs.TipoMovimiento = 'DEBITO'
                            THEN movs.Monto ELSE 0 END)  AS debitos,
                   SUM(CASE WHEN movs.antes = 0 AND movs.TipoMovimiento = 'CREDITO'
                            THEN movs.Monto ELSE 0 END)  AS creditos
            FROM movs
            JOIN Contabilidad.CuentasContables AS c
              ON c.IdCuentaContable = movs.IdAncestro
            GROUP BY c.IdCuentaContable, c.CodigoCuenta, c.NombreCuenta, c.Naturaleza
            ORDER BY c.CodigoCuenta
            """
        ),
        {"desde": desde, "hasta": hasta, "agencia": agencia, "nivel": nivel},
    ).mappings()
    return [dict(f) for f in filas]
