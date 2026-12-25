"""Aplicación exacta e inmutable de pagos a cuotas (E9-09)."""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from secrets import token_hex
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.modules.auth.politica_roles import nivel_auditado
from app.modules.contabilidad import repository as contabilidad_repo
from app.modules.contabilidad.asientos import (
    DistribucionContable,
    OperacionContable,
    generar_asiento,
    reversar_asientos_transaccion,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.creditos import (
    abono,
    amortizacion,
    configuracion,
    garantias_cancelacion,
    reverso_cartera,
)
from app.modules.creditos.cartera_cancelacion import auxiliares_para_cancelacion
from app.modules.creditos.cartera_devengo import (
    PLANTILLA_COBRO_SUSPENDIDO,
    _cartera_origen,
    capital_cobro_suspendido,
    interes_cobro_suspendido,
)
from app.modules.creditos.configuracion_schemas import Banda
from app.modules.creditos.liquidacion import LiquidacionFecha, calcular_liquidacion
from app.modules.cuentas import retenciones
from app.modules.transacciones import (
    nucleo,
    sistema,
)
from app.modules.transacciones import (
    repository as transacciones_repo,
)
from app.modules.transacciones import (
    service as transacciones_service,
)
from app.modules.transacciones.dependencias import DatosAsiento
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)

TIPO_PAGO = "Pago_Credito"
PLANTILLA_PAGO = "CREDITO_PAGO"
_ESTADOS_PAGABLES = {"Vigente", "Vencido"}

CENTAVO = Decimal("0.01")
_ORDEN_RUBROS = ("mora", "interes", "seguros", "impuestos", "capital")


def _dinero(valor: Decimal, nombre: str) -> Decimal:
    if not valor.is_finite() or valor < 0 or valor != valor.quantize(CENTAVO):
        raise ValueError(f"{nombre} debe ser un importe no negativo en centavos.")
    return valor


def _estado_cartera(codigo: str) -> str:
    normalizado = codigo.replace("_", "").replace("-", "").upper()
    estados = {
        "PORVENCER": "POR_VENCER",
        "NODEVENGA": "NO_DEVENGA",
        "VENCIDA": "VENCIDA",
    }
    try:
        return estados[normalizado]
    except KeyError as exc:
        raise problema(
            409,
            "ESTADO_CARTERA_INVALIDO",
            "El crédito no tiene un estado contable reconocido.",
        ) from exc


@dataclass(frozen=True)
class MoraPendiente:
    id_mora: int
    dias_mora: int
    saldo: Decimal
    fecha_inicio: date | None = None


@dataclass(frozen=True)
class CuotaPendiente:
    id_cuota: int
    numero: int
    vencimiento: date
    capital: Decimal
    interes: Decimal
    seguros: Decimal
    impuestos: Decimal
    moras: tuple[MoraPendiente, ...] = ()

    @property
    def total(self) -> Decimal:
        mora = sum((mora.saldo for mora in self.moras), Decimal(0))
        return self.capital + self.interes + self.seguros + self.impuestos + mora


@dataclass(frozen=True)
class MoraAplicada:
    id_mora: int
    dias_mora: int
    monto: Decimal


@dataclass(frozen=True)
class CuotaAplicada:
    id_cuota: int
    numero: int
    vencimiento: date
    capital: Decimal
    interes: Decimal
    seguros: Decimal
    impuestos: Decimal
    moras: tuple[MoraAplicada, ...]

    @property
    def recargo_mora(self) -> Decimal:
        return sum((item.monto for item in self.moras), Decimal(0))

    @property
    def total(self) -> Decimal:
        return (
            self.capital
            + self.interes
            + self.seguros
            + self.impuestos
            + self.recargo_mora
        )


def validar_reverso_pago(
    *,
    titular_valido: bool,
    agencia_valida: bool,
    credito_cancelado: bool,
    retencion_liberada: bool,
    garantes_liberados: bool,
    existe_pago_posterior: bool,
    total_aplicado: Decimal,
    total_original: Decimal,
) -> None:
    """Rechaza reversos que romperían titularidad, secuencia o cobertura del crédito."""
    if not titular_valido or not agencia_valida:
        raise problema(
            409,
            "PAGO_CREDITO_INCONSISTENTE",
            "La transacción no coincide con el titular y agencia del crédito.",
        )
    if credito_cancelado and (retencion_liberada or garantes_liberados):
        raise problema(
            409,
            "REVERSO_GARANTIA_LIBERADA",
            "No se puede reversar: la cancelación ya liberó una garantía.",
        )
    if existe_pago_posterior:
        raise problema(
            409,
            "PAGO_POSTERIOR_IMPIDE_REVERSO",
            "Debe reversarse primero el pago más reciente del crédito.",
        )
    if total_aplicado != total_original:
        raise problema(
            409,
            "PAGO_CREDITO_INCONSISTENTE",
            "El total aplicado a cuotas no coincide con el movimiento monetario.",
        )


def distribuir_pago(
    monto: Decimal, cuotas: tuple[CuotaPendiente, ...]
) -> tuple[CuotaAplicada, ...]:
    """Aplica un pago parcial en cuota más antigua y luego mora/interés/seguro/impuesto/capital.

    `cuotas` debe contener solo cuotas con vencimiento hasta la fecha contable. Exceder
    ese saldo se rechaza para que el abono a capital siga el flujo E9-12 explícito.
    """
    _dinero(monto, "monto")
    if monto == 0:
        raise ValueError("El pago debe ser mayor que cero.")
    if not cuotas:
        raise problema(409, "SIN_CUOTAS_VENCIDAS", "No hay cuotas exigibles al corte.")

    ordenadas = tuple(
        sorted(cuotas, key=lambda cuota: (cuota.vencimiento, cuota.numero))
    )
    if len({cuota.id_cuota for cuota in ordenadas}) != len(ordenadas):
        raise ValueError("La distribución contiene cuotas duplicadas.")
    saldos: dict[tuple[int, str], Decimal] = {}
    mora_saldos: dict[int, Decimal] = {}
    for cuota in ordenadas:
        if cuota.id_cuota <= 0 or cuota.numero <= 0:
            raise ValueError("La cuota no tiene identificadores válidos.")
        for nombre in _ORDEN_RUBROS[1:]:
            saldos[(cuota.id_cuota, nombre)] = _dinero(getattr(cuota, nombre), nombre)
        for mora in cuota.moras:
            if mora.id_mora <= 0 or mora.dias_mora < 0:
                raise ValueError("La mora no tiene identificadores o días válidos.")
            if mora.id_mora in mora_saldos:
                raise ValueError("La distribución contiene moras duplicadas.")
            mora_saldos[mora.id_mora] = _dinero(mora.saldo, "mora")

    exigible = sum(saldos.values(), Decimal(0)) + sum(mora_saldos.values(), Decimal(0))
    if monto > exigible:
        raise problema(
            409,
            "MONTO_SUPERA_EXIGIBLE",
            "El excedente requiere el flujo de abono a capital.",
            monto_requerido=f"{exigible:.2f}",
        )

    restante = monto
    aplicadas: list[CuotaAplicada] = []
    for cuota in ordenadas:
        if restante == 0:
            break
        moras: list[MoraAplicada] = []
        for mora in sorted(
            cuota.moras, key=lambda item: (item.fecha_inicio or date.min, item.id_mora)
        ):
            disponible = mora_saldos[mora.id_mora]
            aplicado = min(restante, disponible)
            if aplicado:
                moras.append(MoraAplicada(mora.id_mora, mora.dias_mora, aplicado))
                mora_saldos[mora.id_mora] -= aplicado
                restante -= aplicado
            if restante == 0:
                break

        partes: dict[str, Decimal] = {
            nombre: Decimal(0) for nombre in _ORDEN_RUBROS[1:]
        }
        if restante:
            for nombre in _ORDEN_RUBROS[1:]:
                clave = (cuota.id_cuota, nombre)
                aplicado = min(restante, saldos[clave])
                partes[nombre] = aplicado
                saldos[clave] -= aplicado
                restante -= aplicado
                if restante == 0:
                    break

        fila = CuotaAplicada(
            id_cuota=cuota.id_cuota,
            numero=cuota.numero,
            vencimiento=cuota.vencimiento,
            capital=partes["capital"],
            interes=partes["interes"],
            seguros=partes["seguros"],
            impuestos=partes["impuestos"],
            moras=tuple(moras),
        )
        if fila.total:
            aplicadas.append(fila)

    if restante or sum((fila.total for fila in aplicadas), Decimal(0)) != monto:
        raise RuntimeError("La distribución del pago no conserva el total.")
    return tuple(aplicadas)


