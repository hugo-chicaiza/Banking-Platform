from datetime import date
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos.pagos import (
    CuotaAplicada,
    CuotaPendiente,
    PagoCredito,
    _cuotas_exigibles,
    _datos_credito,
    preparar_pago,
    registrar_pago,
)


class Resultado:
    def __init__(self, filas=(), fila=None):
        self.filas = list(filas)
        self.fila = fila

    def mappings(self):
        return self

    def all(self):
        return self.filas

    def one_or_none(self):
        return self.fila


def test_cuotas_exigibles_sin_saldo_no_consulta_moras():
    conn = Mock()
    conn.execute.return_value = Resultado()

    assert _cuotas_exigibles(conn, 8, date(2026, 12, 1)) == ()
    conn.execute.assert_called_once()


def test_cuotas_exigibles_construye_saldos_y_ignora_mora_liquidada_o_cero():
    cuota = {
        "IdCuota": 3,
        "Numero": 1,
        "Vencimiento": date(2026, 12, 1),
        "Capital": Decimal("40.00"),
        "Interes": Decimal("3.00"),
        "Seguros": Decimal("1.00"),
        "Impuestos": Decimal("0.50"),
    }
    moras = [
        {
            "IdMora": 20,
            "IdCuota": 3,
            "DiasMora": 8,
            "FechaInicioMora": date(2026, 11, 2),
            "Saldo": Decimal("2.50"),
        },
        {
            "IdMora": 21,
            "IdCuota": 3,
            "DiasMora": 9,
            "FechaInicioMora": date(2026, 11, 3),
            "Saldo": Decimal("0.00"),
        },
    ]
    conn = Mock()
    conn.execute.side_effect = [Resultado([cuota]), Resultado(moras)]

    (resultado,) = _cuotas_exigibles(conn, 8, date(2026, 12, 1))

    assert resultado.id_cuota == 3
    assert (
        resultado.capital,
        resultado.interes,
        resultado.seguros,
        resultado.impuestos,
    ) == (Decimal("40.00"), Decimal("3.00"), Decimal("1.00"), Decimal("0.50"))
    assert [(m.id_mora, m.saldo) for m in resultado.moras] == [(20, Decimal("2.50"))]


@pytest.mark.parametrize("saldo", [Decimal("-0.01")])
def test_cuotas_exigibles_rechaza_saldo_de_mora_negativo(saldo):
    conn = Mock()
    conn.execute.side_effect = [
        Resultado(
            [
                {
                    "IdCuota": 3,
                    "Numero": 1,
                    "Vencimiento": date(2026, 12, 1),
                    "Capital": 1,
                    "Interes": 0,
                    "Seguros": 0,
                    "Impuestos": 0,
                }
            ]
        ),
        Resultado(
            [
                {
                    "IdMora": 20,
                    "IdCuota": 3,
                    "DiasMora": 8,
                    "FechaInicioMora": date(2026, 11, 2),
                    "Saldo": saldo,
                }
            ]
        ),
    ]
    with pytest.raises(HTTPException) as error:
        _cuotas_exigibles(conn, 8, date(2026, 12, 1))
    assert error.value.status_code == 409


@pytest.mark.parametrize(
    ("fila", "agencia", "codigo"),
    [
        (None, "001", "CREDITO_NO_ENCONTRADO"),
        ({"IdAgencia": "002", "Estado": "Vigente"}, "001", "CREDITO_NO_ENCONTRADO"),
        ({"IdAgencia": "001", "Estado": "Cancelado"}, "001", "CREDITO_NO_VIGENTE"),
        (
            {
                "IdAgencia": "001",
                "Estado": "Vigente",
                "EstadoCuenta": "Bloqueada",
                "Titular": 2,
                "IdCliente": 2,
                "AgenciaCuenta": "001",
            },
            "001",
            "CUENTA_PAGO_NO_HABILITADA",
        ),
    ],
)
def test_datos_credito_rechaza_inconsistencias_de_agencia_estado_y_cuenta(
    fila, agencia, codigo
):
    conn = Mock()
    conn.execute.return_value = Resultado(fila=fila)
    with pytest.raises(HTTPException) as error:
        _datos_credito(conn, 8, agencia, 10)
    assert error.value.status_code in {404, 409}
    assert cast(dict[str, str], error.value.detail)["code"] == codigo


