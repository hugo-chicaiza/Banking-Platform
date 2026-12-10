from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.contabilidad import repository
from app.modules.contabilidad.asientos import OperacionContable
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.creditos import cartera_devengo
from app.modules.creditos.interes_suspenso import saldo_fifo_orden


@dataclass(frozen=True)
class CobroSuspendidoReactivado:
    asiento: int
    fecha_reactivacion: date
    asiento_suspension: int | None = None
    fecha_suspension: date | None = None


def validar_revision_posterior(
    conn: Connection, credito: int, transaccion: int
) -> None:
    """Protege el saldo inicial del nuevo plan contra reversos de cuotas anteriores."""
    if not conn.execute(
        text("SELECT OBJECT_ID(N'Credito.CreditoRevisionAplicada',N'U')")
    ).scalar():
        return
    posterior = conn.execute(
        text("""
        SELECT TOP(1) 1
        FROM Credito.CreditoRevisionAplicada a WITH(HOLDLOCK)
        JOIN Credito.CreditoRevisionSolicitud r WITH(HOLDLOCK) ON r.IdRevision=a.IdRevision
        JOIN Credito.CreditoCuota q WITH(HOLDLOCK) ON q.IdCredito=r.IdCredito
        JOIN Credito.CreditoPlanAmortizacion pl WITH(HOLDLOCK) ON pl.IdPlanCuota=q.IdPlanCuota
        JOIN Credito.CreditoCuotaPago p WITH(HOLDLOCK) ON p.IdCuota=q.IdCuota
        WHERE r.IdCredito=:credito AND p.IdTransaccion=:transaccion AND pl.Version<a.VersionPlan
        """),
        {"credito": credito, "transaccion": transaccion},
    ).scalar()
    if posterior:
        raise problema(
            409,
            "REVERSO_REVISION_POSTERIOR",
            "Existe un plan posterior aplicado. Concilie la revisión antes de reversar un pago anterior.",
        )


def detectar_reactivacion(
    conn: Connection, credito: int, transaccion: int
) -> CobroSuspendidoReactivado | None:
    if (
        conn.execute(
            text("SELECT OBJECT_ID(N'Credito.CreditoCarteraEvento', N'U')")
        ).scalar()
        is None
    ):
        return None
    fila = conn.execute(
        text("""
        SELECT a.IdAsientoContable,primera.Fecha,posterior.Suspendida,
               posterior.Fecha AS UltimoCambio, susp.IdAsientoInteres, susp.Fecha AS FechaSuspension
        FROM Contabilidad.AsientoContable a
        JOIN Contabilidad.PlantillaAsiento p ON p.IdPlantillaAsiento=a.IdPlantillaAsiento
        JOIN Contabilidad.FechaContable original ON original.IdFechaContable=a.IdFechaContable
        CROSS APPLY (
            SELECT TOP(1) f.Fecha
            FROM Credito.CreditoCarteraEvento e WITH (UPDLOCK,HOLDLOCK)
            JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
            WHERE e.IdCredito=:credito AND e.Suspendida=0 AND f.Fecha>=original.Fecha
            ORDER BY f.Fecha
        ) primera
        CROSS APPLY (
            SELECT TOP(1) e.Suspendida,f.Fecha
            FROM Credito.CreditoCarteraEvento e WITH (UPDLOCK,HOLDLOCK)
            JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
            WHERE e.IdCredito=:credito AND f.Fecha>=primera.Fecha
            ORDER BY f.Fecha DESC
        ) posterior
        OUTER APPLY (
            SELECT TOP(1) e.IdAsientoInteres,f.Fecha
            FROM Credito.CreditoCarteraEvento e WITH (UPDLOCK,HOLDLOCK)
            JOIN Contabilidad.FechaContable f ON f.IdFechaContable=e.IdFechaContable
            WHERE e.IdCredito=:credito AND e.Suspendida=1 AND f.Fecha<=original.Fecha
              AND f.Fecha<primera.Fecha
            ORDER BY f.Fecha DESC
        ) susp
        WHERE a.IdTransaccion=:transaccion
          AND a.ClaveEventoContable=CONCAT('CRE-PAGO:',:transaccion)
          AND p.CodigoPlantilla=:plantilla
        """),
        {
            "credito": credito,
            "transaccion": transaccion,
            "plantilla": cartera_devengo.PLANTILLA_COBRO_SUSPENDIDO,
        },
    ).one_or_none()
    if fila is None:
        return None
    if fila.Suspendida or fila.UltimoCambio != fila.Fecha:
        raise problema(
            409,
            "REVERSO_SUSPENSO_NUEVO_CICLO",
            "El cobro pertenece a un ciclo anterior de suspensi?n y requiere conciliaci?n.",
        )
    return CobroSuspendidoReactivado(
        fila.IdAsientoContable, fila.Fecha, fila.IdAsientoInteres, fila.FechaSuspension
    )


