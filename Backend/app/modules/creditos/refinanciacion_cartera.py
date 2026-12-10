"""Reclasificación por auxiliares de una revisión, con verificación del mayor."""

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.contabilidad import repository
from app.modules.contabilidad.asientos import OperacionContable
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.creditos import cartera_mensual
from app.modules.creditos.cartera_devengo import (
    _asentar,
    _auxiliar_cuota,
    _bandas_vigentes,
    _cartera_origen,
)
from app.modules.creditos.devengo import BaseDevengo
from app.modules.creditos.schemas import Simulacion


def reclasificar_capital(
    conn: Connection,
    *,
    revision: int,
    base: BaseDevengo,
    condicion: str,
    fecha: date,
    id_fecha: int,
    actor: int,
    instante: datetime,
    plan: Simulacion,
    suspendida: bool,
) -> int:
    """Aplica un traslado de principal sin recaudo ni reconocimiento de interés.

    El consumidor debe mantener el bloqueo contable y del crédito, y persistir
    la atribución del asiento junto con la revisión dentro de esta transacción.
    """
    origen = _cartera_origen(conn, base.credito, fecha)
    if sum(origen.values(), Decimal(0)) != base.saldo:
        raise problema(
            409,
            "REVISION_CARTERA_NO_CONCILIADA",
            "El principal no coincide con los auxiliares.",
        )
    if sum((cuota.capital for cuota in plan.plan), Decimal(0)) != base.saldo:
        raise problema(
            409,
            "REVISION_CAPITALIZACION_NO_CONCILIADA",
            "La capitalización requiere una contrapartida de interés identificada.",
        )
    bandas = _bandas_vigentes(conn, fecha)
    destino: dict[int, Decimal] = defaultdict(Decimal)
    for cuota in plan.plan:
        if cuota.capital:
            auxiliar = _auxiliar_cuota(
                conn,
                subproducto=base.subproducto,
                condicion=condicion,
                fecha=fecha,
                vencimiento=cuota.vencimiento,
                suspendida=suspendida,
                bandas=bandas,
            )
            destino[auxiliar] += cuota.capital
    cuentas = origen.keys() | destino.keys()
    debitos = {
        cuenta: destino.get(cuenta, Decimal(0)) - origen.get(cuenta, Decimal(0))
        for cuenta in cuentas
    }
    creditos = {cuenta: -monto for cuenta, monto in debitos.items() if monto < 0}
    debitos = {cuenta: monto for cuenta, monto in debitos.items() if monto > 0}
    importe = sum(debitos.values(), Decimal(0))
    if importe <= 0 or sum(creditos.values(), Decimal(0)) != importe:
        raise problema(
            409,
            "REVISION_ASIENTO_INVALIDO",
            "La revisión no tiene un traslado de principal conciliado.",
        )
    return _asentar(
        conn,
        OperacionContable(
            "CREDITO_RECLASIFICACION",
            f"CRE-REVISION:{revision}",
            base.agencia,
            id_fecha,
            actor,
            instante,
            {"CAPITAL_ORIGEN": importe, "CAPITAL_DESTINO": importe},
            distribuciones={
                ("PRODUCTO", "CARTERA", "CAPITAL_DESTINO"): debitos,
                ("PRODUCTO", "CARTERA", "CAPITAL_ORIGEN"): creditos,
            },
        ),
        {
            **{("DEBITO", cuenta): monto for cuenta, monto in debitos.items()},
            **{("CREDITO", cuenta): monto for cuenta, monto in creditos.items()},
        },
    )


