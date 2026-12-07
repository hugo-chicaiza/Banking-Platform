from datetime import date
from decimal import Decimal

import pytest

from app.modules.creditos.mora import (
    PagoCapital,
    capital_vencido_en_fecha,
    fechas_mora_pendientes,
    recargo_diario,
    tasa_mora_anual,
)


def test_tasa_mora_aplica_recargo_porcentual_sobre_la_tasa_nominal() -> None:
    assert tasa_mora_anual(Decimal("0.1200"), Decimal(5)) == Decimal("0.1260000")


def test_recargo_diario_redondea_a_centavos_half_up() -> None:
    assert recargo_diario(Decimal("100.00"), Decimal("0.1260000")) == Decimal("0.04")


@pytest.mark.parametrize("recargo", [Decimal("10.01"), Decimal("-0.01")])
def test_rechaza_recargo_fuera_del_maximo_regulatorio(recargo: Decimal) -> None:
    with pytest.raises(ValueError, match="fuera de límites"):
        tasa_mora_anual(Decimal("0.12"), recargo)


def test_recupera_fechas_omitidas_en_orden_sin_repetir_periodos_existentes() -> None:
    fechas = fechas_mora_pendientes(
        date(2026, 12, 1),
        1,
        date(2026, 12, 5),
        frozenset({date(2026, 12, 3)}),
    )

    assert fechas == (date(2026, 12, 4), date(2026, 12, 5))


def test_no_devenga_durante_gracia() -> None:
    assert (
        fechas_mora_pendientes(date(2026, 12, 1), 3, date(2026, 12, 4), frozenset())
        == ()
    )


def test_calcula_capital_vencido_segun_fecha_de_pago_y_reverso() -> None:
    pagos = (
        PagoCapital(Decimal("20.00"), date(2026, 12, 3), None),
        PagoCapital(Decimal("10.00"), date(2026, 12, 4), date(2026, 12, 6)),
    )

    assert capital_vencido_en_fecha(
        Decimal("100.00"), pagos, date(2026, 12, 3)
    ) == Decimal("100.00")
    assert capital_vencido_en_fecha(
        Decimal("100.00"), pagos, date(2026, 12, 4)
    ) == Decimal("80.00")
    assert capital_vencido_en_fecha(
        Decimal("100.00"), pagos, date(2026, 12, 7)
    ) == Decimal("80.00")


def test_rechaza_historial_de_capital_inconsistente() -> None:
    pagos = (PagoCapital(Decimal("110.00"), date(2026, 12, 3), None),)
    with pytest.raises(ValueError, match="no cuadra"):
        capital_vencido_en_fecha(Decimal("100.00"), pagos, date(2026, 12, 4))
