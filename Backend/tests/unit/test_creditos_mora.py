from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.modules.creditos.mora import (
    PagoCapital,
    _procesar_cuota,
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


def test_procesa_periodo_de_mora_con_condiciones_confirmadas(monkeypatch) -> None:
    from app.modules.creditos import mora

    condiciones = {
        "plazoMinimoMeses": 1,
        "plazoMaximoMeses": 24,
        "sistemasAmortizacion": ["FRANCES"],
        "frecuencia": "Mensual",
        "diasGraciaMora": 0,
    }
    recargos = [
        {"diasDesde": 1, "diasHasta": None, "recargoSobreTasa": Decimal("5.0000")}
    ]
    monkeypatch.setattr(
        mora.configuracion,
        "vigente",
        lambda _c, clase, *_a, **_k: (
            condiciones if clase == "condiciones" else recargos
        ),
    )
    monkeypatch.setattr(mora.configuracion, "alcance", lambda *_a: {"IdTipoCredito": 6})
    monkeypatch.setattr(
        mora,
        "_condiciones",
        lambda *_a: mora.Condiciones.model_validate(condiciones),
    )
    monkeypatch.setattr(
        mora,
        "_recargo",
        lambda *_a: mora.Recargo.model_validate(recargos[0]),
    )

    class Resultado:
        rowcount = 1

        def __init__(self, filas=()):
            self.filas = list(filas)

        def mappings(self):
            return self

        def all(self):
            return self.filas

        def __iter__(self):
            return iter(self.filas)

    conn = Mock()
    conn.execute.side_effect = [Resultado(), Resultado(), Resultado(), Resultado()]
    fila = SimpleNamespace(
        IdSubProducto=2,
        IdCuota=8,
        Vencimiento=date(2026, 12, 1),
        CapitalOriginal=Decimal("100.00"),
        TasaNominalAnual=Decimal("0.12"),
        IdCredito=9,
        Numero=1,
    )

    assert _procesar_cuota(conn, fila, date(2026, 12, 2), "trace-7", {}) == (1, 0)
    assert (
        conn.execute.call_count == 4
    )  # pagos, periodos, inserción idempotente, auditoría
    parametros = conn.execute.call_args_list[2].args[1]
    assert parametros["capital"] == Decimal("100.00")
    assert parametros["mora"] == Decimal("0.04")
    assert parametros["fecha"] == date(2026, 12, 2)


def test_recargo_elige_unico_rango_vigente_y_reutiliza_cache(monkeypatch) -> None:
    from app.modules.creditos import mora

    filas = [{"diasDesde": 1, "diasHasta": 30, "recargoSobreTasa": Decimal("5.0000")}]
    vigente = Mock(return_value=filas)
    monkeypatch.setattr(mora.configuracion, "alcance", lambda *_a: {"IdTipoCredito": 6})
    monkeypatch.setattr(mora.configuracion, "vigente", vigente)
    cache = {}

    recargo = mora._recargo(Mock(), 2, date(2026, 12, 2), 2, cache)

    assert recargo is not None and recargo.recargo_sobre_tasa == Decimal("5.0000")
    assert mora._recargo(Mock(), 2, date(2026, 12, 2), 20, cache) == recargo
    vigente.assert_called_once()
