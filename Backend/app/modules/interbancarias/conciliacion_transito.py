"""Concilia el auxiliar de tránsito al cierre contable, con evidencia por efecto."""

from decimal import Decimal

from sqlalchemy import Connection, Engine, text

from app.modules.interbancarias import transito
from app.modules.transacciones import nucleo

_CIERRE = text("""
    SELECT f.IdFechaContable FROM Contabilidad.FechaContable f
    JOIN Contabilidad.CierreDiario c WITH(HOLDLOCK) ON c.IdFechaContable=f.IdFechaContable
    WHERE f.Fecha=:fecha AND c.Estado='CERRADO'
""")
_ABIERTAS = text("""
    SELECT r.IdRecibida,r.Monto FROM Transacciones.TransferenciaRecibida r
    JOIN Transacciones.InterbancariaEfecto i ON i.IdRecibida=r.IdRecibida AND i.Hito='I05'
    JOIN Contabilidad.FechaContable f ON f.IdFechaContable=i.IdFechaContable
    WHERE r.IdOrganizacion=:org AND r.IdAgencia=:agencia AND f.Fecha<=:fecha
      AND NOT EXISTS (
        SELECT 1 FROM Transacciones.InterbancariaEfecto fin
        JOIN Contabilidad.FechaContable d ON d.IdFechaContable=fin.IdFechaContable
        WHERE fin.IdRecibida=r.IdRecibida AND fin.Etapa='Resolucion' AND d.Fecha<=:fecha
      )
""")
_AUXILIAR = text("""
    SELECT COALESCE(SUM(CASE WHEN m.TipoMovimiento=:lado THEN m.Monto ELSE -m.Monto END),0)
    FROM Contabilidad.MovimientosContables m
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    WHERE m.IdCuentaContable=:aux AND m.IdAgencia=:agencia
      AND a.Estado IN ('CONTABILIZADO','REVERSADO') AND a.FechaAsiento<=:fecha
""")
_AJENAS = text("""
    SELECT DISTINCT m.IdAsientoContable AS IdAsiento
    FROM Contabilidad.MovimientosContables m
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
    WHERE m.IdCuentaContable=:aux AND (m.IdAgencia=:agencia OR m.IdAgencia IS NULL)
      AND a.Estado IN ('CONTABILIZADO','REVERSADO') AND a.FechaAsiento<=:fecha
      AND NOT EXISTS (
        SELECT 1 FROM Transacciones.InterbancariaEfecto e
        WHERE e.IdAsiento=m.IdAsientoContable AND e.IdOrganizacion=:org AND e.IdAgencia=m.IdAgencia
          AND e.Hito IN ('I05','I06A','I06D')
      )
""")
_ANOMALIAS = text("""
    SELECT e.IdRecibida,e.IdAsiento
    FROM Transacciones.InterbancariaEfecto e
    JOIN Transacciones.TransferenciaRecibida r ON r.IdRecibida=e.IdRecibida
    JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
    JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=e.IdAsiento
    LEFT JOIN Transacciones.InterbancariaResolucion res
      ON e.Etapa='Resolucion' AND res.Correlacion=e.Correlacion AND res.IdRecibida=e.IdRecibida
    OUTER APPLY (
        SELECT COALESCE(SUM(CASE WHEN m.TipoMovimiento=:lado THEN m.Monto ELSE -m.Monto END),0) AS Neto
        FROM Contabilidad.MovimientosContables m
        WHERE m.IdAsientoContable=e.IdAsiento AND m.IdAgencia=e.IdAgencia AND m.IdCuentaContable=:aux
    ) m
    WHERE e.IdOrganizacion=:org AND e.IdAgencia=:agencia AND f.Fecha<=:fecha
      AND e.Hito IN ('I05','I06A','I06D')
      AND (a.Estado<>'CONTABILIZADO' OR a.FechaAsiento<>f.Fecha OR a.IdFechaContable<>e.IdFechaContable
           OR m.Neto<>CASE WHEN e.Hito='I05' THEN r.Monto ELSE -r.Monto END
           OR (e.Hito='I06A' AND (r.Estado<>'Asignada' OR ISNULL(res.Estado,'')<>'Aplicada'
                                  OR res.Tipo<>'Asignacion' OR e.IdTransaccion IS NULL))
           OR (e.Hito='I06D' AND (r.Estado<>'Devuelta' OR ISNULL(res.Estado,'')<>'Aplicada'
                                  OR res.Tipo<>'Devolucion' OR e.IdTransaccion IS NOT NULL))
           OR (e.Hito='I05' AND r.Estado<>'EnTransito' AND NOT EXISTS (
                SELECT 1 FROM Transacciones.InterbancariaEfecto fin
                WHERE fin.IdRecibida=r.IdRecibida AND fin.Etapa='Resolucion'
           )))
""")


def tiene_movimientos_ajenos(
    conn: Connection, org: str, agencia: str, fecha, id_aux: int
) -> bool:
    return (
        conn.scalar(
            _AJENAS, {"org": org, "agencia": agencia, "fecha": fecha, "aux": id_aux}
        )
        is not None
    )


