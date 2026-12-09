"""Devengo ordinario por día contable y resumen por agencia y subproducto."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.contabilidad import repository
from app.modules.contabilidad.asientos import OperacionContable, generar_asiento
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.creditos.amortizacion import redondear

PLANTILLA = "CREDITO_INTERES_DEVENGO"


def interes_diario(capital: Decimal, tasa: Decimal) -> Decimal:
    if not capital.is_finite() or not tasa.is_finite() or capital < 0 or tasa < 0:
        raise ValueError("Capital o tasa de devengo inválidos.")
    return (capital * tasa / Decimal(360)).quantize(
        Decimal("0.000001"), rounding=ROUND_HALF_UP
    )


@dataclass(frozen=True)
class BaseDevengo:
    credito: int
    agencia: str
    subproducto: int
    condicion: str
    saldo: Decimal
    tasa: Decimal


def contabilizar_dia(
    conn: Connection,
    fecha: date,
    id_fecha: int,
    actor: int,
    instante: datetime,
    bases: list[BaseDevengo],
) -> int:
    """Persiste una cohorte completa, seleccionada bajo el mismo bloqueo del cierre."""
    if not conn.in_transaction():
        raise RuntimeError("El devengo requiere una transacción activa.")
    repository.bloquear_contabilizacion(conn)
    procesado = conn.execute(
        text("""
            SELECT 1 FROM Credito.CreditoDevengoDia WITH (UPDLOCK,HOLDLOCK)
            WHERE IdFechaContable=:fecha
        """),
        {"fecha": id_fecha},
    ).scalar_one_or_none()
    if procesado is not None:
        return 0
    calendario = repository.obtener_por_id(conn, id_fecha)
    if calendario is None or calendario["fecha"] != fecha:
        raise problema(
            409,
            "DEVENGO_FECHA_INCONSISTENTE",
            "La fecha no corresponde al día contable.",
        )
    if repository.dia_cerrado(conn, id_fecha):
        raise problema(409, "DEVENGO_DIA_CERRADO", "El día contable ya está cerrado.")
    if len({base.credito for base in bases}) != len(bases):
        raise ValueError("El devengo recibió créditos repetidos.")
    grupos: dict[tuple[str, int], list[tuple[BaseDevengo, Decimal]]] = defaultdict(list)
    for base in bases:
        if base.saldo <= 0:
            raise ValueError("La cohorte de devengo requiere saldos positivos.")
        grupos[base.agencia, base.subproducto].append(
            (base, interes_diario(base.saldo, base.tasa))
        )
    for (agencia, subproducto), grupo in sorted(grupos.items()):
        acumulado = registrado = Decimal(0)
        por_credito: dict[int, Decimal] = {}
        por_condicion: dict[str, Decimal] = defaultdict(Decimal)
        for base, interes in sorted(
            grupo, key=lambda fila: (fila[0].condicion, fila[0].credito)
        ):
            acumulado += interes
            importe = redondear(acumulado) - registrado
            registrado += importe
            por_credito[base.credito] = importe
            por_condicion[base.condicion] += importe
        total = registrado
        asiento = None
        if total:
            distribuciones: dict[tuple[str, str | None, str], dict[int, Decimal]] = {}
            for rol, prefijo in (
                ("INTERES_POR_COBRAR", "1603"),
                ("INTERES_GANADO", "5104"),
            ):
                cuentas: dict[int, Decimal] = defaultdict(Decimal)
                for condicion, importe in sorted(por_condicion.items()):
                    if not importe:
                        continue
                    auxiliar = cuenta_contable(
                        conn, subproducto, rol, fecha, condicion=condicion
                    )
                    cuenta = repository.cuenta_para_plantilla(conn, auxiliar)
                    if cuenta is None or not str(cuenta["CodigoCuenta"]).startswith(
                        prefijo
                    ):
                        raise problema(
                            409,
                            "DEVENGO_AUXILIAR_INVALIDO",
                            "El auxiliar de devengo no coincide con el catálogo contable.",
                        )
                    cuentas[auxiliar] += importe
                distribuciones["PRODUCTO", rol, "INTERES"] = dict(cuentas)
            asiento = generar_asiento(
                conn,
                OperacionContable(
                    PLANTILLA,
                    f"CRE-DEVENGO:{id_fecha}:{agencia}:{subproducto}",
                    agencia,
                    id_fecha,
                    actor,
                    instante,
                    {"INTERES": total},
                    distribuciones=distribuciones,
                ),
            )
            esperado = {
                (lado, auxiliar): importe
                for lado, rol in (
                    ("DEBITO", "INTERES_POR_COBRAR"),
                    ("CREDITO", "INTERES_GANADO"),
                )
                for auxiliar, importe in distribuciones[
                    "PRODUCTO", rol, "INTERES"
                ].items()
            }
            registrado_por_auxiliar: dict[tuple[str, int], Decimal] = defaultdict(
                Decimal
            )
            for linea in repository.movimientos_asiento(conn, asiento):
                registrado_por_auxiliar[
                    linea["tipo_movimiento"], linea["id_cuenta_contable"]
                ] += linea["monto"]
            if dict(registrado_por_auxiliar) != esperado:
                raise problema(
                    409,
                    "DEVENGO_ASIENTO_INVALIDO",
                    "El asiento no refleja el resumen de devengo.",
                )
        conn.execute(
            text("""
                INSERT Credito.CreditoDevengo(IdCredito,IdFechaContable,SaldoBase,Tasa,Interes,IdAsiento,InteresContabilizado)
                VALUES(:credito,:fecha,:saldo,:tasa,:interes,:asiento,:contabilizado)
            """),
            [
                {
                    "credito": base.credito,
                    "fecha": id_fecha,
                    "saldo": base.saldo,
                    "tasa": base.tasa,
                    "interes": interes,
                    "asiento": asiento,
                    "contabilizado": por_credito[base.credito],
                }
                for base, interes in grupo
            ],
        )
    conn.execute(
        text("INSERT Credito.CreditoDevengoDia(IdFechaContable) VALUES(:fecha)"),
        {"fecha": id_fecha},
    )
    return len(bases)
