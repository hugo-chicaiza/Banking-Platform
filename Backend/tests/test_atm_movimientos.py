"""ATM-07: solo cuentas de la sesión, máximo 10, más reciente primero."""
# pyright: reportArgumentType=false, reportCallIssue=false, reportIndexIssue=false, reportOptionalSubscript=false

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.modules.atm import movimientos as mv


class _Filas:
    def __init__(self, filas):
        self.filas = filas

    def mappings(self):
        return self.filas


def _fila(i):
    return {
        "IdMovimiento": i,
        "IdTransaccion": 100 + i,
        "NumeroComprobante": "ATM-1 ",
        "TipoTransaccion": "Retiro",
        "TipoMovimiento": "D",
        "RolCuenta": None,
        "Monto": Decimal(40),
        "SaldoAnterior": Decimal(1000),
        "SaldoPosterior": Decimal(960),
        "FechaContable": date(2026, 12, 7),
        "FechaHoraSistema": datetime(2026, 12, 7, 10, 0),
        "IdCanal": 2,
    }


def test_cuenta_ajena_a_la_sesion_es_404_sin_consultar():
    conn = SimpleNamespace(execute=lambda *a, **k: pytest.fail("no debe consultar"))
    with pytest.raises(HTTPException) as e:
        mv.ultimos(conn, SimpleNamespace(cuentas=(77,)), 99, 10)
    assert e.value.status_code == 404


def test_limite_se_acota_a_diez_y_se_mapea():
    capturado = {}

    def execute(sql, params):
        capturado.update(params)
        return _Filas([_fila(2), _fila(1)])

    conn = SimpleNamespace(execute=execute)
    r = mv.ultimos(conn, SimpleNamespace(cuentas=(77,)), 77, 50)
    assert capturado["limite"] == 10 and capturado["cuenta"] == 77
    assert [m.id_movimiento for m in r] == [2, 1]
    assert r[0].numero_comprobante == "ATM-1" and r[0].tipo_movimiento == "D"


def test_cuenta_sin_movimientos_devuelve_arreglo_vacio():
    conn = SimpleNamespace(execute=lambda *a, **k: _Filas([]))
    assert mv.ultimos(conn, SimpleNamespace(cuentas=(77,)), 77, 10) == []
