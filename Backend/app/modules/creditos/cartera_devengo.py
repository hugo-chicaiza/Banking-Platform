"""Traslada la cartera por evidencia del mayor y registra su interés en suspenso."""

from collections import defaultdict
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
    if any(f.Saldo < 0 for f in filas):
        raise _inconsistente()
    return {f.IdCuentaContable: f.Saldo for f in filas if f.Saldo}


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
    bandas = (
        configuracion.vigente(conn, "bandas", 0, fecha, solo_confirmadas=True) or []
    )
    resultado: dict[int, Decimal] = {}
    for fila in filas:
        if fila.Pendiente < 0:
            raise _inconsistente()
        if not fila.Pendiente:
            continue
        diferencia = (fila.Vencimiento - fecha).days
        if suspendida and diferencia < 0:
            estado, etiqueta, dias = "VENCIDA", "Vencida", -diferencia
        elif suspendida:
            estado, etiqueta, dias = "NO_DEVENGA", "NoDevenga", max(1, diferencia)
        else:
            estado, etiqueta, dias = "POR_VENCER", "PorVencer", max(1, diferencia)
        vigentes = sorted(
            (
                Banda.model_validate(b)
                for b in bandas
                if b.get("estadoCartera") == etiqueta
            ),
            key=lambda b: b.dias_desde,
        )
        tramos = [
            i
            for i, b in enumerate(vigentes, 1)
            if b.dias_desde <= dias and (b.dias_hasta is None or dias <= b.dias_hasta)
        ]
        if len(tramos) != 1:
            raise problema(
                409,
                "DEVENGO_BANDA_NO_DETERMINADA",
                "Falta una banda contable única para la cuota.",
            )
        auxiliar = cuenta_contable(
            conn, base.subproducto, "CARTERA", fecha, estado, base.condicion, tramos[0]
        )
        cuenta = repository.cuenta_para_plantilla(conn, auxiliar)
        if cuenta is None or not str(cuenta["CodigoCuenta"]).startswith("14"):
            raise _inconsistente()
        resultado[auxiliar] = resultado.get(auxiliar, Decimal(0)) + fila.Pendiente
    return resultado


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
    if suspender:
        saldos = conn.execute(
            text("""
            SELECT SUM(d.InteresContabilizado) AS Devengado,
                COUNT(*)-COUNT(d.InteresContabilizado) AS SinImputacion
            FROM Credito.CreditoDevengo d
            JOIN Contabilidad.FechaContable f ON f.IdFechaContable=d.IdFechaContable
            WHERE d.IdCredito=:credito AND f.Fecha<=:fecha
        """),
            {"credito": base.credito, "fecha": fecha},
        ).one()
        cobrado = conn.execute(
            text("""
            SELECT COALESCE(SUM(p.Interes),0) FROM Credito.CreditoCuotaPago p
            JOIN Credito.CreditoCuota q ON q.IdCuota=p.IdCuota
            LEFT JOIN Credito.CreditoCuotaPagoReverso r ON r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
              AND r.FechaReverso<=:fecha
            WHERE q.IdCredito=:credito AND p.FechaPago<=:fecha AND r.IdCreditoCuotaPago IS NULL
        """),
            {"credito": base.credito, "fecha": fecha},
        ).scalar_one()
        interes = (saldos.Devengado or Decimal(0)) - cobrado
        if saldos.SinImputacion or interes < 0:
            raise _inconsistente()
    else:
        if ultimo is None or not ultimo.Suspendida:
            raise _inconsistente()
        interes = ultimo.InteresSuspenso
    asiento_interes = None
    if interes:
        roles = {
            "INTERES_POR_COBRAR": "1603",
            "INTERES_GANADO": "5104",
            "INTERES_SUSPENSO": "7109",
            "CONTRA_INTERES_SUSPENSO": "7209",
        }
        cuentas = {}
        for rol, prefijo in roles.items():
            id_ = cuenta_contable(
                conn,
                base.subproducto,
                rol,
                fecha,
                condicion=base.condicion
                if rol in ("INTERES_POR_COBRAR", "INTERES_GANADO")
                else None,
            )
            cuenta = repository.cuenta_para_plantilla(conn, id_)
            if cuenta is None or not str(cuenta["CodigoCuenta"]).startswith(prefijo):
                raise _inconsistente()
            cuentas["PRODUCTO", rol] = id_
        if not suspender:
            if ultimo is None or ultimo.IdAsientoInteres is None:
                raise _inconsistente()
            previas = {
                f["id_cuenta_contable"]
                for f in repository.movimientos_asiento(conn, ultimo.IdAsientoInteres)
            }
            if previas != set(cuentas.values()):
                raise _inconsistente()
        plantilla = "CREDITO_SUSPENSO" if suspender else "CREDITO_REACTIVA_INTERES"
        ips = "DEBITO" if suspender else "CREDITO"
        contra = "CREDITO" if suspender else "DEBITO"
        esperado_interes: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
        for lado, rol in (
            (ips, "INTERES_GANADO"),
            (ips, "INTERES_SUSPENSO"),
            (contra, "INTERES_POR_COBRAR"),
            (contra, "CONTRA_INTERES_SUSPENSO"),
        ):
            esperado_interes[lado, cuentas["PRODUCTO", rol]] += interes
        asiento_interes = _asentar(
            conn,
            OperacionContable(
                plantilla,
                f"CRE-SUSPENSO:{id_fecha}:{base.credito}",
                base.agencia,
                id_fecha,
                actor,
                instante,
                {"INTERES": interes},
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
