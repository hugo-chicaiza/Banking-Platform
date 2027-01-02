"""PAR-I05 (#877): qué saldo, interés y asiento dejaría un reverso de ventanilla.

Usa las mismas reglas que la solicitud (`reversos`), sin jornada ni efectivo: esos se
comprueban al pedirlo.
"""

from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, Money
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.service import obtener_fecha_contable_actual
from app.modules.cuentas import intereses_ajuste
from app.modules.transacciones import repository as repo
from app.modules.transacciones import reversos

CERO = Decimal(0)
Lado = Literal["DEBITO", "CREDITO"]


class DiaInteres(CamelModel):
    fecha: date
    saldo: Money
    tasa: Decimal
    interes_anterior: Decimal
    interes_corregido: Decimal


class CuentaReverso(CamelModel):
    id_cuenta: int
    numero_cuenta: str
    saldo_actual: Money
    saldo_resultante: Money
    ajuste_interes: Money
    dias: list[DiaInteres]


class LineaReverso(CamelModel):
    codigo_cuenta: str
    nombre_cuenta: str
    tipo_movimiento: Lado
    monto: Money


class AsientoReverso(CamelModel):
    origen: Literal["Reverso", "AjusteInteres"]
    lineas: list[LineaReverso]


class VistaPreviaReverso(CamelModel):
    id_transaccion: int
    fecha_operacion: date
    fecha_contable: date
    fecha_valor: date
    cuentas: list[CuentaReverso]
    asientos: list[AsientoReverso]


def consultar(
    conn: Connection, id_transaccion: int, agencia: str, fecha_valor: date | None
) -> VistaPreviaReverso:
    original = reversos.operacion_original(
        conn, id_transaccion, agencia, bloquear=False
    )
    cobros = reversos.cobros_de(conn, original)
    reversos.exigir_saldo(
        conn, repo.movimientos_de_transaccion(conn, id_transaccion), cobros
    )
    hoy = obtener_fecha_contable_actual(conn)["fecha"]
    valor = fecha_valor or hoy
    efectos = reversos.efectos_en_cuentas(conn, original, cobros)
    ajustes: list[intereses_ajuste.Ajuste] = []
    if fecha_valor is not None:
        reversos.exigir_fecha_valor(conn, original, valor, hoy)
        ajustes = intereses_ajuste.calcular(conn, efectos, valor)
    dia = contabilidad.obtener_por_id(conn, int(original["IdFechaContable"]))
    if dia is None:
        raise problema(
            409,
            "TRANSACCION_INCONSISTENTE",
            "La transacción no tiene una fecha contable válida.",
        )
    return VistaPreviaReverso(
        id_transaccion=id_transaccion,
        fecha_operacion=dia["fecha"],
        fecha_contable=hoy,
        fecha_valor=valor,
        cuentas=_cuentas(conn, efectos, ajustes),
        asientos=_asientos(
            conn, [id_transaccion, *(c["IdTransaccion"] for c in cobros)], ajustes
        ),
    )


def _cuentas(
    conn: Connection,
    efectos: dict[int, Decimal],
    ajustes: list[intereses_ajuste.Ajuste],
) -> list[CuentaReverso]:
    filas = conn.execute(
        text("""
            SELECT IdCuenta,NumeroCuenta,Saldo FROM Cuentas.Cuenta
            WHERE IdCuenta IN :cuentas ORDER BY IdCuenta
        """).bindparams(bindparam("cuentas", expanding=True)),
        {"cuentas": list(efectos)},
    ).all()
    return [
        CuentaReverso(
            id_cuenta=f.IdCuenta,
            numero_cuenta=f.NumeroCuenta.strip(),
            saldo_actual=f.Saldo,
            saldo_resultante=f.Saldo + efectos[f.IdCuenta],
            ajuste_interes=sum(
                (a.contabilizado for a in ajustes if a.id_cuenta == f.IdCuenta), CERO
            ),
            dias=sorted(
                (
                    DiaInteres(
                        fecha=d.fecha,
                        saldo=d.saldo,
                        tasa=d.tasa,
                        interes_anterior=d.anterior,
                        interes_corregido=d.corregido,
                    )
                    for a in ajustes
                    if a.id_cuenta == f.IdCuenta
                    for d in a.dias
                ),
                key=lambda d: d.fecha,
            ),
        )
        for f in filas
    ]


def _asientos(
    conn: Connection,
    transacciones: list[int],
    ajustes: list[intereses_ajuste.Ajuste],
) -> list[AsientoReverso]:
    """Los contrarios de los asientos registrados y el del ajuste de interés."""
    contrario: dict[str, Lado] = {"DEBITO": "CREDITO", "CREDITO": "DEBITO"}
    partidas: list[tuple[Literal["Reverso", "AjusteInteres"], list]] = []
    for id_asiento in conn.scalars(
        text("""
            SELECT IdAsientoContable FROM Contabilidad.AsientoContable
            WHERE IdTransaccion IN :ids ORDER BY IdAsientoContable
        """).bindparams(bindparam("ids", expanding=True)),
        {"ids": transacciones},
    ):
        partidas.append(
            (
                "Reverso",
                [
                    (
                        m["id_cuenta_contable"],
                        contrario[m["tipo_movimiento"]],
                        m["monto"],
                    )
                    for m in contabilidad.movimientos_asiento(conn, id_asiento)
                ],
            )
        )
    for ajuste in ajustes:
        if esperado := intereses_ajuste.lineas(ajuste):
            partidas.append(
                ("AjusteInteres", [(c, lado, m) for (lado, c), m in esperado.items()])
            )
    usadas = {cuenta for _, lineas in partidas for cuenta, _, _ in lineas}
    if not usadas:
        return []
    nombres = {
        f.IdCuentaContable: (f.CodigoCuenta, f.NombreCuenta)
        for f in conn.execute(
            text("""
                SELECT IdCuentaContable,CodigoCuenta,NombreCuenta
                FROM Contabilidad.CuentasContables WHERE IdCuentaContable IN :ids
            """).bindparams(bindparam("ids", expanding=True)),
            {"ids": sorted(usadas)},
        )
    }
    return [
        AsientoReverso(
            origen=origen,
            lineas=[
                LineaReverso(
                    codigo_cuenta=nombres[cuenta][0],
                    nombre_cuenta=nombres[cuenta][1],
                    tipo_movimiento=lado,
                    monto=monto,
                )
                for cuenta, lado, monto in lineas
            ],
        )
        for origen, lineas in partidas
    ]