def _cuentas_originales(
    conn: Connection, asiento: int
) -> tuple[dict[int, Decimal], dict[str, tuple[int, Decimal]]]:
    capital: dict[int, Decimal] = {}
    orden: dict[str, tuple[int, Decimal]] = {}
    for fila in repository.movimientos_asiento(conn, asiento):
        id_cuenta = fila["id_cuenta_contable"]
        cuenta = repository.cuenta_para_plantilla(conn, id_cuenta)
        if cuenta is None:
            raise cartera_devengo._inconsistente()
        codigo = str(cuenta["CodigoCuenta"])
        monto = fila["monto"]
        lado = fila["tipo_movimiento"]
        if codigo.startswith("14"):
            if lado != "CREDITO" or monto <= 0:
                raise cartera_devengo._inconsistente()
            capital[id_cuenta] = capital.get(id_cuenta, Decimal(0)) + monto
        elif codigo.startswith(("7109", "7209")):
            grupo = codigo[:4]
            esperada = "CREDITO" if grupo == "7109" else "DEBITO"
            if lado != esperada or grupo in orden or monto <= 0:
                raise cartera_devengo._inconsistente()
            orden[grupo] = id_cuenta, monto
    if orden and (
        orden.keys() != {"7109", "7209"} or orden["7109"][1] != orden["7209"][1]
    ):
        raise cartera_devengo._inconsistente()
    return capital, orden


def _traslado(
    origen: dict[int, Decimal], destino: dict[int, Decimal]
) -> tuple[dict[int, Decimal], dict[int, Decimal]]:
    debe = {
        i: v - origen.get(i, Decimal(0))
        for i, v in destino.items()
        if v > origen.get(i, Decimal(0))
    }
    haber = {
        i: v - destino.get(i, Decimal(0))
        for i, v in origen.items()
        if v > destino.get(i, Decimal(0))
    }
    return debe, haber


def ajustar_reverso_reactivado(
    conn: Connection,
    origen: CobroSuspendidoReactivado,
    credito: int,
    transaccion: int,
    reverso: int,
    id_fecha: int,
    fecha: date,
    actor: int,
) -> None:
    cabecera = conn.execute(
        text("""
        SELECT c.IdSubProducto,RTRIM(c.IdAgencia) AS Agencia,c.Condicion,
               c.EstadoCartera,t.FechaHoraSistema
        FROM Credito.Credito c WITH (UPDLOCK,HOLDLOCK)
        JOIN Transacciones.Transaccion t WITH (HOLDLOCK) ON t.IdTransaccion=:reverso
          AND t.IdTransaccionRelacionada=:transaccion AND t.TipoOperacion='Reverso'
          AND t.IdFechaContable=:id_fecha
        WHERE c.IdCredito=:credito
        """),
        {
            "reverso": reverso,
            "transaccion": transaccion,
            "credito": credito,
            "id_fecha": id_fecha,
        },
    ).one_or_none()
    if cabecera is None or cabecera.EstadoCartera == "NoDevenga":
        raise cartera_devengo._inconsistente()
    capital, orden = _cuentas_originales(conn, origen.asiento)
    _ajustar_capital(
        conn,
        origen,
        credito,
        transaccion,
        reverso,
        id_fecha,
        fecha,
        actor,
        cabecera,
        capital,
    )
    if orden:
        ejercicio_anterior = _parte_ejercicio_anterior(
            conn, origen, credito, fecha, orden
        )
        _restablecer_interes(
            conn, reverso, id_fecha, fecha, actor, cabecera, orden, ejercicio_anterior
        )


def _ajustar_capital(
    conn: Connection,
    origen: CobroSuspendidoReactivado,
    credito: int,
    transaccion: int,
    reverso: int,
    id_fecha: int,
    fecha: date,
    actor: int,
    cabecera,
    capital: dict[int, Decimal],
) -> None:
    filas = conn.execute(
        text("""
        SELECT q.Vencimiento,p.Capital
        FROM Credito.CreditoCuotaPago p WITH (HOLDLOCK)
        JOIN Credito.CreditoCuota q ON q.IdCuota=p.IdCuota
        JOIN Credito.CreditoCuotaPagoReverso r ON r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
        WHERE p.IdTransaccion=:transaccion AND q.IdCredito=:credito
          AND r.IdTransaccionReverso=:reverso AND p.Capital>0
        """),
        {"transaccion": transaccion, "credito": credito, "reverso": reverso},
    ).all()
    if sum(capital.values(), Decimal(0)) != sum(
        (fila.Capital for fila in filas), Decimal(0)
    ):
        raise cartera_devengo._inconsistente()
    if not capital:
        return
    bandas = cartera_devengo._bandas_vigentes(conn, origen.fecha_reactivacion)
    destino: dict[int, Decimal] = {}
    for fila in filas:
        auxiliar = cartera_devengo._auxiliar_cuota(
            conn,
            subproducto=cabecera.IdSubProducto,
            condicion=str(cabecera.Condicion).upper(),
            fecha=origen.fecha_reactivacion,
            vencimiento=fila.Vencimiento,
            suspendida=False,
            bandas=bandas,
        )
        destino[auxiliar] = destino.get(auxiliar, Decimal(0)) + fila.Capital
    debe, haber = _traslado(capital, destino)
    if not debe:
        return
    mayor = cartera_devengo._cartera_origen(conn, credito, fecha)
    if any(mayor.get(cuenta, Decimal(0)) < monto for cuenta, monto in haber.items()):
        raise cartera_devengo._inconsistente()
    monto = sum(debe.values(), Decimal(0))
    cartera_devengo._asentar(
        conn,
        OperacionContable(
            "CREDITO_RECLASIFICACION",
            f"CRE-REV-CARTERA:{reverso}",
            cabecera.Agencia,
            id_fecha,
            actor,
            cabecera.FechaHoraSistema,
            {"CAPITAL_DESTINO": monto, "CAPITAL_ORIGEN": monto},
            id_transaccion=reverso,
            distribuciones={
                ("PRODUCTO", "CARTERA", "CAPITAL_DESTINO"): debe,
                ("PRODUCTO", "CARTERA", "CAPITAL_ORIGEN"): haber,
            },
        ),
        {
            **{("DEBITO", i): v for i, v in debe.items()},
            **{("CREDITO", i): v for i, v in haber.items()},
        },
    )


