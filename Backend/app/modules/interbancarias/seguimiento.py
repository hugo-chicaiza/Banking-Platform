"""Recordatorios por corte y conciliación del pasivo a fecha contable cerrada."""

from datetime import UTC, datetime, time
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import Connection, Engine, text

from app.modules.contabilidad import cierre_diario_repository as cierre
from app.modules.interbancarias import auxiliar, lotes
from app.modules.transacciones import nucleo


def utc(local: datetime) -> datetime:
    return local.replace(tzinfo=lotes.ECUADOR).astimezone(UTC).replace(tzinfo=None)


def pendientes_envio(conn: Connection, org: str, agencia: str, dia) -> int | None:
    ahora = nucleo.reloj(conn)
    fecha = dia["fecha"]
    observado = min(utc(ahora), utc(datetime.combine(fecha, time.max)))
    if dia.get("fecha_cierre") is not None:
        observado = min(observado, dia["fecha_cierre"])
    try:
        horas = lotes.cortes(conn, fecha, agencia)
    except HTTPException as error:
        if error.status_code == 503:
            return None
        raise
    vencidos = [
        datetime.combine(fecha, hora)
        for hora in horas
        if utc(datetime.combine(fecha, hora)) <= observado
    ]
    if not vencidos:
        return None
    datos = {
        "org": org,
        "agencia": agencia,
        "corte": utc(max(vencidos)),
        "observado": observado,
        "fecha": fecha,
    }
    return int(
        conn.scalar(
            text("""
        SELECT COUNT_BIG(*)
        FROM Transacciones.OrdenInterbancaria o
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=o.IdFechaContable
        WHERE o.IdOrganizacion=:org AND o.IdAgencia=:agencia AND f.Fecha<=:fecha AND EXISTS (
            SELECT 1 FROM Transacciones.InterbancariaEvento e
            WHERE e.IdOrganizacion=o.IdOrganizacion AND e.IdAgencia=o.IdAgencia
              AND e.TipoObjetivo='ORDEN' AND e.IdObjetivo=o.IdOrden
              AND e.EstadoNuevo='Aprobada' AND e.FechaUtc<=:corte
        ) AND NOT EXISTS (
            SELECT 1 FROM Transacciones.InterbancariaEvento e
            WHERE e.IdOrganizacion=o.IdOrganizacion AND e.IdAgencia=o.IdAgencia
              AND e.TipoObjetivo='ORDEN' AND e.IdObjetivo=o.IdOrden
              AND e.EstadoNuevo='Enviada' AND e.FechaUtc<=:observado
        )
        """),
            datos,
        )
        or 0
    )


def recordatorios(conn: Connection, org: str) -> int:
    ahora = nucleo.reloj(conn)
    dia = cierre.dia_por_fecha(conn, ahora.date())
    if dia is None or not dia["es_dia_contable"]:
        return 0
    agencias = (
        conn.execute(
            text("""
        SELECT DISTINCT IdAgencia FROM Transacciones.OrdenInterbancaria
        WHERE IdOrganizacion=:org AND Estado='Aprobada'
        """),
            {"org": org},
        )
        .scalars()
        .all()
    )
    total = 0
    for agencia in agencias:
        try:
            horas = lotes.cortes(conn, ahora.date(), agencia)
        except HTTPException as error:
            if error.status_code == 503:
                continue
            raise
        vencidos = [hora for hora in horas if hora <= ahora.time()]
        if not vencidos:
            continue
        total += conn.execute(
            text("""
            INSERT Transacciones.InterbancariaEvento
              (IdOrganizacion,IdAgencia,TipoObjetivo,IdObjetivo,Evento,EstadoAnterior,EstadoNuevo,
               Actor,IdFechaContable)
            SELECT o.IdOrganizacion,o.IdAgencia,'ORDEN',o.IdOrden,'TIB_RECORDATORIO_NO_ENVIADAS',
                   o.Estado,o.Estado,'sistema',:dia
            FROM Transacciones.OrdenInterbancaria o WITH(UPDLOCK,HOLDLOCK)
            JOIN Contabilidad.FechaContable f ON f.IdFechaContable=o.IdFechaContable
            WHERE o.IdOrganizacion=:org AND o.IdAgencia=:agencia AND o.Estado='Aprobada'
              AND f.Fecha<=:fecha
              AND EXISTS (
                SELECT 1 FROM Transacciones.InterbancariaEvento e
                WHERE e.IdOrganizacion=o.IdOrganizacion AND e.IdAgencia=o.IdAgencia
                  AND e.TipoObjetivo='ORDEN' AND e.IdObjetivo=o.IdOrden
                  AND e.EstadoNuevo='Aprobada' AND e.FechaUtc<=:corte
              )
              AND NOT EXISTS (
                SELECT 1 FROM Transacciones.InterbancariaEvento e WITH(UPDLOCK,HOLDLOCK)
                WHERE e.IdOrganizacion=o.IdOrganizacion AND e.IdAgencia=o.IdAgencia
                  AND e.TipoObjetivo='ORDEN' AND e.IdObjetivo=o.IdOrden
                  AND e.Evento='TIB_RECORDATORIO_NO_ENVIADAS' AND e.IdFechaContable=:dia
              )
            """),
            {
                "org": org,
                "agencia": agencia,
                "dia": dia["id_fecha_contable"],
                "fecha": ahora.date(),
                "corte": utc(datetime.combine(ahora.date(), max(vencidos))),
            },
        ).rowcount
    return total


