"""Series de billetes en el mismo acto del depósito: regla única de Caja (CAJ-10).

La usa el cobro de crédito en efectivo (E9-09). Antes vivía duplicada en
`creditos/pagos_api.py`; el código de error y la huella idempotente no cambian.
"""

from typing import cast

import pytest
from fastapi import HTTPException

from app.modules.caja import service as caja
from app.modules.caja.reintentos import huella_peticion
from app.modules.caja.schemas import (
    DepositoVentanilla,
    Desglose,
    SeriesBilletesRequest,
)
from app.modules.creditos import pagos_api

_DESGLOSE = [
    Desglose(id_denominacion=5, cantidad=2),
    Desglose(id_denominacion=7, cantidad=3),
]


def _pieza(denominacion: int, *series: str) -> SeriesBilletesRequest:
    return SeriesBilletesRequest(
        id_denominacion=denominacion,
        cantidad_declarada=len(series),
        series=list(series),
    )


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return cast(dict[str, str], error.value.detail)["code"]


@pytest.mark.parametrize(
    ("exigidas", "piezas"),
    [
        (None, []),
        ([], []),
        ([5], [_pieza(5, "A1", "A2")]),
        ([5, 7], [_pieza(7, "B1", "B2", "B3"), _pieza(5, "A1", "A2")]),
        # Una denominación exigida que no viene en el desglose no pide series.
        ([5, 9], [_pieza(5, "A1", "A2")]),
    ],
)
def test_acepta_una_serie_por_billete_exigido(exigidas, piezas):
    caja.validar_series_del_desglose(_DESGLOSE, exigidas, piezas)


@pytest.mark.parametrize(
    ("exigidas", "piezas"),
    [
        # Faltan las series de una denominación exigida.
        ([5], []),
        ([5, 7], [_pieza(5, "A1", "A2")]),
        # Sobran: series de una denominación que la política no exige.
        (None, [_pieza(5, "A1", "A2")]),
        ([5], [_pieza(5, "A1", "A2"), _pieza(7, "B1", "B2", "B3")]),
        # Cantidad distinta del desglose.
        ([5], [_pieza(5, "A1")]),
        ([5], [_pieza(5, "A1", "A2", "A3")]),
        # La misma denominación dos veces.
        ([5], [_pieza(5, "A1"), _pieza(5, "A2")]),
        # Repetidas entre denominaciones, sin distinguir mayúsculas (como el SQL).
        ([5, 7], [_pieza(5, "A1", "A2"), _pieza(7, "a1", "B2", "B3")]),
    ],
)
def test_rechaza_series_que_no_corresponden_al_desglose(exigidas, piezas):
    with pytest.raises(HTTPException) as error:
        caja.validar_series_del_desglose(_DESGLOSE, exigidas, piezas)
    assert error.value.status_code == 409
    assert _codigo(error) == "SERIES_EFECTIVO_NO_COINCIDEN"


def test_sin_desglose_solo_acepta_sin_series():
    caja.validar_series_del_desglose(None, [5], [])
    with pytest.raises(HTTPException):
        caja.validar_series_del_desglose(None, [5], [_pieza(5, "A1")])


def test_normaliza_como_la_intercalacion_de_billete_serie():
    assert caja.normalizar_serie(" ab12 ") == "AB12"


def test_credito_ya_no_tiene_regla_propia_de_series():
    assert not hasattr(pagos_api, "_validar_series_efectivo")


def test_huella_del_cobro_con_series_no_cambia():
    """La huella idempotente de los cobros ya registrados se conserva.

    El cobro de crédito usa ahora el depósito de Caja, que recibe las piezas.
    """
    deposito = DepositoVentanilla.model_validate(
        {
            "idCuenta": 1,
            "monto": "60.00",
            "registroUnico": "abcdefabcdef",
            "desglose": [{"idDenominacion": 5, "cantidad": 2}],
            "piezas": [
                {"idDenominacion": 5, "cantidadDeclarada": 2, "series": ["b2", "A1"]}
            ],
        }
    )
    # Calculada en develop 45a6e0af, antes de mover la regla a Caja.
    assert (
        huella_peticion(deposito).hex()
        == "72f03cdcf219458e41255fc20c8360d34feaf59ec2bbe03e9bda37950cebceeb"
    )
