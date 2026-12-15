"""El auxiliar saliente es una cuenta imputable exclusiva por agencia."""

from decimal import Decimal

from sqlalchemy import Connection, text


def instalada(conn: Connection) -> bool:
    return (
        conn.scalar(
            text("""
        SELECT OBJECT_ID(N'Transacciones.InterbancariaAuxiliar',N'U')
    """)
        )
        is not None
    )


def cuenta(conn: Connection, org: str, agencia: str, fecha) -> int | None:
    return conn.scalar(
        text("""
        SELECT t.IdCuentaContable FROM Transacciones.InterbancariaAuxiliar t WITH(HOLDLOCK)
        JOIN Contabilidad.CuentasContables c WITH(HOLDLOCK) ON c.IdCuentaContable=t.IdCuentaContable
        WHERE t.IdOrganizacion=:org AND t.IdAgencia=:agencia AND t.VigenciaDesde<=:fecha
          AND c.EsImputable=1 AND c.Estado=1 AND c.EsCuentaValuacion=0
        """),
        {"org": org, "agencia": agencia, "fecha": fecha},
    )


def tiene_movimientos_ajenos(
    conn: Connection, org: str, agencia: str, fecha, id_aux: int
) -> bool:
    return (
        conn.scalar(
            text("""
        SELECT TOP (1) 1
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
        WHERE m.IdCuentaContable=:aux AND (m.IdAgencia=:agencia OR m.IdAgencia IS NULL)
          AND a.Estado IN ('CONTABILIZADO','REVERSADO') AND a.FechaAsiento<=:fecha
          AND NOT EXISTS (
              SELECT 1 FROM Transacciones.InterbancariaEfecto e
              WHERE e.IdAsiento=m.IdAsientoContable AND e.IdOrganizacion=:org
                AND e.IdAgencia=m.IdAgencia AND e.Hito IN ('I01','I02','I03')
          )
        """),
            {"aux": id_aux, "org": org, "agencia": agencia, "fecha": fecha},
        )
        == 1
    )


def neto(lineas, id_cuenta: int) -> Decimal:
    return sum(
        (
            l["monto"] if l["lado"] == "CREDITO" else -l["monto"]
            for l in lineas
            if l["cuenta"] == id_cuenta
        ),
        Decimal(0),
    )
