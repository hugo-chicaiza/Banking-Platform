"""Conciliación de bandas por crédito y resumen por agencia y subproducto."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from itertools import pairwise

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.contabilidad import repository
from app.modules.contabilidad.asientos import OperacionContable
from app.modules.creditos.cartera_devengo import (
    _asentar,
    _bandas_vigentes,
    _cartera_destino,
    _cartera_origen,
)
from app.modules.creditos.devengo import BaseDevengo
from app.modules.creditos.devengo_cierre import cartera_al_corte


@dataclass(frozen=True)
class RepartoBandas:
    debitos: dict[int, Decimal]
    creditos: dict[int, Decimal]
    variacion_por_credito: dict[int, dict[int, Decimal]] = field(default_factory=dict)


def preparar(
    conn: Connection,
    fecha: date,
    cartera: Iterable[tuple[BaseDevengo, bool]],
) -> dict[tuple[str, int], RepartoBandas]:
    por_subproducto: dict[tuple[str, int], dict[int, Decimal]] = defaultdict(
        lambda: defaultdict(Decimal)
    )
    por_credito: dict[tuple[str, int], dict[int, dict[int, Decimal]]] = defaultdict(
        dict
    )
    vistos: set[int] = set()
    for base, suspendida in cartera:
        if base.credito in vistos:
            raise problema(
                409, "COHORTE_CARTERA_DUPLICADA", "El crédito se repite en el cierre."
            )
        vistos.add(base.credito)
        origen = _cartera_origen(conn, base.credito, fecha)
        destino = _cartera_destino(conn, base, fecha, suspendida)
        if (
            sum(origen.values(), Decimal(0)) != base.saldo
            or sum(destino.values(), Decimal(0)) != base.saldo
        ):
            raise problema(
                409,
                "BANDAS_CAPITAL_NO_CONCILIADO",
                "El mayor o el plan vigente difieren del capital al corte.",
            )
        grupo = (base.agencia, base.subproducto)
        acumulado = por_subproducto[grupo]
        variacion = por_credito[grupo][base.credito] = {}
        for cuenta in origen.keys() | destino.keys():
            monto = destino.get(cuenta, Decimal(0)) - origen.get(cuenta, Decimal(0))
            if monto:
                variacion[cuenta] = monto
                acumulado[cuenta] += monto
    return {
        grupo: RepartoBandas(
            {cuenta: monto for cuenta, monto in movimientos.items() if monto > 0},
            {cuenta: -monto for cuenta, monto in movimientos.items() if monto < 0},
            por_credito[grupo],
        )
        for grupo, movimientos in por_subproducto.items()
    }


def validar_cinco_bandas(conn: Connection, fecha: date) -> None:
    vigentes = _bandas_vigentes(conn, fecha).get("PorVencer", [])
    if (
        len(vigentes) != 5
        or vigentes[0].dias_desde not in (0, 1)
        or vigentes[-1].dias_hasta is not None
        or any(
            desde.dias_hasta is None or desde.dias_hasta + 1 != hasta.dias_desde
            for desde, hasta in pairwise(vigentes)
        )
    ):
        raise problema(
            409,
            "BANDAS_MADURACION_INCOMPLETAS",
            "El corte requiere cinco bandas vigentes y contiguas para cartera por vencer.",
        )


def contabilizar(
    conn: Connection,
    *,
    fecha: date,
    id_fecha: int,
    actor: int,
    instante: datetime,
    cartera: Iterable[tuple[BaseDevengo, bool]],
) -> int:
    repository.bloquear_contabilizacion(conn)
    nuevos = 0
    for (agencia, subproducto), reparto in preparar(conn, fecha, cartera).items():
        params = {
            "anio": fecha.year,
            "mes": fecha.month,
            "agencia": agencia,
            "subproducto": subproducto,
        }
        previo = conn.execute(
            text("""
            SELECT IdMaduracion FROM Credito.CreditoMaduracionMes WITH(UPDLOCK,HOLDLOCK)
            WHERE Anio=:anio AND Mes=:mes AND IdAgencia=:agencia AND IdSubProducto=:subproducto
        """),
            params,
        ).scalar_one_or_none()
        if previo is not None:
            continue
        importe = sum(reparto.debitos.values(), Decimal(0))
        asiento = None
        if importe != sum(reparto.creditos.values(), Decimal(0)):
            raise problema(
                409, "BANDAS_CAPITAL_NO_CONCILIADO", "El asiento de bandas no cuadra."
            )
        if importe:
            asiento = _asentar(
                conn,
                OperacionContable(
                    "CREDITO_RECLASIFICACION",
                    f"CRE-BANDAS:{fecha:%Y%m}:{agencia}:{subproducto}",
                    agencia,
                    id_fecha,
                    actor,
                    instante,
                    {"CAPITAL_ORIGEN": importe, "CAPITAL_DESTINO": importe},
                    distribuciones={
                        ("PRODUCTO", "CARTERA", "CAPITAL_DESTINO"): reparto.debitos,
                        ("PRODUCTO", "CARTERA", "CAPITAL_ORIGEN"): reparto.creditos,
                    },
                ),
                {
                    **{
                        ("DEBITO", cuenta): monto
                        for cuenta, monto in reparto.debitos.items()
                    },
                    **{
                        ("CREDITO", cuenta): monto
                        for cuenta, monto in reparto.creditos.items()
                    },
                },
            )
        id_maduracion = conn.execute(
            text("""
            INSERT Credito.CreditoMaduracionMes(Anio,Mes,IdAgencia,IdSubProducto,IdFechaContable,IdAsiento)
            OUTPUT inserted.IdMaduracion
            VALUES(:anio,:mes,:agencia,:subproducto,:fecha,:asiento)
        """),
            {**params, "fecha": id_fecha, "asiento": asiento},
        ).scalar_one()
        filas = [
            {"id": id_maduracion, "credito": credito, "cuenta": cuenta, "monto": monto}
            for credito, variacion in reparto.variacion_por_credito.items()
            for cuenta, monto in variacion.items()
        ]
        if filas:
            conn.execute(
                text("""
                INSERT Credito.CreditoMaduracionDetalle(IdMaduracion,IdCredito,IdCuentaContable,Diferencia)
                VALUES(:id,:credito,:cuenta,:monto)
            """),
                filas,
            )
        nuevos += 1
    return nuevos


def aplicar_mes(
    conn: Connection, *, fecha: date, id_fecha: int, actor: int, instante: datetime
) -> int:
    cartera = [
        (
            BaseDevengo(
                fila.IdCredito,
                fila.Agencia,
                fila.IdSubProducto,
                str(fila.Condicion).upper(),
                fila.Capital,
                fila.TasaNominalAnual,
            ),
            bool(fila.Suspendida),
        )
        for fila in cartera_al_corte(conn, fecha)
    ]
    return contabilizar(
        conn,
        fecha=fecha,
        id_fecha=id_fecha,
        actor=actor,
        instante=instante,
        cartera=cartera,
    )