@dataclass(frozen=True)
class PagoCredito:
    id_credito: int
    id_cliente: int
    agencia: str
    id_subproducto_credito: int
    condicion: str
    estado_cartera: str
    id_cuenta_origen: int
    monto: Decimal
    fecha: date
    cuotas: tuple[CuotaAplicada, ...]
    cancelacion_anticipada: bool = False
    cartera_abono: dict[int, Decimal] | None = None

    @property
    def capital(self) -> Decimal:
        return sum((fila.capital for fila in self.cuotas), Decimal(0))

    @property
    def interes(self) -> Decimal:
        return sum((fila.interes for fila in self.cuotas), Decimal(0))

    @property
    def seguros(self) -> Decimal:
        return sum((fila.seguros for fila in self.cuotas), Decimal(0))

    @property
    def impuestos(self) -> Decimal:
        return sum((fila.impuestos for fila in self.cuotas), Decimal(0))

    @property
    def mora(self) -> Decimal:
        return sum((fila.recargo_mora for fila in self.cuotas), Decimal(0))


def _cuotas_exigibles(
    conn: Connection, id_credito: int, fecha: date
) -> tuple[CuotaPendiente, ...]:
    filas = (
        conn.execute(
            text("""
            SELECT q.IdCuota,q.Numero,q.Vencimiento,
                   q.CapitalOriginal-q.CapitalAbonado AS Capital,
                   q.Interes-q.InteresPagado AS Interes,
                   q.TotalSeguros-q.SegurosPagados AS Seguros,
                   q.TotalImpuestos-q.ImpuestosPagados AS Impuestos
            FROM Credito.CreditoCuota q WITH (UPDLOCK,HOLDLOCK)
            WHERE q.IdCredito=:credito AND q.Vencimiento<=:fecha
              AND q.ReemplazadaDesde IS NULL
              AND q.Estado NOT IN ('PAGADA','CANCELADA')
            ORDER BY q.Vencimiento,q.Numero
        """),
            {"credito": id_credito, "fecha": fecha},
        )
        .mappings()
        .all()
    )
    if not filas:
        return ()
    mora_rows = (
        conn.execute(
            text("""
            SELECT m.IdMora,m.IdCuota,m.DiasMora,m.FechaInicioMora,
                   m.RecargoMora-COALESCE(legacy.Monto,0)-COALESCE(actual.Monto,0) AS Saldo
            FROM Credito.CreditoCuotaMora m WITH (UPDLOCK,HOLDLOCK)
            JOIN Credito.CreditoCuota q WITH (HOLDLOCK) ON q.IdCuota=m.IdCuota
            OUTER APPLY (
                SELECT SUM(p.RecargoMora) AS Monto
                FROM Credito.CreditoCuotaPago p WITH (HOLDLOCK)
                WHERE p.IdMora=m.IdMora
                  AND NOT EXISTS (SELECT 1 FROM Credito.CreditoCuotaPagoReverso r
                                  WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago)
            ) legacy
            OUTER APPLY (
                SELECT SUM(pm.MontoMora) AS Monto
                FROM Credito.CreditoCuotaPagoMora pm WITH (HOLDLOCK)
                JOIN Credito.CreditoCuotaPago p WITH (HOLDLOCK)
                  ON p.IdCreditoCuotaPago=pm.IdCreditoCuotaPago
                WHERE pm.IdMora=m.IdMora
                  AND NOT EXISTS (SELECT 1 FROM Credito.CreditoCuotaPagoReverso r
                                  WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago)
            ) actual
            WHERE q.IdCredito=:credito AND q.Vencimiento<=:fecha
              AND m.FechaCalculo<=:fecha AND m.Liquidada=0
            ORDER BY m.FechaInicioMora,m.IdMora
        """),
            {"credito": id_credito, "fecha": fecha},
        )
        .mappings()
        .all()
    )
    mora_por_cuota: dict[int, list[MoraPendiente]] = {}
    for mora in mora_rows:
        saldo = Decimal(str(mora["Saldo"] or 0))
        if saldo < 0:
            raise problema(
                409, "MORA_INCONSISTENTE", "El saldo de mora requiere conciliación."
            )
        if saldo:
            mora_por_cuota.setdefault(mora["IdCuota"], []).append(
                MoraPendiente(
                    mora["IdMora"], mora["DiasMora"], saldo, mora["FechaInicioMora"]
                )
            )
    cuotas: list[CuotaPendiente] = []
    for fila in filas:
        valores = {
            nombre: Decimal(str(fila[nombre]))
            for nombre in ("Capital", "Interes", "Seguros", "Impuestos")
        }
        if any(valor < 0 for valor in valores.values()):
            raise problema(
                409,
                "CUOTA_INCONSISTENTE",
                "El saldo de una cuota requiere conciliación.",
            )
        cuotas.append(
            CuotaPendiente(
                fila["IdCuota"],
                fila["Numero"],
                fila["Vencimiento"],
                valores["Capital"],
                valores["Interes"],
                valores["Seguros"],
                valores["Impuestos"],
                tuple(mora_por_cuota.get(fila["IdCuota"], ())),
            )
        )
    return tuple(cuotas)