def test_datos_credito_devuelve_fila_valida():
    fila = {
        "IdCredito": 8,
        "IdCliente": 2,
        "IdAgencia": "001 ",
        "IdSubProducto": 3,
        "Condicion": "VENCIDA",
        "EstadoCartera": "Vencida",
        "Estado": "Vigente",
        "IdCuenta": 10,
        "EstadoCuenta": "Activa",
        "Titular": 2,
        "AgenciaCuenta": "001 ",
    }
    conn = Mock()
    conn.execute.return_value = Resultado(fila=fila)
    assert _datos_credito(conn, 8, "001", 10) == fila


def test_preparar_pago_normaliza_estado_y_usa_saldos_exigibles(monkeypatch):
    from app.modules.creditos import pagos

    monkeypatch.setattr(
        pagos,
        "_datos_credito",
        lambda *_a: {
            "IdCliente": 2,
            "IdSubProducto": 3,
            "Condicion": "VENCIDA",
            "EstadoCartera": "PorVencer",
        },
    )
    cuota = CuotaPendiente(
        1,
        1,
        date(2026, 12, 1),
        Decimal("8.00"),
        Decimal("2.00"),
        Decimal(0),
        Decimal(0),
    )
    monkeypatch.setattr(pagos, "_cuotas_exigibles", lambda *_a: (cuota,))

    pago = preparar_pago(
        Mock(),
        id_credito=8,
        id_cuenta_origen=10,
        agencia="001",
        monto=Decimal("10.00"),
        fecha=date(2026, 12, 1),
    )

    assert (pago.id_cliente, pago.id_subproducto_credito, pago.condicion) == (
        2,
        3,
        "VENCIDA",
    )
    assert pago.estado_cartera == "POR_VENCER"
    assert pago.capital == Decimal("8.00") and pago.interes == Decimal("2.00")


class ResultadoEscritura:
    def __init__(self, valor=None, rowcount=1, fila=None):
        self.valor, self.rowcount, self.fila = valor, rowcount, fila

    def scalar_one(self):
        return self.valor

    def mappings(self):
        return self

    def one(self):
        return self.fila


def _pago_total() -> PagoCredito:
    cuota = CuotaAplicada(
        1,
        1,
        date(2026, 12, 1),
        Decimal("8.00"),
        Decimal("2.00"),
        Decimal(0),
        Decimal(0),
        (),
    )
    return PagoCredito(
        8,
        2,
        "001",
        3,
        "VENCIDA",
        "POR_VENCER",
        10,
        Decimal("10.00"),
        date(2026, 12, 1),
        (cuota,),
    )


@pytest.mark.parametrize("saldo_cuotas", [1, 0])
def test_registra_pago_y_actualiza_capital_con_transaccion(saldo_cuotas):
    conn = Mock()
    conn.in_transaction.return_value = True
    filas = [
        ResultadoEscritura(valor=44),  # asignación del pago
        ResultadoEscritura(),  # acumulados de cuota
        ResultadoEscritura(),  # mora liquidada
        ResultadoEscritura(rowcount=1),  # capital pendiente
        ResultadoEscritura(valor=saldo_cuotas),  # cuotas no pagadas
    ]
    if saldo_cuotas == 0:
        filas.extend(
            [
                ResultadoEscritura(rowcount=1),
                ResultadoEscritura(
                    fila={
                        "IdSolicitud": 5,
                        "IdRetencionGarantia": None,
                        "IdCuentaDesembolso": 10,
                    }
                ),
                ResultadoEscritura(),  # liberación de garantes
            ]
        )
    filas.append(ResultadoEscritura())  # evento
    conn.execute.side_effect = filas

    registrar_pago(conn, _pago_total(), 77, 9)

    assert conn.execute.call_count == len(filas)
    assert conn.execute.call_args_list[0].args[1]["transaccion"] == 77


def test_registrar_pago_exige_transaccion_monetaria_activa():
    conn = Mock()
    conn.in_transaction.return_value = False
    with pytest.raises(RuntimeError, match="transacci\u00f3n monetaria activa"):
        registrar_pago(conn, _pago_total(), 77, 9)
