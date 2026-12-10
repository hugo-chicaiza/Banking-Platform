"""Traslada la cartera por evidencia del mayor y registra su interés en suspenso."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.operador import encolar_evento
from app.modules.contabilidad import repository
from app.modules.contabilidad.asientos import OperacionContable, generar_asiento
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.creditos import configuracion
from app.modules.creditos.configuracion_schemas import Banda
from app.modules.creditos.devengo import BaseDevengo
from app.modules.creditos.interes_suspenso import saldo_fifo_orden


def _inconsistente():
    return problema(
        409,
        "DEVENGO_CARTERA_NO_CONCILIADA",
        "Los saldos del crédito requieren conciliación contable.",
    )


def _asentar(
    conn: Connection,
    operacion: OperacionContable,
    esperado: dict[tuple[str, int], Decimal],
) -> int:
    asiento = generar_asiento(conn, operacion)
    registrado: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
    for fila in repository.movimientos_asiento(conn, asiento):
        registrado[fila["tipo_movimiento"], fila["id_cuenta_contable"]] += fila["monto"]
    if dict(registrado) != esperado:
        raise _inconsistente()
    return asiento


def _cartera_origen(conn: Connection, credito: int, fecha: date) -> dict[int, Decimal]:
    filas = conn.execute(
        text("""
        WITH Movimientos AS (
            SELECT a.IdAsientoContable FROM Credito.CreditoDesembolso d
            JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=d.IdTransaccionDesembolso
              AND a.ClaveEventoContable=CONCAT('CRE-DESEMBOLSO:',d.IdTransaccionDesembolso)
            WHERE d.IdCredito=:credito
            UNION
            SELECT a.IdAsientoContable FROM Credito.CreditoCuota q
            JOIN Credito.CreditoCuotaPago p ON p.IdCuota=q.IdCuota
            JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=p.IdTransaccion
              AND a.ClaveEventoContable=CONCAT('CRE-PAGO:',p.IdTransaccion)
            WHERE q.IdCredito=:credito
            UNION
            SELECT a.IdAsientoContable FROM Credito.CreditoCuota q
            JOIN Credito.CreditoCuotaPago p ON p.IdCuota=q.IdCuota
            JOIN Credito.CreditoCuotaPagoReverso r ON r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
            JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=r.IdTransaccionReverso
              AND a.ClaveEventoContable=CONCAT('CRE-REV-CARTERA:',r.IdTransaccionReverso)
            WHERE q.IdCredito=:credito
            UNION
            SELECT e.IdAsientoCartera FROM Credito.CreditoCarteraEvento e
            WHERE e.IdCredito=:credito
        ), Asientos AS (
            SELECT IdAsientoContable FROM Movimientos
            UNION
            SELECT a.IdAsientoContable FROM Contabilidad.AsientoContable a
            JOIN Movimientos m ON m.IdAsientoContable=a.IdAsientoReversion
        )
        SELECT m.IdCuentaContable,
               SUM(CASE WHEN m.TipoMovimiento='DEBITO' THEN m.Monto ELSE -m.Monto END) AS Saldo
        FROM Asientos ids JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=ids.IdAsientoContable
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=a.IdFechaContable
        JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
        JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
        WHERE f.Fecha<=:fecha AND a.Estado IN ('CONTABILIZADO','REVERSADO') AND c.CodigoCuenta LIKE '14%'
        GROUP BY m.IdCuentaContable
    """),
        {"credito": credito, "fecha": fecha},
    ).all()
    saldos = {f.IdCuentaContable: f.Saldo for f in filas if f.Saldo}
    if conn.execute(
        text("SELECT OBJECT_ID(N'Credito.CreditoMaduracionDetalle',N'U')")
    ).scalar():
        movimientos = conn.execute(
            text("""
            SELECT d.IdCuentaContable,SUM(d.Diferencia) AS Diferencia
            FROM Credito.CreditoMaduracionDetalle d WITH (HOLDLOCK)
            JOIN Credito.CreditoMaduracionMes m ON m.IdMaduracion=d.IdMaduracion
            JOIN Contabilidad.FechaContable f ON f.IdFechaContable=m.IdFechaContable
            WHERE d.IdCredito=:credito AND f.Fecha<=:fecha
            GROUP BY d.IdCuentaContable
        """),
            {"credito": credito, "fecha": fecha},
        ).all()
        for fila in movimientos:
            saldos[fila.IdCuentaContable] = (
                saldos.get(fila.IdCuentaContable, Decimal(0)) + fila.Diferencia
            )
    if conn.execute(
        text("SELECT OBJECT_ID(N'Credito.CreditoRevisionAplicada',N'U')")
    ).scalar():
        aplicadas = conn.execute(
            text("""
                SELECT m.IdCuentaContable,
                       SUM(CASE WHEN m.TipoMovimiento='DEBITO' THEN m.Monto ELSE -m.Monto END) AS Diferencia
                FROM Credito.CreditoRevisionAplicada r
                JOIN Credito.CreditoRevisionSolicitud j ON j.IdRevision=r.IdRevision
                JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=r.IdAsiento
                      OR a.IdAsientoReversion=r.IdAsiento
                JOIN Contabilidad.FechaContable f ON f.IdFechaContable=a.IdFechaContable
                JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
                JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
                WHERE j.IdCredito=:credito AND f.Fecha<=:fecha
                  AND a.Estado IN ('CONTABILIZADO','REVERSADO') AND c.CodigoCuenta LIKE '14%'
                GROUP BY m.IdCuentaContable
            """),
            {"credito": credito, "fecha": fecha},
        )
        for fila in aplicadas:
            saldos[fila.IdCuentaContable] = (
                saldos.get(fila.IdCuentaContable, Decimal(0)) + fila.Diferencia
            )
    if any(saldo < 0 for saldo in saldos.values()):
        raise _inconsistente()
    return {cuenta: saldo for cuenta, saldo in saldos.items() if saldo}


def _auxiliar_cuota(
    conn: Connection,
    *,
    subproducto: int,
    condicion: str,
    fecha: date,
    vencimiento: date,
    suspendida: bool,
    bandas: dict[str, list[Banda]],
) -> int:
    diferencia = (vencimiento - fecha).days
    if suspendida and diferencia < 0:
        estado, etiqueta, dias = "VENCIDA", "Vencida", -diferencia
    elif suspendida:
        estado, etiqueta, dias = "NO_DEVENGA", "NoDevenga", max(1, diferencia)
    else:
        estado, etiqueta, dias = "POR_VENCER", "PorVencer", max(1, diferencia)
    tramos = [
        i
        for i, banda in enumerate(bandas.get(etiqueta, []), 1)
        if banda.dias_desde <= dias
        and (banda.dias_hasta is None or dias <= banda.dias_hasta)
    ]
    if len(tramos) != 1:
        raise problema(
            409,
            "DEVENGO_BANDA_NO_DETERMINADA",
            "Falta una banda contable única para la cuota.",
        )
    auxiliar = cuenta_contable(
        conn, subproducto, "CARTERA", fecha, estado, condicion, tramos[0]
    )
    cuenta = repository.cuenta_para_plantilla(conn, auxiliar)
    if cuenta is None or not str(cuenta["CodigoCuenta"]).startswith("14"):
        raise _inconsistente()
    return auxiliar


def _bandas_vigentes(conn: Connection, fecha: date) -> dict[str, list[Banda]]:
    filas = configuracion.vigente(conn, "bandas", 0, fecha, solo_confirmadas=True) or []
    bandas: dict[str, list[Banda]] = defaultdict(list)
    for fila in filas:
        banda = Banda.model_validate(fila)
        bandas[banda.estado_cartera].append(banda)
    for tramos in bandas.values():
        tramos.sort(key=lambda banda: banda.dias_desde)
    return bandas


PLANTILLA_COBRO_SUSPENDIDO = "CREDITO_PAGO_SUSPENDIDO"


@dataclass(frozen=True)
class InteresCobroSuspendido:
    descarga: Decimal
    cuenta_suspenso: int
    cuenta_contrapartida: int


def _cuentas_y_saldo_suspenso(
    conn: Connection, credito: int, fecha: date, origen
) -> InteresCobroSuspendido:
    if not origen.InteresSuspenso:
        return InteresCobroSuspendido(Decimal(0), 0, 0)
    if origen.IdAsientoInteres is None:
        raise _inconsistente()
    movimientos = repository.movimientos_asiento(conn, origen.IdAsientoInteres)
    cuentas: dict[str, int] = {}
    for movimiento in movimientos:
        id_cuenta = movimiento["id_cuenta_contable"]
        cuenta = repository.cuenta_para_plantilla(conn, id_cuenta)
        codigo = "" if cuenta is None else str(cuenta["CodigoCuenta"])
        for tipo, prefijo, lado in (
            ("suspenso", "7109", "DEBITO"),
            ("contrapartida", "7209", "CREDITO"),
        ):
            if codigo.startswith(prefijo):
                if (
                    tipo in cuentas
                    or movimiento["tipo_movimiento"] != lado
                    or movimiento["monto"] != origen.InteresSuspenso
                ):
                    raise _inconsistente()
                cuentas[tipo] = id_cuenta
    if len(cuentas) != 2:
        raise _inconsistente()
    saldos = conn.execute(
        text("""
        WITH Pagos AS (
            SELECT DISTINCT a.IdAsientoContable
            FROM Credito.CreditoCuota q WITH (HOLDLOCK)
            JOIN Credito.CreditoCuotaPago p WITH (HOLDLOCK) ON p.IdCuota=q.IdCuota
            JOIN Contabilidad.AsientoContable a WITH (HOLDLOCK)
              ON a.IdTransaccion=p.IdTransaccion
             AND a.ClaveEventoContable=CONCAT('CRE-PAGO:',p.IdTransaccion)
            JOIN Contabilidad.PlantillaAsiento pa ON pa.IdPlantillaAsiento=a.IdPlantillaAsiento
            WHERE q.IdCredito=:credito AND p.FechaPago BETWEEN :inicio AND :fecha
              AND pa.CodigoPlantilla=:plantilla
        ), Asientos AS (
            SELECT IdAsientoContable FROM Pagos
            UNION
            SELECT a.IdAsientoContable FROM Contabilidad.AsientoContable a
            JOIN Pagos p ON a.IdAsientoReversion=p.IdAsientoContable
        )
        SELECT m.IdCuentaContable, SUM(CASE m.TipoMovimiento
            WHEN 'CREDITO' THEN m.Monto ELSE -m.Monto END) AS Descarga
        FROM Asientos i JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=i.IdAsientoContable
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=a.IdFechaContable
        JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=i.IdAsientoContable
        WHERE f.Fecha<=:fecha AND a.Estado IN ('CONTABILIZADO','REVERSADO')
          AND m.IdCuentaContable IN (:cuenta,:contrapartida)
        GROUP BY m.IdCuentaContable
        """),
        {
            "credito": credito,
            "fecha": fecha,
            "inicio": origen.Fecha,
            "cuenta": cuentas["suspenso"],
            "plantilla": PLANTILLA_COBRO_SUSPENDIDO,
            "contrapartida": cuentas["contrapartida"],
        },
    ).all()
    descargas = {fila.IdCuentaContable: fila.Descarga for fila in saldos}
    descargado = descargas.get(cuentas["suspenso"], Decimal(0))
    saldo = origen.InteresSuspenso - descargado
    if (
        descargado != -descargas.get(cuentas["contrapartida"], Decimal(0))
        or not 0 <= saldo <= origen.InteresSuspenso
    ):
        raise _inconsistente()
    return InteresCobroSuspendido(saldo, cuentas["suspenso"], cuentas["contrapartida"])


def _ultima_suspension(conn: Connection, credito: int, fecha: date):
    existe = conn.execute(
        text("SELECT OBJECT_ID(N'Credito.CreditoCarteraEvento', N'U')")
    ).scalar()
    if existe is None:
        return None
    origen = conn.execute(
        text("""
        SELECT TOP(1) e.Suspendida,e.InteresSuspenso,e.IdAsientoInteres,f.Fecha
        FROM Credito.CreditoCarteraEvento e WITH (UPDLOCK,HOLDLOCK)
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
        WHERE e.IdCredito=:credito AND f.Fecha<=:fecha
        ORDER BY f.Fecha DESC
        """),
        {"credito": credito, "fecha": fecha},
    ).one_or_none()
    if origen is not None and not origen.Suspendida:
        raise _inconsistente()
    return origen


def interes_cobro_suspendido(
    conn: Connection, credito: int, fecha: date, interes: Decimal
) -> InteresCobroSuspendido | None:
    origen = _ultima_suspension(conn, credito, fecha)
    if origen is None:
        return None
    if not interes:
        return InteresCobroSuspendido(Decimal(0), 0, 0)
    saldo = _cuentas_y_saldo_suspenso(conn, credito, fecha, origen)
    return InteresCobroSuspendido(
        min(interes, saldo.descarga), saldo.cuenta_suspenso, saldo.cuenta_contrapartida
    )


def interes_suspendido_pendiente(
    conn: Connection, credito: int, fecha: date
) -> Decimal:
    origen = _ultima_suspension(conn, credito, fecha)
    if origen is None:
        raise _inconsistente()
    return _cuentas_y_saldo_suspenso(conn, credito, fecha, origen).descarga


def _fecha_revision_en_suspension(
    conn: Connection, credito: int, fecha: date, suspension: date
) -> date | None:
    if not conn.execute(
        text("SELECT OBJECT_ID(N'Credito.CreditoRevisionAplicada',N'U')")
    ).scalar():
        return None
    return conn.execute(
        text("""
        SELECT MAX(a.FechaContable)
        FROM Credito.CreditoRevisionAplicada a WITH(HOLDLOCK)
        JOIN Credito.CreditoRevisionSolicitud r WITH(HOLDLOCK) ON r.IdRevision=a.IdRevision
        WHERE r.IdCredito=:credito AND a.FechaContable BETWEEN :suspension AND :fecha
        """),
        {"credito": credito, "fecha": fecha, "suspension": suspension},
    ).scalar_one()


def retener_suspension_revision(conn: Connection, credito: int, fecha: date) -> bool:
    origen = _ultima_suspension(conn, credito, fecha)
    if origen is None:
        return False
    return _fecha_revision_en_suspension(
        conn, credito, fecha, origen.Fecha
    ) is not None and bool(
        _cuentas_y_saldo_suspenso(conn, credito, fecha, origen).descarga
    )


def capital_cobro_suspendido(
    conn: Connection,
    *,
    credito: int,
    subproducto: int,
    condicion: str,
    fecha: date,
    cuotas: Iterable[tuple[date, Decimal]],
) -> dict[int, Decimal] | None:
    """Imputa capital si el crédito fue suspendido por el devengo diario."""
    origen_suspension = _ultima_suspension(conn, credito, fecha)
    if origen_suspension is None:
        return None
    fecha_suspension = (
        (
            _fecha_revision_en_suspension(conn, credito, fecha, origen_suspension.Fecha)
            or origen_suspension.Fecha
        )
        if condicion in ("REFINANCIADA", "REESTRUCTURADA")
        else origen_suspension.Fecha
    )
    bandas = _bandas_vigentes(conn, fecha_suspension)
    mayor = _cartera_origen(conn, credito, fecha)
    resultado: dict[int, Decimal] = defaultdict(Decimal)
    for vencimiento, monto in cuotas:
        if monto < 0:
            raise _inconsistente()
        if not monto:
            continue
        auxiliar = _auxiliar_cuota(
            conn,
            subproducto=subproducto,
            condicion=condicion,
            fecha=fecha_suspension,
            vencimiento=vencimiento,
            suspendida=True,
            bandas=bandas,
        )
        resultado[auxiliar] += monto
        if resultado[auxiliar] > mayor.get(auxiliar, Decimal(0)):
            raise _inconsistente()
    return dict(resultado)


def _cartera_destino(
    conn: Connection, base: BaseDevengo, fecha: date, suspendida: bool
) -> dict[int, Decimal]:
    filas = conn.execute(
        text("""
        SELECT q.Vencimiento,q.CapitalOriginal-COALESCE(p.Capital,0) AS Pendiente
        FROM Credito.CreditoCuota q WITH (HOLDLOCK)
        OUTER APPLY (
            SELECT SUM(p.Capital) AS Capital FROM Credito.CreditoCuotaPago p
            LEFT JOIN Credito.CreditoCuotaPagoReverso r ON r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
              AND r.FechaReverso<=:fecha
            WHERE p.IdCuota=q.IdCuota AND p.FechaPago<=:fecha AND r.IdCreditoCuotaPago IS NULL
        ) p
        WHERE q.IdCredito=:credito AND (q.VigenteDesde IS NULL OR q.VigenteDesde<=:fecha)
          AND (q.ReemplazadaDesde IS NULL OR q.ReemplazadaDesde>:fecha)
          AND NOT EXISTS (
              SELECT 1 FROM Credito.CreditoAbonoCuotaAnterior h
              JOIN Credito.CreditoAbonoPlan a ON a.IdTransaccion=h.IdTransaccion
              WHERE h.IdCuota=q.IdCuota AND a.VigenteDesde<=:fecha
                AND (a.ReversadoDesde IS NULL OR a.ReversadoDesde>:fecha)
          )
    """),
        {"credito": base.credito, "fecha": fecha},
    ).all()
    bandas = _bandas_vigentes(conn, fecha)
    resultado: dict[int, Decimal] = {}
    for fila in filas:
        if fila.Pendiente < 0:
            raise _inconsistente()
        if not fila.Pendiente:
            continue
        auxiliar = _auxiliar_cuota(
            conn,
            subproducto=base.subproducto,
            condicion=base.condicion,
            fecha=fecha,
            vencimiento=fila.Vencimiento,
            suspendida=suspendida,
            bandas=bandas,
        )
        resultado[auxiliar] = resultado.get(auxiliar, Decimal(0)) + fila.Pendiente
    return resultado


def _ejercicio_no_conciliado():
    return problema(
        409,
        "DEVENGO_EJERCICIO_NO_CONCILIADO",
        "Concilie el inter?s de ejercicios anteriores antes de reclasificarlo.",
    )


@dataclass(frozen=True)
class InteresPorEjercicio:
    actual: Decimal
    anterior: Decimal

    @property
    def total(self) -> Decimal:
        return self.actual + self.anterior


ROL_EJERCICIO_ANTERIOR = "INTERES_EJERCICIO_ANTERIOR"


def _saldo_interes_para_suspender(
    conn: Connection, credito: int, fecha: date
) -> InteresPorEjercicio:
    saldo = conn.execute(
        text("""
        WITH Devengos AS (
            SELECT MIN(f.Fecha) AS Desde, SUM(d.InteresContabilizado) AS Devengado,
                   SUM(CASE WHEN f.Fecha<:inicio_ejercicio
                            THEN d.InteresContabilizado ELSE 0 END) AS Anterior,
                   COUNT(*)-COUNT(d.InteresContabilizado) AS SinImputacion
            FROM Credito.CreditoDevengo d WITH (HOLDLOCK)
            JOIN Contabilidad.FechaContable f ON f.IdFechaContable=d.IdFechaContable
            WHERE d.IdCredito=:credito AND f.Fecha<=:fecha
        )
        SELECT d.Devengado,d.Anterior,d.SinImputacion,COALESCE(p.Cobrado,0) AS Cobrado
        FROM Devengos d
        OUTER APPLY (
            SELECT SUM(CASE WHEN pagos.CodigoPlantilla=:plantilla
                       THEN COALESCE(orden.Descargado,0) ELSE pagos.Interes END) AS Cobrado
            FROM (
                SELECT p.IdTransaccion,a.IdAsientoContable,pa.CodigoPlantilla,SUM(p.Interes) AS Interes
                FROM Credito.CreditoCuotaPago p WITH (HOLDLOCK)
                JOIN Credito.CreditoCuota q ON q.IdCuota=p.IdCuota
                LEFT JOIN Credito.CreditoCuotaPagoReverso r WITH (HOLDLOCK)
                  ON r.IdCreditoCuotaPago=p.IdCreditoCuotaPago AND r.FechaReverso<=:fecha
                LEFT JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=p.IdTransaccion
                  AND a.ClaveEventoContable=CONCAT('CRE-PAGO:',p.IdTransaccion)
                LEFT JOIN Contabilidad.PlantillaAsiento pa ON pa.IdPlantillaAsiento=a.IdPlantillaAsiento
                WHERE q.IdCredito=:credito AND p.FechaPago BETWEEN d.Desde AND :fecha
                  AND r.IdCreditoCuotaPago IS NULL
                GROUP BY p.IdTransaccion,a.IdAsientoContable,pa.CodigoPlantilla
            ) pagos
            OUTER APPLY (
                SELECT SUM(m.Monto) AS Descargado
                FROM Contabilidad.MovimientosContables m
                JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
                WHERE m.IdAsientoContable=pagos.IdAsientoContable
                  AND m.TipoMovimiento='CREDITO' AND c.CodigoCuenta LIKE '7109%'
            ) orden
        ) p
        """),
        {
            "credito": credito,
            "fecha": fecha,
            "inicio_ejercicio": fecha.replace(month=1, day=1),
            "plantilla": PLANTILLA_COBRO_SUSPENDIDO,
        },
    ).one()
    pendiente = Decimal(saldo.Devengado or 0) - Decimal(saldo.Cobrado)
    if saldo.SinImputacion or pendiente < 0:
        raise _inconsistente()
    # En el DEMO, la recuperaci?n reduce primero el devengo de mayor antig?edad.
    anterior = max(Decimal(saldo.Anterior or 0) - Decimal(saldo.Cobrado), Decimal(0))
    if anterior > pendiente:
        raise _inconsistente()
    return InteresPorEjercicio(pendiente - anterior, anterior)


def _interes_por_reactivar(
    conn: Connection, credito: int, fecha: date, origen
) -> InteresPorEjercicio:
    saldo = _cuentas_y_saldo_suspenso(conn, credito, fecha, origen)
    pendiente = saldo.descarga
    if not pendiente:
        return InteresPorEjercicio(Decimal(0), Decimal(0))
    if origen.Fecha.year != fecha.year:
        raise _ejercicio_no_conciliado()
    anterior = Decimal(0)
    for fila in repository.movimientos_asiento(conn, origen.IdAsientoInteres):
        cuenta = repository.cuenta_para_plantilla(conn, fila["id_cuenta_contable"])
        if cuenta is not None and cuenta["CodigoCuenta"] == "4703":
            if fila["tipo_movimiento"] != "DEBITO":
                raise _inconsistente()
            anterior += fila["monto"]
    if anterior:
        anterior = saldo_fifo_orden(
            conn,
            credito=credito,
            codigo_plantilla=PLANTILLA_COBRO_SUSPENDIDO,
            asiento_suspension=origen.IdAsientoInteres,
            cuenta_orden=saldo.cuenta_suspenso,
            fecha=fecha,
            saldo_inicial=anterior,
        )
    if anterior > pendiente:
        raise _inconsistente()
    return InteresPorEjercicio(pendiente - anterior, anterior)


def transicion(
    conn: Connection,
    base: BaseDevengo,
    fecha: date,
    id_fecha: int,
    actor: int,
    instante: datetime,
    suspender: bool,
) -> None:
    ultimo = conn.execute(
        text("""
        SELECT TOP(1) e.Suspendida,e.InteresSuspenso,e.IdAsientoInteres,f.Fecha
        FROM Credito.CreditoCarteraEvento e WITH (UPDLOCK,HOLDLOCK)
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
        WHERE e.IdCredito=:credito ORDER BY f.Fecha DESC
    """),
        {"credito": base.credito},
    ).one_or_none()
    if ultimo is not None and ultimo.Fecha >= fecha:
        raise _inconsistente()
    origen = _cartera_origen(conn, base.credito, fecha)
    destino = _cartera_destino(conn, base, fecha, suspender)
    if (
        sum(origen.values(), Decimal(0)) != base.saldo
        or sum(destino.values(), Decimal(0)) != base.saldo
    ):
        raise _inconsistente()
    if suspender:
        por_ejercicio = _saldo_interes_para_suspender(conn, base.credito, fecha)
    else:
        if ultimo is None or not ultimo.Suspendida:
            raise _inconsistente()
        por_ejercicio = _interes_por_reactivar(conn, base.credito, fecha, ultimo)
    interes = por_ejercicio.total
    debe = {
        i: m - origen.get(i, Decimal(0))
        for i, m in destino.items()
        if m > origen.get(i, Decimal(0))
    }
    haber = {
        i: m - destino.get(i, Decimal(0))
        for i, m in origen.items()
        if m > destino.get(i, Decimal(0))
    }
    asiento_cartera = None
    importe = sum(debe.values(), Decimal(0))
    if importe:
        asiento_cartera = _asentar(
            conn,
            OperacionContable(
                "CREDITO_RECLASIFICACION",
                f"CRE-CARTERA:{id_fecha}:{base.credito}",
                base.agencia,
                id_fecha,
                actor,
                instante,
                {"CAPITAL_ORIGEN": importe, "CAPITAL_DESTINO": importe},
                distribuciones={
                    ("PRODUCTO", "CARTERA", "CAPITAL_DESTINO"): debe,
                    ("PRODUCTO", "CARTERA", "CAPITAL_ORIGEN"): haber,
                },
            ),
            {
                **{("DEBITO", i): m for i, m in debe.items()},
                **{("CREDITO", i): m for i, m in haber.items()},
            },
        )
    asiento_interes = None
    if interes:
        roles = {
            "INTERES_POR_COBRAR": "1603",
            "INTERES_GANADO": "5104",
            "INTERES_SUSPENSO": "7109",
            "CONTRA_INTERES_SUSPENSO": "7209",
        }
        cuentas = {}
        previas: dict[str, int] = {}
        if not suspender:
            if ultimo is None or ultimo.IdAsientoInteres is None:
                raise _inconsistente()
            for movimiento in repository.movimientos_asiento(
                conn, ultimo.IdAsientoInteres
            ):
                id_ = movimiento["id_cuenta_contable"]
                cuenta = repository.cuenta_para_plantilla(conn, id_)
                if cuenta is None:
                    raise _inconsistente()
                codigo = str(cuenta["CodigoCuenta"])
                for prefijo in (*roles.values(), "4703"):
                    if codigo.startswith(prefijo):
                        if prefijo in previas:
                            raise _inconsistente()
                        previas[prefijo] = id_
        for rol, prefijo in roles.items():
            if rol == "INTERES_GANADO" and not por_ejercicio.actual:
                continue
            id_ = previas.get(prefijo)
            if suspender:
                id_ = cuenta_contable(
                    conn,
                    base.subproducto,
                    rol,
                    fecha,
                    condicion=base.condicion
                    if rol in ("INTERES_POR_COBRAR", "INTERES_GANADO")
                    else None,
                )
            if id_ is None:
                raise _inconsistente()
            cuenta = repository.cuenta_para_plantilla(conn, id_)
            if cuenta is None or not str(cuenta["CodigoCuenta"]).startswith(prefijo):
                raise _inconsistente()
            cuentas["PRODUCTO", rol] = id_

        if por_ejercicio.anterior:
            cuenta_anterior = (
                conn.execute(
                    text("""
                    SELECT IdCuentaContable FROM Contabilidad.CuentasContables
                    WHERE CodigoCuenta='4703' AND EsImputable=1 AND Estado=1
                """)
                ).scalar_one_or_none()
                if suspender
                else previas.get("4703")
            )
            if cuenta_anterior is None:
                raise _ejercicio_no_conciliado()
            cuentas["PRODUCTO", ROL_EJERCICIO_ANTERIOR] = cuenta_anterior
            plantilla = (
                "CREDITO_SUSPENSO_EJERCICIOS"
                if suspender
                else "CREDITO_REACTIVA_EJERCICIOS"
            )
        else:
            plantilla = "CREDITO_SUSPENSO" if suspender else "CREDITO_REACTIVA_INTERES"
        ips = "DEBITO" if suspender else "CREDITO"
        contra = "CREDITO" if suspender else "DEBITO"
        esperado_interes: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
        for lado, rol, monto in (
            (ips, "INTERES_GANADO", por_ejercicio.actual),
            (ips, ROL_EJERCICIO_ANTERIOR, por_ejercicio.anterior),
            (ips, "INTERES_SUSPENSO", interes),
            (contra, "INTERES_POR_COBRAR", interes),
            (contra, "CONTRA_INTERES_SUSPENSO", interes),
        ):
            if monto:
                esperado_interes[lado, cuentas["PRODUCTO", rol]] += monto
        asiento_interes = _asentar(
            conn,
            OperacionContable(
                plantilla,
                f"CRE-SUSPENSO:{id_fecha}:{base.credito}",
                base.agencia,
                id_fecha,
                actor,
                instante,
                {
                    "INTERES": interes,
                    "INTERES_ACTUAL": por_ejercicio.actual,
                    "INTERES_ANTERIOR": por_ejercicio.anterior,
                },
                cuentas_por_rol=cuentas,
            ),
            dict(esperado_interes),
        )
    conn.execute(
        text("""
        INSERT Credito.CreditoCarteraEvento(IdCredito,IdFechaContable,Suspendida,Capital,
            InteresSuspenso,IdAsientoCartera,IdAsientoInteres)
        VALUES(:credito,:fecha,:suspender,:capital,:interes,:asiento_cartera,:asiento_interes);
        UPDATE Credito.Credito SET EstadoCartera=:cartera WHERE IdCredito=:credito;
        INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
        VALUES(:credito,'CRE_ESTADO_CARTERA',:cartera,:actor);
    """),
        {
            "credito": base.credito,
            "fecha": id_fecha,
            "suspender": suspender,
            "capital": base.saldo,
            "interes": interes,
            "asiento_cartera": asiento_cartera,
            "asiento_interes": asiento_interes,
            "cartera": "NoDevenga" if suspender else "PorVencer",
            "actor": actor,
        },
    )
    encolar_evento(
        conn,
        codigo="CRE_ESTADO_CARTERA",
        sujeto="motor-contable",
        organizacion=None,
        roles=[],
        agencia=base.agencia,
        sesion="",
        origen="",
        canal="API",
        tabla="Credito.Credito",
        id_objetivo=str(base.credito),
        descripcion="Se contabilizó el cambio de estado de la cartera.",
        cambios={
            "idUsuarioInterno": actor,
            "idFechaContable": id_fecha,
            "suspendida": suspender,
            "capital": str(base.saldo),
            "interesSuspenso": str(interes),
            "idAsientoCartera": asiento_cartera,
            "idAsientoInteres": asiento_interes,
        },
    )