def trasladar_provision(
    conn: Connection,
    *,
    revision: int,
    base: BaseDevengo,
    condicion: str,
    fecha: date,
    id_fecha: int,
    actor: int,
    instante: datetime,
) -> None:
    provision = conn.execute(
        text("""
        SELECT IdCuentaProvision,Saldo FROM Credito.ProvisionRevisionVigente(:fecha)
        WHERE IdCredito=:credito AND Saldo>0
        """),
        {"fecha": fecha, "credito": base.credito},
    ).one_or_none()
    if provision is None:
        return
    cartera_mensual._conciliar_provision(conn, fecha)
    origen = provision.IdCuentaProvision
    destino = cuenta_contable(
        conn, base.subproducto, "PROVISION", fecha, condicion=condicion
    )
    prefijo = "149945" if condicion == "REFINANCIADA" else "149950"
    for cuenta, prefijo_esperado in ((origen, "1499"), (destino, prefijo)):
        registro = repository.cuenta_para_plantilla(conn, cuenta)
        if registro is None or not str(registro["CodigoCuenta"]).startswith(
            prefijo_esperado
        ):
            raise problema(
                409,
                "REVISION_PROVISION_NO_CONCILIADA",
                "El auxiliar de provisión no corresponde a la condición de cartera.",
            )
    if origen == destino:
        return
    monto = provision.Saldo
    asiento = _asentar(
        conn,
        OperacionContable(
            "CREDITO_RECL_PROVISION",
            f"CRE-REV-PROVISION:{revision}",
            base.agencia,
            id_fecha,
            actor,
            instante,
            {"PROVISION_ORIGEN": monto, "PROVISION_DESTINO": monto},
            distribuciones={
                ("PRODUCTO", "PROVISION", "PROVISION_ORIGEN"): {origen: monto},
                ("PRODUCTO", "PROVISION", "PROVISION_DESTINO"): {destino: monto},
            },
        ),
        {("DEBITO", origen): monto, ("CREDITO", destino): monto},
    )
    conn.execute(
        text("""
        INSERT Credito.CreditoRevisionProvision(IdRevision,IdCuentaOrigen,IdCuentaDestino,Saldo,IdAsiento)
        VALUES(:revision,:origen,:destino,:saldo,:asiento)
        """),
        {
            "revision": revision,
            "origen": origen,
            "destino": destino,
            "saldo": monto,
            "asiento": asiento,
        },
    )
    cartera_mensual._conciliar_provision(conn, fecha)