def _datos_credito(
    conn: Connection, id_credito: int, agencia: str, cuenta: int
) -> dict[str, Any]:
    fila = (
        conn.execute(
            text("""
            SELECT c.IdCredito,c.IdCliente,c.IdAgencia,c.IdSubProducto,c.Condicion,
                   c.EstadoCartera,c.Estado,c.FechaDesembolso,cu.IdCuenta,cu.Estado AS EstadoCuenta,
                   cu.IdCliente AS Titular,cu.IdAgencia AS AgenciaCuenta
            FROM Credito.Credito c WITH (UPDLOCK,HOLDLOCK)
            JOIN Cuentas.Cuenta cu WITH (UPDLOCK,HOLDLOCK) ON cu.IdCuenta=:cuenta
            WHERE c.IdCredito=:credito
        """),
            {"credito": id_credito, "cuenta": cuenta},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "CREDITO_NO_ENCONTRADO", "El crédito no existe.")
    if str(fila["IdAgencia"]).strip() != agencia:
        raise problema(404, "CREDITO_NO_ENCONTRADO", "El crédito no existe.")
    if fila["Estado"] not in _ESTADOS_PAGABLES:
        raise problema(409, "CREDITO_NO_VIGENTE", "El crédito no admite pagos.")
    if (
        fila["EstadoCuenta"] != "Activa"
        or fila["Titular"] != fila["IdCliente"]
        or str(fila["AgenciaCuenta"]).strip() != agencia
    ):
        raise problema(
            409,
            "CUENTA_PAGO_NO_HABILITADA",
            "La cuenta de débito no corresponde al cliente y agencia.",
        )
    return dict(fila)


def previsualizar_pago(
    conn: Connection,
    *,
    id_credito: int,
    id_cuenta_origen: int,
    agencia: str,
    monto: Decimal,
    fecha: date,
) -> tuple[Decimal, tuple[CuotaAplicada, ...]]:
    """Calcula la propuesta con el mismo orden del pago, sin registrar movimientos."""
    _datos_credito(conn, id_credito, agencia, id_cuenta_origen)
    cuotas = _cuotas_exigibles(conn, id_credito, fecha)
    aplicacion = distribuir_pago(monto, cuotas)
    return sum((cuota.total for cuota in cuotas), Decimal(0)), aplicacion


def distribuir_cancelacion(
    conn: Connection, liquidacion: LiquidacionFecha
) -> tuple[CuotaAplicada, ...]:
    """Distribuye el importe contractual sin cobrar cargos futuros."""
    vencidas = _cuotas_exigibles(conn, liquidacion.id_credito, liquidacion.fecha_corte)
    futuras = conn.execute(
        text("""
            SELECT IdCuota,Numero,Vencimiento,CapitalOriginal-CapitalAbonado AS Capital
            FROM Credito.CreditoCuota WITH (UPDLOCK,HOLDLOCK)
            WHERE IdCredito=:credito AND Vencimiento>:corte AND ReemplazadaDesde IS NULL
            ORDER BY Numero,IdCuota
        """),
        {"credito": liquidacion.id_credito, "corte": liquidacion.fecha_corte},
    ).mappings()
    cuotas = list(vencidas)
    cero = Decimal(0)
    for orden, fila in enumerate(futuras):
        cuotas.append(
            CuotaPendiente(
                fila["IdCuota"],
                fila["Numero"],
                fila["Vencimiento"],
                fila["Capital"],
                liquidacion.interes_ordinario_no_vencido if orden == 0 else cero,
                cero,
                cero,
            )
        )
    esperado = (
        liquidacion.capital_pendiente,
        liquidacion.interes_vencido + liquidacion.interes_ordinario_no_vencido,
        liquidacion.seguros_vencidos,
        liquidacion.impuestos_vencidos,
        liquidacion.mora_pendiente,
    )
    calculado = (
        sum((cuota.capital for cuota in cuotas), cero),
        sum((cuota.interes for cuota in cuotas), cero),
        sum((cuota.seguros for cuota in cuotas), cero),
        sum((cuota.impuestos for cuota in cuotas), cero),
        sum((mora.saldo for cuota in cuotas for mora in cuota.moras), cero),
    )
    if (
        calculado != esperado
        or sum(esperado, cero) != liquidacion.total_cancelacion
        or liquidacion.total_cancelacion <= cero
        or any(cuota.capital < cero for cuota in cuotas)
    ):
        raise problema(
            409, "CANCELACION_INCONSISTENTE", "La liquidacion requiere conciliacion."
        )
    return distribuir_pago(liquidacion.total_cancelacion, tuple(cuotas))


def preparar_pago(
    conn: Connection,
    *,
    id_credito: int,
    id_cuenta_origen: int,
    agencia: str,
    monto: Decimal,
    fecha: date,
) -> PagoCredito:
    """Valida datos y calcula el reparto bajo bloqueos de crédito y cuotas."""
    cabecera = _datos_credito(conn, id_credito, agencia, id_cuenta_origen)
    cuotas = _cuotas_exigibles(conn, id_credito, fecha)
    distribucion = distribuir_pago(monto, cuotas)
    return PagoCredito(
        id_credito=id_credito,
        id_cliente=cabecera["IdCliente"],
        agencia=agencia,
        id_subproducto_credito=cabecera["IdSubProducto"],
        condicion=str(cabecera["Condicion"]).upper(),
        estado_cartera=_estado_cartera(str(cabecera["EstadoCartera"])),
        id_cuenta_origen=id_cuenta_origen,
        monto=monto,
        fecha=fecha,
        cuotas=distribucion,
    )


def preparar_cancelacion_total(
    conn: Connection,
    *,
    id_credito: int,
    id_cuenta_origen: int,
    agencia: str,
    fecha: date,
) -> tuple[LiquidacionFecha, PagoCredito]:
    """Prepara una orden conciliada con la cuenta y el cr?dito bloqueados."""
    if not conn.in_transaction():
        raise RuntimeError("La cancelacion exige una transaccion abierta.")
    cabecera = _datos_credito(conn, id_credito, agencia, id_cuenta_origen)
    liquidacion = calcular_liquidacion(
        conn, id_credito, cabecera["FechaDesembolso"], cabecera["Estado"], fecha
    )
    cuotas = distribuir_cancelacion(conn, liquidacion)
    return liquidacion, PagoCredito(
        id_credito=id_credito,
        id_cliente=cabecera["IdCliente"],
        agencia=agencia,
        id_subproducto_credito=cabecera["IdSubProducto"],
        condicion=str(cabecera["Condicion"]).upper(),
        estado_cartera=_estado_cartera(str(cabecera["EstadoCartera"])),
        id_cuenta_origen=id_cuenta_origen,
        monto=liquidacion.total_cancelacion,
        fecha=fecha,
        cuotas=cuotas,
        cancelacion_anticipada=True,
    )


def preparar_abono(
    conn: Connection,
    id_credito: int,
    cuenta: int,
    agencia: str,
    fecha: date,
    monto: Decimal,
    modalidad: abono.ModalidadAbono,
) -> tuple[abono.RevisionAbono, PagoCredito]:
    datos = _datos_credito(conn, id_credito, agencia, cuenta)
    liquidacion = calcular_liquidacion(
        conn, id_credito, datos["FechaDesembolso"], datos["Estado"], fecha
    )
    if liquidacion.total_exigible_vencido:
        raise problema(
            409,
            "ABONO_CUOTAS_EXIGIBLES",
            "Pague las obligaciones exigibles antes del abono.",
        )
    cartera = _estado_cartera(datos["EstadoCartera"])
    condicion = str(datos["Condicion"]).upper()
    if cartera != "POR_VENCER" or condicion != "ORIGINAL":
        raise problema(
            409,
            "ABONO_CARTERA_NO_CONCILIADA",
            "Concilie la cartera reclasificada antes del abono.",
        )
    revision = abono.calcular(conn, id_credito, fecha, monto, modalidad)
    capital = liquidacion.capital_pendiente
    auxiliares = auxiliares_para_cancelacion(conn, id_credito, capital)
    distribucion: dict[int, Decimal] = {}
    acumulado = aplicado = Decimal(0)
    for auxiliar, saldo in sorted(auxiliares.items()):
        acumulado += saldo
        corte = amortizacion.redondear(monto * acumulado / capital)
        if corte > aplicado:
            distribucion[auxiliar] = corte - aplicado
        aplicado = corte
    cuotas = []
    restante = monto
    cero = Decimal(0)
    for id_cuota, cuota in zip(revision.ids_cuota, revision.anterior, strict=True):
        if not restante:
            break
        parcial = min(restante, cuota.capital)
        if parcial:
            cuotas.append(
                CuotaAplicada(
                    id_cuota,
                    cuota.numero,
                    cuota.vencimiento,
                    parcial,
                    cero,
                    cero,
                    cero,
                    (),
                )
            )
            restante -= parcial
    if restante or aplicado != monto:
        raise problema(
            409,
            "ABONO_NO_CONCILIADO",
            "El abono no coincide con las cuotas y auxiliares.",
        )
    return revision, PagoCredito(
        id_credito,
        datos["IdCliente"],
        agencia,
        datos["IdSubProducto"],
        condicion,
        cartera,
        cuenta,
        monto,
        fecha,
        tuple(cuotas),
        cartera_abono=distribucion,
    )


def registrar_pago(
    conn: Connection, pago: PagoCredito, id_transaccion: int, actor: int
) -> bool:
    if not conn.in_transaction():
        raise RuntimeError("El pago de cuota requiere la transacción monetaria activa.")
    for fila in pago.cuotas:
        pago_id = conn.execute(
            text("""
                DECLARE @nocount bit = CASE WHEN (512 & @@OPTIONS)=512 THEN 1 ELSE 0 END;
                SET NOCOUNT ON;
                DECLARE @pago TABLE (Id bigint);
                INSERT Credito.CreditoCuotaPago
                    (IdCuota,IdTransaccion,Capital,Interes,TotalSeguros,TotalImpuestos,
                     RecargoMora,TotalPagado,DiasMora,EsCancelacionAnticipada,FechaPago,
                     IdMora,RegistradoPor,EstadoCuotaAnterior,EstadoCreditoAnterior)
                OUTPUT inserted.IdCreditoCuotaPago INTO @pago
                SELECT q.IdCuota,:transaccion,:capital,:interes,:seguros,:impuestos,
                       :mora,:total,:dias,:anticipada,:fecha,NULL,:actor,q.Estado,c.Estado
                FROM Credito.CreditoCuota q
                JOIN Credito.Credito c ON c.IdCredito=q.IdCredito
                WHERE q.IdCuota=:cuota AND c.IdCredito=:credito;
                IF @nocount=0 SET NOCOUNT OFF;
                SELECT Id FROM @pago;
            """),
            {
                "cuota": fila.id_cuota,
                "credito": pago.id_credito,
                "transaccion": id_transaccion,
                "capital": fila.capital,
                "interes": fila.interes,
                "seguros": fila.seguros,
                "impuestos": fila.impuestos,
                "mora": fila.recargo_mora,
                "total": fila.total,
                "dias": max((m.dias_mora for m in fila.moras), default=0),
                "anticipada": pago.cancelacion_anticipada,
                "fecha": pago.fecha,
                "actor": actor,
            },
        ).scalar_one()
        for mora in fila.moras:
            conn.execute(
                text("""
                    INSERT Credito.CreditoCuotaPagoMora(IdCreditoCuotaPago,IdMora,MontoMora)
                    VALUES(:pago,:mora,:monto)
                """),
                {"pago": pago_id, "mora": mora.id_mora, "monto": mora.monto},
            )
        conn.execute(
            text("""
                UPDATE Credito.CreditoCuota
                SET CapitalAbonado=CapitalAbonado+:capital,
                    InteresPagado=InteresPagado+:interes,
                    SegurosPagados=SegurosPagados+:seguros,
                    ImpuestosPagados=ImpuestosPagados+:impuestos,
                    Estado=CASE WHEN :anticipada=1 THEN 'CANCELADA'
                        WHEN CapitalOriginal<=CapitalAbonado+:capital
                        AND Interes<=InteresPagado+:interes
                        AND TotalSeguros<=SegurosPagados+:seguros
                        AND TotalImpuestos<=ImpuestosPagados+:impuestos
                        AND NOT EXISTS (SELECT 1 FROM Credito.CreditoCuotaMora m
                            WHERE m.IdCuota=:cuota AND m.Liquidada=0
                              AND m.RecargoMora>COALESCE((SELECT SUM(p.RecargoMora)
                                  FROM Credito.CreditoCuotaPago p
                                  WHERE p.IdMora=m.IdMora
                                    AND NOT EXISTS (SELECT 1 FROM Credito.CreditoCuotaPagoReverso r
                                                    WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago)),0)
                                  + COALESCE((SELECT SUM(pm.MontoMora)
                                      FROM Credito.CreditoCuotaPagoMora pm
                                      JOIN Credito.CreditoCuotaPago p
                                        ON p.IdCreditoCuotaPago=pm.IdCreditoCuotaPago
                                      WHERE pm.IdMora=m.IdMora
                                        AND NOT EXISTS (SELECT 1 FROM Credito.CreditoCuotaPagoReverso r
                                                        WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago)),0))
                        THEN 'PAGADA' ELSE 'PARCIAL' END
                WHERE IdCuota=:cuota
            """),
            {
                "capital": fila.capital,
                "interes": fila.interes,
                "seguros": fila.seguros,
                "impuestos": fila.impuestos,
                "cuota": fila.id_cuota,
                "anticipada": pago.cancelacion_anticipada,
            },
        )
        conn.execute(
            text("""
                UPDATE Credito.CreditoCuotaMora
                SET Liquidada=1,FechaLiquidacion=SYSUTCDATETIME()
                WHERE IdMora IN (SELECT IdMora FROM Credito.CreditoCuotaPagoMora
                                 WHERE IdCreditoCuotaPago=:pago)
                  AND RecargoMora<=COALESCE((SELECT SUM(pm.MontoMora)
                      FROM Credito.CreditoCuotaPagoMora pm
                      JOIN Credito.CreditoCuotaPago p ON p.IdCreditoCuotaPago=pm.IdCreditoCuotaPago
                      WHERE pm.IdMora=Credito.CreditoCuotaMora.IdMora
                        AND NOT EXISTS(SELECT 1 FROM Credito.CreditoCuotaPagoReverso r
                                       WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago)),0)
                    + COALESCE((SELECT SUM(p.RecargoMora) FROM Credito.CreditoCuotaPago p
                      WHERE p.IdMora=Credito.CreditoCuotaMora.IdMora
                        AND NOT EXISTS(SELECT 1 FROM Credito.CreditoCuotaPagoReverso r
                                       WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago)),0)
            """),
            {"pago": pago_id},
        )
    capital_pagado = sum((cuota.capital for cuota in pago.cuotas), Decimal(0))
    actualizado_capital = conn.execute(
        text("""
            UPDATE Credito.Credito SET CapitalPendiente=CapitalPendiente-:capital
            WHERE IdCredito=:credito AND CapitalPendiente>=:capital
        """),
        {"capital": capital_pagado, "credito": pago.id_credito},
    )
    if actualizado_capital.rowcount != 1:
        raise problema(
            409,
            "CAPITAL_PENDIENTE_INCONSISTENTE",
            "El pago supera o no coincide con el capital pendiente del crédito.",
        )
    saldo_cuotas = conn.execute(
        text("""
            SELECT COUNT_BIG(*) FROM Credito.CreditoCuota WITH (HOLDLOCK)
            WHERE IdCredito=:credito AND Estado NOT IN ('PAGADA','CANCELADA')
              AND ReemplazadaDesde IS NULL
        """),
        {"credito": pago.id_credito},
    ).scalar_one()
    if pago.cancelacion_anticipada and saldo_cuotas:
        raise problema(
            409, "CANCELACION_INCONSISTENTE", "Quedan cuotas sin cerrar al cancelar."
        )
    if saldo_cuotas == 0:
        actualizado = conn.execute(
            text("""
                UPDATE Credito.Credito SET Estado='Cancelado',FechaCancelacion=:fecha
                WHERE IdCredito=:credito AND CapitalPendiente=0
            """),
            {"fecha": pago.fecha, "credito": pago.id_credito},
        )
        if actualizado.rowcount != 1:
            raise problema(
                409,
                "CAPITAL_PENDIENTE_INCONSISTENTE",
                "El saldo de capital no coincide con las cuotas pagadas.",
            )
        credito = (
            conn.execute(
                text("""
                SELECT c.IdCuentaDesembolso,c.IdRetencionGarantia,s.IdSolicitud
                FROM Credito.Credito c WITH (UPDLOCK,HOLDLOCK)
                JOIN Credito.CreditoSolicitud s WITH (HOLDLOCK) ON s.IdSolicitud=c.IdSolicitud
                WHERE c.IdCredito=:credito
            """),
                {"credito": pago.id_credito},
            )
            .mappings()
            .one()
        )
        if pago.cancelacion_anticipada:
            garantias_cancelacion.liberar(
                conn, pago.id_credito, credito, id_transaccion, actor
            )
        else:
            conn.execute(
                text("""
                    UPDATE Credito.CreditoGarante SET Estado='Liberado'
                    WHERE IdSolicitud=:solicitud AND Estado='Activo'
                """),
                {"solicitud": credito["IdSolicitud"]},
            )
        if (
            not pago.cancelacion_anticipada
            and credito["IdRetencionGarantia"] is not None
        ):
            cuenta = retenciones.cuenta(conn, credito["IdCuentaDesembolso"])
            retencion = retenciones.retencion(
                conn, credito["IdRetencionGarantia"], cuenta["IdCuenta"]
            )
            retenciones.liberar_retencion(
                conn,
                cuenta,
                retencion,
                actor,
                "Cancelación del crédito por pago total",
                clave=f"CRE-GARANTIA-PAGO:{pago.id_credito}",
                modulo="Credito",
            )
        conn.execute(
            text("""
                INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
                VALUES(:credito,'PagoCompleto','Crédito cancelado por pago de cuotas',:actor)
            """),
            {"credito": pago.id_credito, "actor": actor},
        )
    else:
        conn.execute(
            text("""
                INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
                VALUES(:credito,'PagoCuota','Pago aplicado en orden contractual',:actor)
            """),
            {"credito": pago.id_credito, "actor": actor},
        )
    return saldo_cuotas == 0


def _rubro_pago(conn: Connection, subproducto: int, codigo: str, fecha: date) -> int:
    filas = (
        conn.execute(
            text("""
            SELECT IdCuentaContable FROM Credito.CuentaPagoRubro WITH (HOLDLOCK)
            WHERE IdSubProducto=:subproducto AND CodigoRubro=:codigo
              AND VigenciaDesde<=:fecha
              AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)
            ORDER BY VigenciaDesde DESC
        """),
            {"subproducto": subproducto, "codigo": codigo, "fecha": fecha},
        )
        .scalars()
        .all()
    )
    if len(filas) != 1:
        raise problema(
            409,
            "CUENTA_RUBRO_PAGO_NO_CONFIGURADA",
            "Falta una asignación contable única para los rubros del pago.",
        )
    return int(filas[0])


def _distribucion_cartera(
    conn: Connection, pago: PagoCredito, fecha: date
) -> dict[int, Decimal]:
    if pago.cartera_abono is not None:
        return pago.cartera_abono
    if pago.cancelacion_anticipada:
        if pago.estado_cartera != "POR_VENCER" or pago.condicion != "ORIGINAL":
            raise problema(
                409,
                "CARTERA_CANCELACION_NO_CONCILIADA",
                "Se requiere conciliar la cartera reclasificada antes de cancelarla.",
            )
        return auxiliares_para_cancelacion(conn, pago.id_credito, pago.capital)
    if pago.estado_cartera == "NO_DEVENGA":
        cartera_suspendida = capital_cobro_suspendido(
            conn,
            credito=pago.id_credito,
            subproducto=pago.id_subproducto_credito,
            condicion=pago.condicion,
            fecha=fecha,
            cuotas=((cuota.vencimiento, cuota.capital) for cuota in pago.cuotas),
        )
        if cartera_suspendida is not None:
            return cartera_suspendida
    if not pago.capital:
        return {}

    filas = configuracion.vigente(conn, "bandas", 0, fecha, solo_confirmadas=True) or []
    bandas = sorted(
        (
            Banda.model_validate(fila)
            for fila in filas
            if str(fila.get("estadoCartera", ""))
            .replace("_", "")
            .replace("-", "")
            .upper()
            == pago.estado_cartera.replace("_", "").upper()
        ),
        key=lambda banda: banda.dias_desde,
    )
    if not bandas:
        raise problema(
            409, "BANDAS_NO_CONFIGURADAS", "Faltan bandas vigentes para la cartera."
        )
    resultado: dict[int, Decimal] = {}
    for cuota in pago.cuotas:
        if not cuota.capital:
            continue
        # Los pagos solo abarcan cuotas vencidas o exigibles hoy; el mínimo de cero
        # las ubica en la primera banda del estado contable vigente.
        dias = max(0, (fecha - cuota.vencimiento).days)
        candidatas = [
            banda
            for banda in bandas
            if banda.dias_desde <= dias
            and (banda.dias_hasta is None or dias <= banda.dias_hasta)
        ]
        if not candidatas and dias == 0:
            candidatas = [banda for banda in bandas if banda.dias_desde == 1]
        if len(candidatas) != 1:
            raise problema(
                409, "BANDA_NO_DETERMINADA", "La banda de cartera del pago no es única."
            )
        tramo = bandas.index(candidatas[0]) + 1
        auxiliar = cuenta_contable(
            conn,
            pago.id_subproducto_credito,
            "CARTERA",
            fecha,
            pago.estado_cartera,
            pago.condicion,
            tramo,
        )
        resultado[auxiliar] = resultado.get(auxiliar, Decimal(0)) + cuota.capital
    if sum(resultado.values(), Decimal(0)) != pago.capital:
        raise problema(
            409,
            "DISTRIBUCION_CARTERA_INVALIDA",
            "El pago de capital no cuadra con la cartera.",
        )
    if pago.estado_cartera == "VENCIDA":
        mayor = _cartera_origen(conn, pago.id_credito, fecha)
        if any(monto > mayor.get(auxiliar, 0) for auxiliar, monto in resultado.items()):
            raise problema(
                409,
                "PAGO_CARTERA_NO_CONCILIADA",
                "El auxiliar de cartera vencida no cubre el capital a cobrar.",
            )
    return resultado


class DependenciasPago(sistema.DependenciasSistema):
    """Núcleo SIS con plantilla de pago y espejo contable en el reverso."""

    def __init__(
        self, canal: int, pais: str, pago: PagoCredito | None = None, actor: int = 0
    ) -> None:
        super().__init__(canal, pais, TIPO_PAGO)
        self.pago = pago
        self.actor = actor

    def numerar(self, conn: Connection, tipo_transaccion: str, tipo_operacion: str):
        self.cargar(conn)
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "No se pudo numerar el pago."
            )
        return replace(
            numerar_transaccion(
                conn, nucleo.reloj(conn), self.prefijo, self.procesamiento
            ),
            registro_unico=token_hex(6).upper(),
        )

    def revertir_comisiones(
        self, conn: Connection, id_original: int, id_reverso: int
    ) -> None:
        if transacciones_repo.comision_de(conn, id_original):
            raise problema(
                409,
                "REVERSO_COMISION_INCOMPATIBLE",
                "El pago de crédito tiene una comisión no admitida.",
            )

    def contabilizar(self, conn: Connection, datos: DatosAsiento) -> int | None:
        if datos.tipo_operacion == "Reverso":
            if datos.id_transaccion_original is None:
                raise problema(
                    409,
                    "REVERSO_PAGO_INVALIDO",
                    "Falta la transacción original del pago.",
                )
            asientos = reversar_asientos_transaccion(
                conn,
                datos.id_transaccion_original,
                datos.id_transaccion,
                "Reverso de pago de crédito",
                actor=self.actor,
            )
            if len(asientos) != 1:
                raise problema(
                    409, "ASIENTO_PAGO_INVALIDO", "El pago debe tener un único asiento."
                )
            return asientos[0]
        if self.pago is None or datos.id_agencia is None:
            raise RuntimeError("Falta la distribución del pago para contabilizar.")
        pago = self.pago
        if datos.monto != pago.monto:
            raise problema(
                409, "PAGO_DESACTUALIZADO", "El importe cambió antes de contabilizar."
            )
        transaccion = (
            conn.execute(
                text("""
                SELECT t.FechaHoraSistema,t.CreadoPor,cu.IdSubProducto
                FROM Transacciones.Transaccion t WITH (HOLDLOCK)
                JOIN Cuentas.Cuenta cu WITH (HOLDLOCK) ON cu.IdCuenta=t.IdCuenta
                WHERE t.IdTransaccion=:id
            """),
                {"id": datos.id_transaccion},
            )
            .mappings()
            .one()
        )
        fecha = contabilidad_repo.obtener_por_id(conn, datos.id_fecha_contable)
        if fecha is None:
            raise problema(
                409, "FECHA_CONTABLE_NO_DISPONIBLE", "Falta la fecha contable."
            )
        cartera = (
            _distribucion_cartera(conn, pago, fecha["fecha"]) if pago.capital else {}
        )
        interes_suspendido = (
            interes_cobro_suspendido(
                conn, pago.id_credito, fecha["fecha"], pago.interes
            )
            if pago.estado_cartera == "NO_DEVENGA"
            else None
        )
        rol_interes = "INTERES_GANADO" if interes_suspendido else "INTERES_POR_COBRAR"
        cuentas: dict[tuple[str, str | None], int] = {
            (
                "CONTRAPRODUCTO",
                "CAPITAL",
            ): cuenta_contable(
                conn, transaccion["IdSubProducto"], "CAPITAL", fecha["fecha"]
            ),
        }
        if pago.interes:
            auxiliar_interes = cuenta_contable(
                conn,
                pago.id_subproducto_credito,
                rol_interes,
                fecha["fecha"],
                condicion=pago.condicion,
            )
            if interes_suspendido:
                auxiliar = contabilidad_repo.cuenta_para_plantilla(
                    conn, auxiliar_interes
                )
                if auxiliar is None or not str(auxiliar["CodigoCuenta"]).startswith(
                    "5104"
                ):
                    raise problema(
                        409,
                        "ASIENTO_PAGO_INVALIDO",
                        "Falta el auxiliar de inter?s recuperado.",
                    )
            cuentas["PRODUCTO", rol_interes] = auxiliar_interes
        if interes_suspendido and interes_suspendido.descarga:
            cuentas["PRODUCTO", "INTERES_SUSPENSO"] = interes_suspendido.cuenta_suspenso
            cuentas["PRODUCTO", "CONTRA_INTERES_SUSPENSO"] = (
                interes_suspendido.cuenta_contrapartida
            )
        if pago.mora:
            cuentas["PRODUCTO", "INTERES_MORA"] = cuenta_contable(
                conn,
                pago.id_subproducto_credito,
                "INTERES_MORA",
                fecha["fecha"],
            )
        for codigo, importe, rol in (
            ("SEGUROS", pago.seguros, "SEGUROS_POR_PAGAR"),
            ("IMPUESTOS", pago.impuestos, "IMPUESTOS_POR_PAGAR"),
        ):
            if importe:
                cuentas[("PRODUCTO", rol)] = _rubro_pago(
                    conn, pago.id_subproducto_credito, codigo, fecha["fecha"]
                )
        distribuciones: DistribucionContable = (
            {("PRODUCTO", "CARTERA", "PRINCIPAL"): cartera} if cartera else {}
        )
        asiento = generar_asiento(
            conn,
            OperacionContable(
                codigo_plantilla=PLANTILLA_COBRO_SUSPENDIDO
                if interes_suspendido
                else PLANTILLA_PAGO,
                clave_evento=f"CRE-PAGO:{datos.id_transaccion}",
                id_agencia=datos.id_agencia,
                id_fecha_contable=datos.id_fecha_contable,
                id_usuario=transaccion["CreadoPor"],
                fecha_hora=transaccion["FechaHoraSistema"],
                importes={
                    "TOTAL": pago.monto,
                    "PRINCIPAL": pago.capital,
                    "INTERES": pago.interes,
                    "INTERES_SUSPENSO": interes_suspendido.descarga
                    if interes_suspendido
                    else Decimal(0),
                    "SEGUROS": pago.seguros,
                    "IMPUESTOS": pago.impuestos,
                    "MORA": pago.mora,
                },
                id_transaccion=datos.id_transaccion,
                cuentas_por_rol=cuentas,
                distribuciones=distribuciones,
            ),
        )
        esperado = {
            ("DEBITO", cuentas["CONTRAPRODUCTO", "CAPITAL"]): pago.monto,
            **{("CREDITO", auxiliar): monto for auxiliar, monto in cartera.items()},
        }
        for rol, monto in (
            (rol_interes, pago.interes),
            ("INTERES_MORA", pago.mora),
            ("SEGUROS_POR_PAGAR", pago.seguros),
            ("IMPUESTOS_POR_PAGAR", pago.impuestos),
        ):
            if monto:
                clave = ("CREDITO", cuentas["PRODUCTO", rol])
                esperado[clave] = esperado.get(clave, Decimal(0)) + monto
        if interes_suspendido and interes_suspendido.descarga:
            esperado["DEBITO", interes_suspendido.cuenta_contrapartida] = (
                interes_suspendido.descarga
            )
            esperado["CREDITO", interes_suspendido.cuenta_suspenso] = (
                interes_suspendido.descarga
            )
        registrado: dict[tuple[str, int], Decimal] = {}
        for linea in contabilidad_repo.movimientos_asiento(conn, asiento):
            clave = (linea["tipo_movimiento"], linea["id_cuenta_contable"])
            registrado[clave] = registrado.get(clave, Decimal(0)) + linea["monto"]
        if registrado != esperado:
            raise problema(
                409,
                "ASIENTO_PAGO_INVALIDO",
                "El asiento no refleja los rubros del pago.",
            )
        return asiento