def _parte_ejercicio_anterior(
    conn: Connection,
    origen: CobroSuspendidoReactivado,
    credito: int,
    fecha: date,
    orden: dict[str, tuple[int, Decimal]],
) -> tuple[int | None, Decimal]:
    if origen.asiento_suspension is None or origen.fecha_suspension is None:
        raise cartera_devengo._inconsistente()
    gasto = conn.execute(
        text("""
        SELECT m.IdCuentaContable, m.Monto
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
        WHERE m.IdAsientoContable=:asiento AND m.TipoMovimiento='DEBITO'
          AND c.CodigoCuenta LIKE '4703%'
        """),
        {"asiento": origen.asiento_suspension},
    ).one_or_none()
    if gasto is None:
        return None, Decimal(0)
    cuenta_orden, monto = orden["7109"]
    saldo = saldo_fifo_orden(
        conn,
        credito=credito,
        codigo_plantilla=cartera_devengo.PLANTILLA_COBRO_SUSPENDIDO,
        asiento_suspension=origen.asiento_suspension,
        asiento_limite=origen.asiento,
        cuenta_orden=cuenta_orden,
        fecha=fecha,
        saldo_inicial=gasto.Monto,
    )
    importe = min(monto, saldo)
    if importe and fecha.year != origen.fecha_suspension.year:
        raise problema(
            409,
            "REVERSO_SUSPENSO_OTRO_EJERCICIO",
            "El reverso implica un gasto de otro ejercicio y requiere conciliaci?n.",
        )
    return gasto.IdCuentaContable, importe


def _restablecer_interes(
    conn: Connection,
    reverso: int,
    id_fecha: int,
    fecha: date,
    actor: int,
    cabecera,
    orden: dict[str, tuple[int, Decimal]],
    ejercicio_anterior: tuple[int | None, Decimal],
) -> None:
    suspenso, monto = orden["7109"]
    contra = orden["7209"][0]
    cuenta_anterior, importe_anterior = ejercicio_anterior
    importe_actual = monto - importe_anterior
    cuentas = {}
    roles = [("INTERES_POR_COBRAR", "1603")]
    if importe_actual:
        roles.append(("INTERES_GANADO", "5104"))
    for rol, prefijo in roles:
        id_cuenta = cuenta_contable(
            conn,
            cabecera.IdSubProducto,
            rol,
            fecha,
            condicion=str(cabecera.Condicion).upper(),
        )
        cuenta = repository.cuenta_para_plantilla(conn, id_cuenta)
        if cuenta is None or not str(cuenta["CodigoCuenta"]).startswith(prefijo):
            raise cartera_devengo._inconsistente()
        cuentas[rol] = id_cuenta
    cuentas["INTERES_SUSPENSO"] = suspenso
    cuentas["CONTRA_INTERES_SUSPENSO"] = contra
    lineas = {
        ("DEBITO", cuentas["INTERES_POR_COBRAR"]): monto,
        ("DEBITO", contra): monto,
        ("CREDITO", suspenso): monto,
    }
    if importe_actual:
        lineas["CREDITO", cuentas["INTERES_GANADO"]] = importe_actual
    if importe_anterior:
        if cuenta_anterior is None:
            raise cartera_devengo._inconsistente()
        cuentas["INTERES_EJERCICIO_ANTERIOR"] = cuenta_anterior
        lineas["CREDITO", cuenta_anterior] = importe_anterior
    cartera_devengo._asentar(
        conn,
        OperacionContable(
            "CREDITO_REACTIVA_EJERCICIOS"
            if importe_anterior
            else "CREDITO_REACTIVA_INTERES",
            f"CRE-REV-SUSPENSO:{reverso}",
            cabecera.Agencia,
            id_fecha,
            actor,
            cabecera.FechaHoraSistema,
            {
                "INTERES": monto,
                "INTERES_ACTUAL": importe_actual,
                "INTERES_ANTERIOR": importe_anterior,
            },
            id_transaccion=reverso,
            cuentas_por_rol={
                ("PRODUCTO", rol): cuenta for rol, cuenta in cuentas.items()
            },
        ),
        lineas,
    )