def trasladar_interes(
    conn: Connection,
    *,
    revision: int,
    base: BaseDevengo,
    condicion: str,
    fecha: date,
    id_fecha: int,
    actor: int,
    instante: datetime,
    monto: Decimal,
) -> None:
    origen, destino = (
        cuenta_contable(
            conn, base.subproducto, "INTERES_POR_COBRAR", fecha, condicion=valor
        )
        for valor in (base.condicion, condicion)
    )
    for cuenta in (origen, destino):
        registro = repository.cuenta_para_plantilla(conn, cuenta)
        if registro is None or not str(registro["CodigoCuenta"]).startswith("1603"):
            raise problema(
                409,
                "REVISION_AUXILIAR_INTERES_NO_CONCILIADO",
                "El auxiliar de interés por cobrar debe pertenecer al grupo 1603.",
            )

    previo = conn.execute(
        text("""
        SELECT TOP(1) a.FechaContable,t.IdCuentaDestino,t.Saldo,t.IdAsiento
        FROM Credito.CreditoRevisionInteres t WITH(HOLDLOCK)
        JOIN Credito.CreditoRevisionAplicada a WITH(HOLDLOCK) ON a.IdRevision=t.IdRevision
        JOIN Credito.CreditoRevisionSolicitud r WITH(HOLDLOCK) ON r.IdRevision=t.IdRevision
        WHERE r.IdCredito=:credito AND a.FechaContable<=:fecha
        ORDER BY a.FechaContable DESC,t.IdRevision DESC
        """),
        {"credito": base.credito, "fecha": fecha},
    ).one_or_none()
    if previo and (previo.FechaContable == fecha or previo.IdCuentaDestino != origen):
        raise problema(
            409,
            "REVISION_AUXILIAR_INTERES_NO_CONCILIADO",
            "El traslado previo debe conciliarse con la fecha y el auxiliar de origen.",
        )
    # Cada devengo diario guarda su importe atribuible y el asiento agrupado que lo respalda.
    devengos = conn.execute(
        text("""
        SELECT d.InteresContabilizado AS Monto,f.Fecha,d.IdAsiento
        FROM Credito.CreditoDevengo d WITH(HOLDLOCK)
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=d.IdFechaContable
        WHERE d.IdCredito=:credito AND f.Fecha<=:fecha
          AND (:previa IS NULL OR f.Fecha>:previa)
          AND d.InteresContabilizado>0
        """),
        {
            "credito": base.credito,
            "fecha": fecha,
            "previa": previo.FechaContable if previo else None,
        },
    ).all()
    if any(
        cuenta_contable(
            conn,
            base.subproducto,
            "INTERES_POR_COBRAR",
            d.Fecha,
            condicion=base.condicion,
        )
        != origen
        or not d.IdAsiento
        or not any(
            m["id_cuenta_contable"] == origen
            and m["tipo_movimiento"] == "DEBITO"
            and m["monto"] >= d.Monto
            for m in repository.movimientos_asiento(conn, d.IdAsiento)
        )
        for d in devengos
    ):
        raise problema(
            409,
            "REVISION_AUXILIAR_INTERES_NO_CONCILIADO",
            "Un devengo no respalda el auxiliar de origen de la revisión.",
        )
    saldo_bruto = (previo.Saldo if previo else Decimal(0)) + sum(
        (d.Monto for d in devengos), Decimal(0)
    )
    pagos = conn.execute(
        text("""
        SELECT SUM(p.Interes) AS Interes,a.IdAsientoContable
        FROM Credito.CreditoCuotaPago p WITH(HOLDLOCK)
        JOIN Credito.CreditoCuota q WITH(HOLDLOCK) ON q.IdCuota=p.IdCuota
        LEFT JOIN Contabilidad.AsientoContable a WITH(HOLDLOCK) ON a.IdTransaccion=p.IdTransaccion
            AND a.ClaveEventoContable=CONCAT('CRE-PAGO:',p.IdTransaccion)
        WHERE q.IdCredito=:credito AND p.Interes>0 AND p.FechaPago<=:fecha
          AND (:previa IS NULL OR p.FechaPago>:previa)
          AND NOT EXISTS(SELECT 1 FROM Credito.CreditoCuotaPagoReverso r WITH(HOLDLOCK)
                         WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago AND r.FechaReverso<=:fecha)
        GROUP BY p.IdTransaccion,a.IdAsientoContable
        """),
        {
            "credito": base.credito,
            "fecha": fecha,
            "previa": previo.FechaContable if previo else None,
        },
    ).all()
    if monto != saldo_bruto - sum((p.Interes for p in pagos), Decimal(0)) or any(
        not p.IdAsientoContable
        or not any(
            m["id_cuenta_contable"] == origen
            and m["tipo_movimiento"] == "CREDITO"
            and m["monto"] == p.Interes
            for m in repository.movimientos_asiento(conn, p.IdAsientoContable)
        )
        for p in pagos
    ):
        raise problema(
            409,
            "REVISION_AUXILIAR_INTERES_NO_CONCILIADO",
            "Los devengos y cobros no respaldan el importe en el auxiliar de origen.",
        )
    if origen == destino:
        return
    asiento = _asentar(
        conn,
        OperacionContable(
            "CREDITO_RECL_INTERES",
            f"CRE-REV-INTERES:{revision}",
            base.agencia,
            id_fecha,
            actor,
            instante,
            {"INTERES_ORIGEN": monto, "INTERES_DESTINO": monto},
            distribuciones={
                ("PRODUCTO", "INTERES_POR_COBRAR", "INTERES_ORIGEN"): {origen: monto},
                ("PRODUCTO", "INTERES_POR_COBRAR", "INTERES_DESTINO"): {destino: monto},
            },
        ),
        {("CREDITO", origen): monto, ("DEBITO", destino): monto},
    )
    conn.execute(
        text("""
        INSERT Credito.CreditoRevisionInteres(IdRevision,IdCuentaOrigen,IdCuentaDestino,Saldo,IdAsiento)
        VALUES(:revision,:origen,:destino,:saldo,:asiento)
        """),
        {
            "revision": revision,
            "origen": origen,
            "destino": destino,
            "saldo": monto,
            "asiento": asiento,
        },
    )