class AdaptadorPago(sistema.AdaptadorSistema):
    def __init__(
        self,
        deps: DependenciasPago,
        id_credito: int,
        id_cuenta_origen: int,
        agencia: str,
        monto: Decimal,
        actor: int,
        cancelacion: bool = False,
        opcion_abono: tuple[abono.ModalidadAbono, str] | None = None,
    ) -> None:
        super().__init__(deps, "pago-cuota-credito", id_cuenta_origen, monto)
        self.pago_deps = deps
        self.id_credito = id_credito
        self.agencia_solicitada = agencia
        self.actor = actor
        self.cancelacion = cancelacion
        self.opcion_abono = opcion_abono
        self.revision_abono: abono.RevisionAbono | None = None

    def evento(self, tipo: str) -> str:
        if self.opcion_abono is not None:
            return "CRE_ABONO_CAPITAL"
        return "CRE_CANCELACION_TOTAL" if self.cancelacion else "CRE_PAGO"

    def validar_repeticion(self, conn: Connection, previa: nucleo.Fila) -> None:
        if (
            previa["CreadoPor"] != self.actor
            or str(previa["IdAgencia"]).strip() != self.agencia_solicitada
        ):
            raise problema(403, "SIN_PERMISO", "No puede recuperar este pago.")

    def bloquear_contexto(
        self, conn: Connection, peticion: nucleo.Peticion, *, prevalidacion: bool
    ) -> HTTPException | None:
        fila = (
            conn.execute(
                text("""
                SELECT IdAgencia,Estado FROM Credito.Credito WITH (UPDLOCK,HOLDLOCK)
                WHERE IdCredito=:id
            """),
                {"id": self.id_credito},
            )
            .mappings()
            .one_or_none()
        )
        if fila is None or str(fila["IdAgencia"]).strip() != self.agencia_solicitada:
            raise problema(404, "CREDITO_NO_ENCONTRADO", "El crédito no existe.")
        if fila["Estado"] not in _ESTADOS_PAGABLES:
            raise problema(409, "CREDITO_NO_VIGENTE", "El crédito no admite pagos.")
        return None

    def validar(
        self, conn: Connection, peticion: nucleo.Peticion, ingreso: bool
    ) -> None:
        if ingreso or peticion.fecha_hora is None or peticion.id_fecha_contable is None:
            raise problema(
                409,
                "PAGO_NO_CONFIGURADO",
                "El pago debe debitar la cuenta del cliente.",
            )
        calendario = contabilidad_repo.obtener_por_id(conn, peticion.id_fecha_contable)
        if calendario is None:
            raise problema(
                409, "FECHA_CONTABLE_NO_DISPONIBLE", "Falta la fecha contable."
            )
        self.agencia = self.agencia_solicitada
        if self.opcion_abono is not None:
            modalidad, huella = self.opcion_abono
            self.revision_abono, pago = preparar_abono(
                conn,
                self.id_credito,
                self.id_cuenta,
                self.agencia_solicitada,
                calendario["fecha"],
                self.monto,
                modalidad,
            )
            if huella != self.revision_abono.huella:
                raise problema(
                    409,
                    "COTIZACION_DESACTUALIZADA",
                    "Consulte de nuevo el plan del abono.",
                )
        elif self.cancelacion:
            _, pago = preparar_cancelacion_total(
                conn,
                id_credito=self.id_credito,
                id_cuenta_origen=self.id_cuenta,
                agencia=self.agencia_solicitada,
                fecha=calendario["fecha"],
            )
            if pago.monto != self.monto:
                raise problema(
                    409,
                    "COTIZACION_DESACTUALIZADA",
                    "Consulte el nuevo monto a cancelar.",
                )
        else:
            pago = preparar_pago(
                conn,
                id_credito=self.id_credito,
                id_cuenta_origen=self.id_cuenta,
                agencia=self.agencia_solicitada,
                monto=self.monto,
                fecha=calendario["fecha"],
            )
        self.pago_deps.pago = pago

    def resultado(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        fila: nucleo.Fila,
        descripcion: str,
    ) -> sistema.ResultadoSistema:
        if self.pago_deps.pago is None:
            raise RuntimeError("Falta la distribución verificada del pago.")
        resultado = super().resultado(conn, peticion, fila, descripcion)
        if resultado.comision:
            raise problema(
                409,
                "PAGO_CREDITO_COMISION_INCOMPATIBLE",
                "No se admiten comisiones en el pago.",
            )
        cancelado = registrar_pago(
            conn, self.pago_deps.pago, resultado.id_transaccion, self.actor
        )
        if cancelado and not self.cancelacion:
            with auditar(
                "CRE_CANCELADO",
                "Credito.Credito",
                peticion.usuario,
                peticion.ip,
                "Cancelación por pago de la última cuota",
                str(self.id_credito),
            ) as evento:
                evento.confirmar(
                    conn,
                    cambios={
                        "idTransaccion": resultado.id_transaccion,
                        "nivelJerarquia": nivel_auditado(peticion.usuario.roles),
                        "estado": "Cancelado",
                        "capitalPendiente": "0.00",
                    },
                )
        if self.revision_abono is not None:
            abono.guardar(
                conn,
                self.id_credito,
                resultado.id_transaccion,
                self.actor,
                self.revision_abono,
            )
        return resultado


