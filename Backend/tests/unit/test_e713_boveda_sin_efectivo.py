"""E7-13 #63, criterio 3: un egreso mayor que el saldo de la bóveda es 409 BOVEDA_SIN_EFECTIVO."""

from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.boveda import repository as repo
from app.modules.boveda import service

BOVEDA = {
    "id_boveda": 1,
    "id_agencia": "001",
    "estado": "A",
    "saldo_actual": Decimal(200),
}
INVENTARIO = [{"id_denominacion": 1, "cantidad_actual": 10, "valor": Decimal(20)}]


def _detalle(error: pytest.ExceptionInfo[HTTPException]) -> tuple[int, str]:
    return error.value.status_code, cast(dict[str, str], error.value.detail)["code"]


@pytest.fixture
def inventario(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repo, "inventarios", lambda _c, ids: {ids[0]: INVENTARIO})


def _aplicar(piezas: dict[int, int], valores: dict[int, Decimal]) -> Any:
    return service._aplicar(
        MagicMock(),
        dict(BOVEDA),
        "EnvioExcedente",
        False,
        piezas,
        valores,
        7,
        9,
        1,
        None,
    )


@pytest.mark.usefixtures("inventario")
@pytest.mark.parametrize(
    ("piezas", "valores", "esperado"),
    [
        # 11 x 20 = 220 > 200 de saldo.
        ({1: 11}, {1: Decimal(20)}, (409, "BOVEDA_SIN_EFECTIVO")),
        # El saldo alcanza, pero la bóveda no tiene esa denominación.
        ({2: 1}, {2: Decimal(10)}, (422, "SALDO_INSUFICIENTE")),
    ],
)
def test_egreso_distingue_saldo_y_denominacion(
    piezas: dict[int, int], valores: dict[int, Decimal], esperado: tuple[int, str]
) -> None:
    with pytest.raises(HTTPException) as error:
        _aplicar(piezas, valores)
    assert _detalle(error) == esperado


@pytest.mark.usefixtures("inventario")
@pytest.mark.parametrize("piezas", [{1: 11}, {2: 1}])
def test_atm_conserva_su_codigo_para_cualquier_faltante(
    monkeypatch: pytest.MonkeyPatch, piezas: dict[int, int]
) -> None:
    monkeypatch.setattr(repo, "obtener_boveda", lambda *_a, **_k: dict(BOVEDA))
    monkeypatch.setattr(
        repo,
        "denominaciones",
        lambda _c, ids, *, validar_vigencia=True: {
            i: {"valor": Decimal(20 if i == 1 else 10), "estado": "A"} for i in ids
        },
    )
    conn = MagicMock()
    conn.in_transaction.return_value = True
    with pytest.raises(HTTPException) as error:
        service.movimiento_efectivo_atm(
            conn,
            1,
            "AbastecimientoATM",
            piezas,
            actor=7,
            autorizador=9,
            fecha_contable=1,
            observaciones=None,
            agencia="001",
        )
    assert _detalle(error) == (422, "BOVEDA_SIN_DENOMINACION")
