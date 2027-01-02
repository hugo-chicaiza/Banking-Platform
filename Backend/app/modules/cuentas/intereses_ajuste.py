"""PAR-I05 (#876): corrige el interés de ahorros desde la fecha valor de un reverso.

Cada día ya devengado se recalcula con el saldo corregido y la tasa de ese día. El
devengo original no cambia: la diferencia se registra aparte, con un asiento en la fecha
contable del reverso. Los días aún sin procesar no necesitan ajuste, porque el devengo
ya lee el saldo corregido (`intereses_repository.al_corte`).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.contabilidad.asientos import OperacionContable
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.cuentas import intereses_pago as pago
from app.modules.cuentas import intereses_repository as repo
from app.modules.cuentas.intereses import DEVENGO, interes_diario
from app.modules.productos.repository import (
    condiciones_vigentes,
    regla_calendario_vigente,
)

CERO = Decimal(0)


@dataclass(frozen=True)
class DiaAjustado:
    fecha: date
    saldo: Decimal
    tasa: Decimal
    anterior: Decimal
    corregido: Decimal


@dataclass
class Ajuste:
    """Diferencia de una cuenta en un auxiliar de intereses por pagar."""

    id_cuenta: int
    agencia: str
    id_subproducto: int
    id_pasivo: int
    hasta: date
    dias: list[DiaAjustado] = field(default_factory=list)
    id_gasto: int | None = None
    contabilizado: Decimal = CERO

    @property
    def interes(self) -> Decimal:
        return sum((d.corregido - d.anterior for d in self.dias), CERO)


def calcular(
    conn: Connection, efectos: Mapping[int, Decimal], desde: date
) -> list[Ajuste]:
    """Ajustes de las cuentas desde la fecha valor, sin escribir nada.

    `efectos` lleva por cuenta lo que el reverso suma o resta al saldo. Va en cero si el
    reverso ya está registrado: el saldo leído ya lo incluye.
    """
    if not repo.instalado(conn):
        return []
    primero, ultimo = repo.rango_procesado(conn)
    if primero is None or ultimo is None or ultimo < desde:
        return []
    ajustes = []
    for id_cuenta in sorted(efectos):
        if repo.pagado_desde(conn, id_cuenta, desde):
            raise problema(
                409,
                "INTERES_YA_PAGADO",
                "El interés de esos días ya se pagó a la cuenta. Use una fecha posterior al último pago.",
            )
        ajustes += _de_cuenta(
            conn, id_cuenta, efectos[id_cuenta], max(desde, primero), ultimo
        )
    return ajustes


def _de_cuenta(
    conn: Connection, id_cuenta: int, efecto: Decimal, desde: date, hasta: date
) -> list[Ajuste]:
    registrados = {
        f.Fecha: f for f in repo.devengado_por_dia(conn, id_cuenta, desde, hasta)
    }
    por_pasivo: dict[int, Ajuste] = {}
    subproductos = set()
    for numero in range((hasta - desde).days + 1):
        dia = desde + timedelta(days=numero)
        # Sin fila: no es de ahorros o aún no estaba activa ese día.
        for fila in repo.al_corte(conn, dia, id_cuenta):
            saldo = fila.Saldo + efecto
            if saldo < 0:
                raise problema(
                    409,
                    "SALDO_HISTORICO_INSUFICIENTE",
                    f"El {dia:%d/%m/%Y} la cuenta quedaría en negativo sin esta operación. Use una fecha valor posterior.",
                )
            subproductos.add(fila.Subproducto)
            if fila.Subproducto is None or len(subproductos) > 1:
                raise problema(
                    409,
                    "INTERES_CAMBIO_PRODUCTO",
                    "La cuenta cambió de subproducto en esas fechas. Use una fecha valor posterior al cambio.",
                )
            calculado = _dia(conn, fila.Subproducto, dia, saldo, registrados.get(dia))
            if calculado is None:
                continue
            pasivo, ajustado = calculado
            ajuste = por_pasivo.setdefault(
                pasivo,
                Ajuste(id_cuenta, fila.Agencia, fila.Subproducto, pasivo, hasta),
            )
            ajuste.dias.append(ajustado)
    if not por_pasivo:
        return []
    acumulados = {f.IdPasivo: f for f in repo.pendientes(conn, hasta, id_cuenta)}
    for pasivo, ajuste in por_pasivo.items():
        previo = acumulados.get(pasivo)
        exacto = previo.Exacto if previo else CERO
        contable = previo.Contabilizado if previo else CERO
        # Mismo redondeo del devengo: lo contable es el acumulado exacto en centavos.
        ajuste.contabilizado = (
            max(CERO, pago.centavos(exacto + ajuste.interes)) - contable
        )
        if ajuste.contabilizado:
            ajuste.id_gasto = cuenta_contable(
                conn, ajuste.id_subproducto, "INTERES_GASTO", ajuste.dias[-1].fecha
            )
    return list(por_pasivo.values())


def _dia(
    conn: Connection, subproducto: int, dia: date, saldo: Decimal, registrado
) -> tuple[int, DiaAjustado] | None:
    """El día recalculado, o None si su interés no cambia."""
    if registrado is not None:
        tasa, pasivo = registrado.Tasa, registrado.IdPasivo
        anterior = registrado.Interes
    else:
        # Ese día no generó interés: la cuenta estaba en cero o la tasa era cero.
        condicion = condiciones_vigentes(
            conn, subproducto, dia, "SIS", incluir_reemplazadas=True
        )
        if condicion is None or not condicion["tasa_interes_anual"] or not saldo:
            return None
        tasa, anterior = condicion["tasa_interes_anual"], CERO
        pasivo = cuenta_contable(conn, subproducto, "INTERES_POR_PAGAR", dia)
    base = regla_calendario_vigente(conn, subproducto, dia).base_dias
    corregido = interes_diario(saldo, tasa, base) if saldo else CERO
    if corregido == anterior:
        return None
    return pasivo, DiaAjustado(dia, saldo, tasa, anterior, corregido)


def lineas(ajuste: Ajuste) -> dict[tuple[str, int], Decimal]:
    """El asiento del devengo, o el contrario si el interés disminuye."""
    if not ajuste.contabilizado or ajuste.id_gasto is None:
        return {}
    if ajuste.id_gasto == ajuste.id_pasivo:
        raise problema(
            409,
            "INTERES_ASIENTO_INVALIDO",
            "Gasto y pasivo de intereses deben ser distintos.",
        )
    monto = abs(ajuste.contabilizado)
    debe, haber = ajuste.id_gasto, ajuste.id_pasivo
    if ajuste.contabilizado < 0:
        debe, haber = haber, debe
    return {("DEBITO", debe): monto, ("CREDITO", haber): monto}


def registrar(
    conn: Connection,
    ajustes: list[Ajuste],
    *,
    id_transaccion: int,
    id_fecha_contable: int,
    actor: int,
    instante: datetime,
) -> None:
    """Guarda los ajustes y sus asientos en la transacción del reverso."""
    for ajuste in ajustes:
        esperado = lineas(ajuste)
        asiento = None
        if esperado:
            assert ajuste.id_gasto is not None
            asiento = pago.asiento_verificado(
                conn,
                OperacionContable(
                    codigo_plantilla=DEVENGO,
                    clave_evento=f"CTA-INTERES-AJUSTE:{id_transaccion}:{ajuste.id_cuenta}:{ajuste.id_pasivo}",
                    id_agencia=ajuste.agencia,
                    id_fecha_contable=id_fecha_contable,
                    id_usuario=actor,
                    fecha_hora=instante,
                    importes={"INTERES": abs(ajuste.contabilizado)},
                    cuentas_por_rol={
                        ("PRODUCTO", "INTERES_GASTO"): ajuste.id_gasto,
                        ("PRODUCTO", "INTERES_POR_PAGAR"): ajuste.id_pasivo,
                    },
                    invertida=ajuste.contabilizado < 0,
                ),
                esperado,
            )
        repo.guardar_ajuste(conn, id_transaccion, ajuste, asiento)