def ejecutar_pago(
    conn: Connection,
    *,
    id_credito: int,
    id_cuenta_origen: int,
    agencia: str,
    monto: Decimal,
    clave: str,
    canal: int,
    pais: str,
    usuario: Usuario,
    actor: int,
    ip: str,
    cancelacion: bool = False,
    opcion_abono: tuple[abono.ModalidadAbono, str] | None = None,
    id_deposito_efectivo: int | None = None,
    debito_automatico: bool = False,
) -> tuple[sistema.ResultadoSistema, bool]:
    if not 8 <= len(clave) <= 30 or not clave.isascii():
        raise problema(
            422, "CLAVE_IDEMPOTENCIA_INVALIDA", "La clave idempotente no es válida."
        )
    deps = DependenciasPago(canal, pais, actor=actor)
    adaptador = AdaptadorPago(
        deps,
        id_credito,
        id_cuenta_origen,
        agencia,
        monto,
        actor,
        cancelacion,
        opcion_abono,
    )
    clave_nucleo = f"CRE-PAGO:{id_credito}:{clave}"
    proceso = f"credito:{id_credito}" + (":cancelacion" if cancelacion else "")
    if opcion_abono:
        proceso += f":abono:{opcion_abono[0]}:{opcion_abono[1]}"
    if id_deposito_efectivo is not None:
        proceso += f":efectivo:{id_deposito_efectivo}"
    peticion = nucleo.Peticion(
        usuario=usuario,
        id_usuario=actor,
        ip=ip,
        clave=clave_nucleo,
        cambios_auditoria={
            "nivelJerarquia": nivel_auditado(usuario.roles),
            "motivoOperacion": "ABONO_CAPITAL"
            if opcion_abono
            else "DEBITO_AUTOMATICO"
            if debito_automatico
            else "PAGO_CUOTA_CREDITO",
            **(
                {"idDepositoEfectivo": id_deposito_efectivo}
                if id_deposito_efectivo is not None
                else {}
            ),
        },
        huella=sistema.huella(
            proceso,
            TIPO_PAGO,
            id_cuenta_origen,
            monto,
        ),
    )
    return nucleo.ejecutar_operacion(
        conn,
        TIPO_PAGO,
        canal,
        id_cuenta_origen,
        monto,
        nucleo.ContextoOperacion(adaptador, peticion),
        transaccion_compartida=debito_automatico or id_deposito_efectivo is not None,
    )


