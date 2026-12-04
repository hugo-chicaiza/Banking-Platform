from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.modules.creditos.pagos import (
    CuotaPendiente,
    MoraPendiente,
    distribuir_pago,
)


def cuota(
    id_: int,
    numero: int,
    vencimiento: date,
    *,
    capital: str = "100.00",
    interes: str = "20.00",
    seguros: str = "1.00",
    impuestos: str = "0.00",
    mora: tuple[MoraPendiente, ...] = (),
) -> CuotaPendiente:
    return CuotaPendiente(
        id_cuota=id_,
        numero=numero,
        vencimiento=vencimiento,
        capital=Decimal(capital),
        interes=Decimal(interes),
        seguros=Decimal(seguros),
        impuestos=Decimal(impuestos),
        moras=mora,
    )


def test_distribuye_pago_parcial_segun_contrato_y_conserva_total() -> None:
    exigible = cuota(
        1,
        1,
        date(2026, 12, 1),
        mora=(MoraPendiente(7, 3, Decimal("3.00")),),
    )

    (aplicado,) = distribuir_pago(Decimal("50.00"), (exigible,))

    assert aplicado.recargo_mora == Decimal("3.00")
    assert aplicado.interes == Decimal("20.00")
    assert aplicado.seguros == Decimal("1.00")
    assert aplicado.impuestos == Decimal("0.00")
    assert aplicado.capital == Decimal("26.00")
    assert aplicado.total == Decimal("50.00")


def test_older_quota_is_satisfied_before_the_next_quota() -> None:
    cuotas = (
        cuota(2, 2, date(2026, 12, 2)),
        cuota(1, 1, date(2026, 12, 1)),
    )

    aplicado = distribuir_pago(Decimal("121.00"), cuotas)

    assert [fila.id_cuota for fila in aplicado] == [1]
    assert aplicado[0].total == Decimal("121.00")
    assert len(aplicado) == 1


def test_rechaza_importe_mayor_a_exigible_para_derivar_abono_a_capital() -> None:
    with pytest.raises(HTTPException) as error:
        distribuir_pago(Decimal("122.00"), (cuota(1, 1, date(2026, 12, 1)),))

    assert error.value.status_code == 409
    assert error.value.detail["code"] == "MONTO_SUPERA_EXIGIBLE"


@pytest.mark.parametrize("monto", [Decimal("0.00"), Decimal("1.001"), Decimal("NaN")])
def test_rechaza_importes_cero_no_centavos_o_no_finitos(monto: Decimal) -> None:
    with pytest.raises(ValueError):
        distribuir_pago(monto, (cuota(1, 1, date(2026, 12, 1)),))


def test_aplica_mora_de_la_cuota_mas_antigua_antes_del_interes() -> None:
    primera = cuota(
        1,
        1,
        date(2026, 12, 1),
        mora=(MoraPendiente(7, 10, Decimal("3.00")),),
    )
    segunda = cuota(
        2,
        2,
        date(2026, 12, 2),
        mora=(MoraPendiente(8, 4, Decimal("2.00")),),
    )

    aplicado = distribuir_pago(Decimal("8.00"), (segunda, primera))

    assert [fila.id_cuota for fila in aplicado] == [1]
    assert aplicado[0].recargo_mora == Decimal("3.00")
    assert aplicado[0].interes == Decimal("5.00")
    assert len(aplicado) == 1


def test_rechaza_cuotas_duplicadas_en_la_distribucion() -> None:
    original = cuota(1, 1, date(2026, 12, 1))

    with pytest.raises(ValueError, match="cuotas duplicadas"):
        distribuir_pago(Decimal("10.00"), (original, original))


def test_rechaza_moras_duplicadas_en_cuotas_distintas() -> None:
    mora = MoraPendiente(7, 1, Decimal("2.00"))
    cuotas = (
        cuota(1, 1, date(2026, 12, 1), mora=(mora,)),
        cuota(2, 2, date(2026, 12, 2), mora=(mora,)),
    )

    with pytest.raises(ValueError, match="moras duplicadas"):
        distribuir_pago(Decimal("10.00"), cuotas)