def comparar(conn: Connection, datos: dict, abiertas, principal: Decimal) -> tuple:
    if datos.get("aux") is None:
        return (
            "NoCertificable",
            "AUXILIAR_SIN_RATIFICACION",
            None,
            [
                {
                    "recibida": f["IdRecibida"],
                    "asiento": None,
                    "codigo": "AUXILIAR_SIN_RATIFICACION",
                }
                for f in abiertas
            ],
        )
    saldo = conn.scalar(_AUXILIAR, datos)
    ajenas = conn.execute(_AJENAS, datos).scalars().all()
    detalles = [
        {"recibida": None, "asiento": id_, "codigo": "MOVIMIENTO_AJENO"}
        for id_ in ajenas
    ]
    detalles.extend(
        {
            "recibida": f["IdRecibida"],
            "asiento": f["IdAsiento"],
            "codigo": "EFECTO_CONTABLE_INCONSISTENTE",
        }
        for f in conn.execute(_ANOMALIAS, datos).mappings()
    )
    if ajenas:
        return "NoCertificable", "AUXILIAR_COMPARTIDO", saldo, detalles
    if detalles or saldo != principal:
        if saldo != principal:
            detalles.extend(
                {
                    "recibida": f["IdRecibida"],
                    "asiento": None,
                    "codigo": "SALDO_NO_COINCIDE",
                }
                for f in abiertas
            )
        return "Diferencia", "EFECTOS_O_SALDO_INCONSISTENTES", saldo, detalles
    return "Cuadrada", None, saldo, []


def conciliar(conn: Connection, org: str, agencia: str, fecha) -> str | None:
    datos = {"org": org, "agencia": agencia, "fecha": fecha}
    dia = conn.scalar(_CIERRE, datos)
    if dia is None:
        return None
    datos["dia"] = dia
    previo = conn.scalar(
        text("""
        SELECT Resultado FROM Transacciones.InterbancariaTransitoConciliacion WITH(UPDLOCK,HOLDLOCK)
        WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND IdFechaContable=:dia
        """),
        datos,
    )
    if previo is not None:
        return previo
    aux = transito.auxiliar_vigente(conn, org, agencia, fecha)
    if aux is not None:
        datos |= {"aux": aux["IdCuentaContable"], "lado": aux["LadoIngreso"]}
    else:
        datos["aux"] = None
    abiertas = conn.execute(_ABIERTAS, datos).mappings().all()
    principal = sum((f["Monto"] for f in abiertas), Decimal(0))
    estado, motivo, saldo, detalles = comparar(conn, datos, abiertas, principal)
    id_ = conn.execute(
        text("""
        INSERT Transacciones.InterbancariaTransitoConciliacion
          (IdOrganizacion,IdAgencia,IdFechaContable,IdCuentaContable,Cantidad,Principal,SaldoAuxiliar,Resultado,Revision,Motivo)
        OUTPUT inserted.IdConciliacion
        VALUES (:org,:agencia,:dia,:aux,:cantidad,:principal,:saldo,:estado,:revision,:motivo)
        """),
        datos
        | {
            "cantidad": len(abiertas),
            "principal": principal,
            "saldo": saldo,
            "estado": estado,
            "motivo": motivo,
            "revision": "NoAplica" if estado == "Cuadrada" else "Pendiente",
        },
    ).scalar_one()
    if detalles:
        conn.execute(
            text("""
            INSERT Transacciones.InterbancariaTransitoDiferencia(IdConciliacion,IdRecibida,IdAsiento,Codigo)
            VALUES (:id,:recibida,:asiento,:codigo)
            """),
            [d | {"id": id_} for d in detalles],
        )
    return estado


def nocturna(engine: Engine, org: str) -> tuple[int, int]:
    with engine.connect() as conn:
        hoy = nucleo.reloj(conn).date()
        pendientes = (
            conn.execute(
                text("""
            WITH origenes AS (
                SELECT e.IdAgencia,MIN(f.Fecha) AS Fecha
                FROM Transacciones.InterbancariaEfecto e
                JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
                WHERE e.IdOrganizacion=:org AND e.Hito='I05' GROUP BY e.IdAgencia
                UNION ALL
                SELECT IdAgencia,VigenciaDesde FROM Transacciones.InterbancariaTransitoAuxiliar WHERE IdOrganizacion=:org
            ),
            agencias AS (SELECT IdAgencia,MIN(Fecha) AS Desde FROM origenes GROUP BY IdAgencia)
            SELECT TOP(25) a.IdAgencia,f.Fecha
            FROM agencias a JOIN Contabilidad.FechaContable f ON f.Fecha>=a.Desde
            JOIN Contabilidad.CierreDiario c ON c.IdFechaContable=f.IdFechaContable AND c.Estado='CERRADO'
            WHERE f.Fecha<:hoy AND NOT EXISTS (
                SELECT 1 FROM Transacciones.InterbancariaTransitoConciliacion r
                WHERE r.IdOrganizacion=:org AND r.IdAgencia=a.IdAgencia AND r.IdFechaContable=f.IdFechaContable
            )
            ORDER BY f.Fecha,a.IdAgencia
            """),
                {"org": org, "hoy": hoy},
            )
            .mappings()
            .all()
        )
    total = diferencias = 0
    for fila in pendientes:
        with engine.begin() as conn:
            resultado = conciliar(conn, org, fila["IdAgencia"], fila["Fecha"])
        if resultado is not None:
            total += 1
            diferencias += resultado != "Cuadrada"
    return total, diferencias