class ReversoPago:
    tipo = TIPO_PAGO

    def __init__(self, id_credito: int) -> None:
        self.id_credito = id_credito
        self.pagos: list[dict[str, Any]] = []
        self.garantias: garantias_cancelacion.GarantiasLiberadas | None = None
        self.reverso_abono = False
        self.reactivacion: reverso_cartera.CobroSuspendidoReactivado | None = None

    def preparar(self, conn: Connection, original: dict[str, Any], actor: int) -> None:
        credito = (
            conn.execute(
                text("""
                    SELECT c.Estado,c.Condicion,c.IdCliente,c.IdAgencia,c.IdSolicitud,
                           c.IdCuentaDesembolso,c.IdRetencionGarantia,a.IdCliente AS Titular,
                           a.IdAgencia AS AgenciaCuenta,r.Estado AS EstadoRetencion,
                           CASE WHEN EXISTS (
                               SELECT 1 FROM Credito.CreditoGarante g WITH (UPDLOCK,HOLDLOCK)
                               JOIN Credito.CreditoSolicitud s WITH (HOLDLOCK)
                                 ON s.IdSolicitud=g.IdSolicitud
                               WHERE s.IdSolicitud=c.IdSolicitud AND g.Estado='Liberado'
                           ) THEN 1 ELSE 0 END AS GarantesLiberados
                    FROM Credito.Credito c WITH (UPDLOCK,HOLDLOCK)
                    JOIN Cuentas.Cuenta a WITH (UPDLOCK,HOLDLOCK)
                      ON a.IdCuenta=:cuenta
                    LEFT JOIN Cuentas.Retencion r WITH (UPDLOCK,HOLDLOCK)
                      ON r.IdRetencion=c.IdRetencionGarantia AND r.IdCuenta=c.IdCuentaDesembolso
                    WHERE c.IdCredito=:credito
                """),
                {"credito": self.id_credito, "cuenta": original["IdCuenta"]},
            )
            .mappings()
            .one_or_none()
        )
        if credito is None:
            raise problema(
                409,
                "PAGO_CREDITO_INCONSISTENTE",
                "La transacción no coincide con el titular y agencia del crédito.",
            )
        if str(credito.get("Condicion", "")).upper() in (
            "REFINANCIADA",
            "REESTRUCTURADA",
        ):
            reverso_cartera.validar_revision_posterior(
                conn, self.id_credito, original["IdTransaccion"]
            )
        self.reactivacion = reverso_cartera.detectar_reactivacion(
            conn, self.id_credito, original["IdTransaccion"]
        )
        filas = (
            conn.execute(
                text("""
                SELECT p.IdCreditoCuotaPago,p.IdCuota,p.Capital,p.Interes,p.TotalSeguros,
                       p.TotalImpuestos,p.RecargoMora,p.TotalPagado,q.IdCredito,q.Estado,
                       p.EstadoCuotaAnterior,p.EstadoCreditoAnterior,p.EsCancelacionAnticipada,
                       ap.VersionPlan AS VersionAbono
                FROM Credito.CreditoCuotaPago p WITH (UPDLOCK,HOLDLOCK)
                JOIN Credito.CreditoCuota q WITH (UPDLOCK,HOLDLOCK) ON q.IdCuota=p.IdCuota
                LEFT JOIN Credito.CreditoAbonoPlan ap WITH (HOLDLOCK)
                  ON ap.IdTransaccion=p.IdTransaccion AND ap.IdCredito=q.IdCredito
                WHERE p.IdTransaccion=:transaccion AND q.IdCredito=:credito
            """),
                {"transaccion": original["IdTransaccion"], "credito": self.id_credito},
            )
            .mappings()
            .all()
        )
        if not filas:
            raise problema(
                409,
                "PAGO_CREDITO_NO_ENCONTRADO",
                "La transacción no tiene asignación de cuotas.",
            )
        self.reverso_abono = any(fila.get("VersionAbono") is not None for fila in filas)
        posteriores = conn.execute(
            text("""
                SELECT TOP (1) p.IdTransaccion
                FROM Credito.CreditoCuotaPago p WITH (UPDLOCK,HOLDLOCK)
                JOIN Credito.CreditoCuota q WITH (HOLDLOCK) ON q.IdCuota=p.IdCuota
                JOIN Transacciones.Transaccion t WITH (UPDLOCK,HOLDLOCK)
                  ON t.IdTransaccion=p.IdTransaccion
                WHERE q.IdCredito=:credito AND p.IdTransaccion<>:transaccion
                  AND t.TipoOperacion='Normal'
                  AND (t.FechaHoraSistema>:fecha OR
                       (t.FechaHoraSistema=:fecha AND t.IdTransaccion>:transaccion))
                  AND NOT EXISTS (
                      SELECT 1 FROM Credito.CreditoCuotaPagoReverso r WITH (HOLDLOCK)
                      WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
                  )
                ORDER BY t.FechaHoraSistema,t.IdTransaccion
            """),
            {
                "credito": self.id_credito,
                "transaccion": original["IdTransaccion"],
                "fecha": original["FechaHoraSistema"],
            },
        ).scalar_one_or_none()
        total_aplicado = sum(
            (Decimal(str(fila["TotalPagado"])) for fila in filas), Decimal(0)
        )
        tipos_pago = {bool(fila.get("EsCancelacionAnticipada")) for fila in filas}
        cancelacion = tipos_pago == {True}
        if len(tipos_pago) != 1 or (cancelacion and credito["Estado"] != "Cancelado"):
            raise problema(
                409,
                "REVERSO_CANCELACION_INCONSISTENTE",
                "El estado del crédito y las aplicaciones no corresponden a la cancelación.",
            )
        validar_reverso_pago(
            titular_valido=credito["IdCliente"] == credito["Titular"],
            agencia_valida=(
                str(credito["IdAgencia"]).strip()
                == str(original["AgenciaOperacion"]).strip()
                and str(credito["AgenciaCuenta"]).strip()
                == str(original["AgenciaOperacion"]).strip()
            ),
            credito_cancelado=credito["Estado"] == "Cancelado",
            retencion_liberada=not cancelacion
            and credito["EstadoRetencion"] in ("Liberada", "Ejecutada"),
            garantes_liberados=not cancelacion and bool(credito["GarantesLiberados"]),
            existe_pago_posterior=posteriores is not None,
            total_aplicado=total_aplicado,
            total_original=Decimal(str(original["Monto"])),
        )
        if any(
            conn.execute(
                text(
                    "SELECT 1 FROM Credito.CreditoCuotaPagoReverso WITH (HOLDLOCK) WHERE IdCreditoCuotaPago=:id"
                ),
                {"id": fila["IdCreditoCuotaPago"]},
            ).scalar()
            for fila in filas
        ):
            raise problema(
                409, "PAGO_CREDITO_YA_REVERSADO", "El pago ya fue restaurado."
            )
        estados_credito = {fila["EstadoCreditoAnterior"] for fila in filas}
        estados_cuota = {fila["EstadoCuotaAnterior"] for fila in filas}
        legado = estados_credito == {None} and estados_cuota == {None}
        if not legado and (
            len(estados_credito) != 1
            or not estados_credito <= _ESTADOS_PAGABLES
            or not estados_cuota <= {"PENDIENTE", "VENCIDA", "PARCIAL"}
        ):
            raise problema(
                409,
                "REVERSO_SIN_ESTADO_ANTERIOR",
                "El pago requiere conciliación para reversarse.",
            )
        self.pagos = [dict(fila) for fila in filas]
        if cancelacion:
            self.garantias = garantias_cancelacion.preparar_restitucion(
                conn, self.id_credito, credito, original["IdTransaccion"]
            )

    def completar(
        self, conn: Connection, original: dict[str, Any], reverso: int, actor: int
    ) -> None:
        id_transaccion_reverso = reverso
        if self.garantias is not None:
            garantias_cancelacion.restituir(conn, self.garantias, reverso, actor)
        id_fecha_contable = conn.execute(
            text(
                "SELECT IdFechaContable FROM Transacciones.Transaccion WHERE IdTransaccion=:id"
            ),
            {"id": reverso},
        ).scalar_one_or_none()
        calendario = (
            contabilidad_repo.obtener_por_id(conn, id_fecha_contable)
            if id_fecha_contable is not None
            else None
        )
        if calendario is None:
            raise problema(
                409, "FECHA_CONTABLE_NO_DISPONIBLE", "Falta la fecha del reverso."
            )
        fecha = calendario["fecha"]
        if self.reverso_abono:
            abono.reversar_plan(conn, original["IdTransaccion"], self.id_credito, fecha)
        for pago in self.pagos:
            conn.execute(
                text("""
                    INSERT Credito.CreditoCuotaPagoReverso
                        (IdCreditoCuotaPago,IdTransaccionReverso,FechaReverso,RegistradoPor)
                    VALUES(:pago,:reverso,:fecha,:actor)
                """),
                {
                    "pago": pago["IdCreditoCuotaPago"],
                    "reverso": id_transaccion_reverso,
                    "fecha": fecha,
                    "actor": actor,
                },
            )
            conn.execute(
                text("""
                    UPDATE Credito.CreditoCuota SET
                        CapitalAbonado=CapitalAbonado-:capital,
                        InteresPagado=InteresPagado-:interes,
                        SegurosPagados=SegurosPagados-:seguros,
                        ImpuestosPagados=ImpuestosPagados-:impuestos,
                        Estado=COALESCE(:estado,CASE WHEN CapitalAbonado-:capital=0
                            AND InteresPagado-:interes=0 AND SegurosPagados-:seguros=0
                            AND ImpuestosPagados-:impuestos=0 THEN 'PENDIENTE' ELSE 'PARCIAL' END)
                    WHERE IdCuota=:cuota
                """),
                {
                    "capital": pago["Capital"],
                    "interes": pago["Interes"],
                    "seguros": pago["TotalSeguros"],
                    "impuestos": pago["TotalImpuestos"],
                    "estado": pago["EstadoCuotaAnterior"],
                    "cuota": pago["IdCuota"],
                },
            )
            conn.execute(
                text("""
                    UPDATE m
                    SET Liquidada=CASE WHEN m.RecargoMora<=COALESCE(aplicado.Monto,0)
                                        THEN 1 ELSE 0 END,
                        FechaLiquidacion=CASE
                            WHEN m.RecargoMora<=COALESCE(aplicado.Monto,0)
                            THEN aplicado.UltimoPago
                            ELSE NULL END
                    FROM Credito.CreditoCuotaMora m
                    CROSS APPLY (
                        SELECT SUM(pagos.Monto) AS Monto,MAX(pagos.FechaPago) AS UltimoPago
                        FROM (
                            SELECT pm.MontoMora AS Monto,p.FechaPago
                            FROM Credito.CreditoCuotaPagoMora pm
                            JOIN Credito.CreditoCuotaPago p
                              ON p.IdCreditoCuotaPago=pm.IdCreditoCuotaPago
                            WHERE pm.IdMora=m.IdMora
                              AND NOT EXISTS (
                                  SELECT 1 FROM Credito.CreditoCuotaPagoReverso r
                                  WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
                              )
                            UNION ALL
                            SELECT p.RecargoMora AS Monto,p.FechaPago
                            FROM Credito.CreditoCuotaPago p
                            WHERE p.IdMora=m.IdMora AND p.RecargoMora>0
                              AND NOT EXISTS (
                                  SELECT 1 FROM Credito.CreditoCuotaPagoReverso r
                                  WHERE r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
                              )
                        ) pagos
                    ) aplicado
                    WHERE m.IdMora IN (
                        SELECT IdMora FROM Credito.CreditoCuotaPagoMora
                        WHERE IdCreditoCuotaPago=:pago
                    )
                """),
                {"pago": pago["IdCreditoCuotaPago"]},
            )
        capital = sum(
            (Decimal(str(fila["Capital"])) for fila in self.pagos), Decimal(0)
        )
        conn.execute(
            text("""
                UPDATE Credito.Credito SET CapitalPendiente=CapitalPendiente+:capital,
                    Estado=CASE WHEN :estado IS NULL THEN 'Vigente'
                                WHEN Estado='Cancelado' THEN :estado ELSE Estado END,
                    FechaCancelacion=NULL
                WHERE IdCredito=:credito
            """),
            {
                "capital": capital,
                "credito": self.id_credito,
                "estado": self.pagos[0]["EstadoCreditoAnterior"],
            },
        )
        if self.reactivacion is not None and id_fecha_contable is not None:
            reverso_cartera.ajustar_reverso_reactivado(
                conn,
                self.reactivacion,
                self.id_credito,
                original["IdTransaccion"],
                reverso,
                id_fecha_contable,
                fecha,
                actor,
            )
        conn.execute(
            text("""
                INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
                VALUES(:credito,'PagoReversado','Se restauraron las cuotas del pago reversado',:actor)
            """),
            {"credito": self.id_credito, "actor": actor},
        )


def reversar_pago(
    conn: Connection,
    usuario: Usuario,
    id_interno: int,
    id_credito: int,
    id_transaccion: int,
    motivo: str,
    ip: str,
    canal: int,
) -> Any:
    origen = ReversoPago(id_credito)
    deps = DependenciasPago(canal, "ECU", actor=id_interno)
    return transacciones_service.reversar(
        conn,
        usuario,
        id_interno,
        id_transaccion,
        motivo,
        ip,
        deps,
        origen_aprobado=origen,
    )


def credito_de_transaccion(conn: Connection, id_transaccion: int) -> int:
    creditos = (
        conn.execute(
            text("""
            SELECT DISTINCT q.IdCredito
            FROM Credito.CreditoCuotaPago p WITH (HOLDLOCK)
            JOIN Credito.CreditoCuota q WITH (HOLDLOCK) ON q.IdCuota=p.IdCuota
            WHERE p.IdTransaccion=:transaccion
        """),
            {"transaccion": id_transaccion},
        )
        .scalars()
        .all()
    )
    if len(creditos) != 1:
        raise problema(
            409,
            "PAGO_CREDITO_INCONSISTENTE",
            "La transacción no identifica un único crédito para reversar.",
        )
    return int(creditos[0])