def conciliar(conn: Connection, org: str, agencia: str, fecha) -> Decimal | None:
    # La fecha se protege de una reapertura concurrente durante ambas lecturas.
    id_dia = conn.scalar(
        text("""
        SELECT f.IdFechaContable
        FROM Contabilidad.FechaContable f
        JOIN Contabilidad.CierreDiario c WITH(HOLDLOCK) ON c.IdFechaContable=f.IdFechaContable
        WHERE f.Fecha=:fecha AND c.Estado='CERRADO'
        """),
        {"fecha": fecha},
    )
    if id_dia is None:
        return None
    id_aux = auxiliar.cuenta(conn, org, agencia, fecha)
    if id_aux is None:
        return None
    datos = {
        "org": org,
        "agencia": agencia,
        "dia": id_dia,
        "fecha": fecha,
        "aux": id_aux,
    }
    anterior = conn.scalar(
        text("""
        SELECT Diferencia FROM Transacciones.InterbancariaConciliacion WITH(UPDLOCK,HOLDLOCK)
        WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND IdFechaContable=:dia
        """),
        datos,
    )
    if anterior is not None:
        return anterior
    ordenes = (
        conn.execute(
            text("""
        SELECT COUNT_BIG(*) AS Cantidad, COALESCE(SUM(o.Principal),0) AS Total
        FROM Transacciones.OrdenInterbancaria o
        JOIN Transacciones.InterbancariaEfecto alta ON alta.IdOrden=o.IdOrden AND alta.Etapa='Alta'
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=alta.IdFechaContable
        WHERE o.IdOrganizacion=:org AND o.IdAgencia=:agencia AND f.Fecha<=:fecha
          AND NOT EXISTS (
              SELECT 1 FROM Transacciones.InterbancariaEfecto fin
              JOIN Contabilidad.FechaContable d ON d.IdFechaContable=fin.IdFechaContable
              WHERE fin.IdOrden=o.IdOrden AND fin.Etapa='Cierre' AND d.Fecha<=:fecha
          )
        """),
            datos,
        )
        .mappings()
        .one()
    )
    saldo = conn.scalar(
        text("""
        SELECT COALESCE(SUM(CASE m.TipoMovimiento WHEN 'CREDITO' THEN m.Monto ELSE -m.Monto END),0)
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
        WHERE m.IdCuentaContable=:aux AND m.IdAgencia=:agencia
          AND a.Estado IN ('CONTABILIZADO','REVERSADO') AND a.FechaAsiento<=:fecha
        """),
        datos,
    )
    conn.execute(
        text("""
        INSERT Transacciones.InterbancariaConciliacion
          (IdOrganizacion,IdAgencia,IdFechaContable,IdCuentaContable,Cantidad,TotalOrdenes,TotalAuxiliar)
        VALUES (:org,:agencia,:dia,:aux,:cantidad,:ordenes,:saldo)
        """),
        datos
        | {
            "cantidad": ordenes["Cantidad"],
            "ordenes": ordenes["Total"],
            "saldo": saldo,
        },
    )
    return saldo - ordenes["Total"]


def nocturna(engine: Engine, org: str) -> tuple[int, int]:
    with engine.connect() as conn:
        ahora = nucleo.reloj(conn)
        pendientes = (
            conn.execute(
                text("""
            SELECT TOP(25) a.IdAgencia,a.IdCuentaContable,f.Fecha
            FROM Transacciones.InterbancariaAuxiliar a
            JOIN Contabilidad.FechaContable f ON f.Fecha>=a.VigenciaDesde
            JOIN Contabilidad.CierreDiario c ON c.IdFechaContable=f.IdFechaContable AND c.Estado='CERRADO'
            WHERE a.IdOrganizacion=:org AND f.Fecha<:hoy AND NOT EXISTS (
                SELECT 1 FROM Transacciones.InterbancariaConciliacion r
                WHERE r.IdOrganizacion=a.IdOrganizacion AND r.IdAgencia=a.IdAgencia
                  AND r.IdFechaContable=f.IdFechaContable
            )
            ORDER BY f.Fecha,a.IdAgencia
            """),
                {"org": org, "hoy": ahora.date()},
            )
            .mappings()
            .all()
        )
    hechos = diferencias = 0
    for fila in pendientes:
        with engine.begin() as conn:
            diferencia = conciliar(conn, org, fila["IdAgencia"], fila["Fecha"])
            ajenos = diferencia == 0 and auxiliar.tiene_movimientos_ajenos(
                conn, org, fila["IdAgencia"], fila["Fecha"], fila["IdCuentaContable"]
            )
        hechos += diferencia is not None
        diferencias += diferencia != 0 or ajenos
    return hechos, diferencias
