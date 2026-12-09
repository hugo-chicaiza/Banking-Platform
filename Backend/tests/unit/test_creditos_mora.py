from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, Mock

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
    ) == Decimal("80.00")
    assert capital_vencido_en_fecha(
        Decimal("100.00"), pagos, date(2026, 12, 4)
    ) == Decimal("70.00")
    assert capital_vencido_en_fecha(
        Decimal("100.00"), pagos, date(2026, 12, 6)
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
        IdTipoCredito=6,
        IdCuota=8,
        Vencimiento=date(2026, 12, 1),
        CapitalOriginal=Decimal("100.00"),
        TasaNominalAnual=Decimal("0.12"),
        IdCredito=9,
        Numero=1,
    )

    assert _procesar_cuota(conn, fila, date(2026, 12, 2), "trace-7", {}, {}) == (1, 0)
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
    monkeypatch.setattr(mora.configuracion, "vigente", vigente)
    cache = {}

    recargo = mora._recargo(Mock(), 6, date(2026, 12, 2), 2, cache)

    assert recargo is not None and recargo.recargo_sobre_tasa == Decimal("5.0000")
    assert mora._recargo(Mock(), 6, date(2026, 12, 2), 20, cache) == recargo
    vigente.assert_called_once_with(
        ANY, "recargos", 6, date(2026, 12, 2), solo_confirmadas=True
    )


def test_condiciones_y_recargo_faltantes_fallan_cerrado(monkeypatch):
    from app.modules.creditos import mora

    monkeypatch.setattr(mora.configuracion, "vigente", lambda *_a, **_k: [])
    conn = Mock()

    assert mora._condiciones(conn, 2, date(2026, 12, 7)) is None
    assert mora._recargo(conn, 2, date(2026, 12, 7), 2, {}) is None


def test_recupera_gracia_vigente_por_dia(monkeypatch):
    from app.modules.creditos import mora

    condiciones = mora.Condiciones.model_validate(
        {
            "plazoMinimoMeses": 1,
            "plazoMaximoMeses": 24,
            "sistemasAmortizacion": ["FRANCES"],
            "frecuencia": "Mensual",
            "diasGraciaMora": 3,
        }
    )
    dias = []

    def por_fecha(_conn, _subproducto, dia):
        dias.append(dia)
        return condiciones.model_copy(update={"dias_gracia_mora": dia.day - 1})

    monkeypatch.setattr(mora, "_condiciones", por_fecha)
    fila = SimpleNamespace(
        IdSubProducto=2,
        IdTipoCredito=6,
        Vencimiento=date(2026, 12, 1),
        IdCuota=8,
        CapitalOriginal=Decimal(100),
        TasaNominalAnual=Decimal("0.12"),
        IdCredito=9,
        Numero=1,
    )
    conn = MagicMock()

    assert mora._procesar_cuota(conn, fila, date(2026, 12, 4), "trace-12", {}, {}) == (
        0,
        0,
    )
    assert conn.execute.call_count == 2
    assert dias == [date(2026, 12, i) for i in (2, 3, 4)]


def test_cuota_con_capital_vencido_y_sin_recargo_se_reporta_como_error(monkeypatch):
    from app.modules.creditos import mora

    condiciones = mora.Condiciones.model_validate(
        {
            "plazoMinimoMeses": 1,
            "plazoMaximoMeses": 24,
            "sistemasAmortizacion": ["FRANCES"],
            "frecuencia": "Mensual",
            "diasGraciaMora": 0,
        }
    )
    monkeypatch.setattr(mora, "_condiciones", lambda *_a: condiciones)
    monkeypatch.setattr(mora, "_recargo", lambda *_a: None)

    class Resultado:
        def mappings(self):
            return self

        def __iter__(self):
            return iter(())

        def all(self):
            return []

    conn = Mock()
    conn.execute.side_effect = [Resultado(), Resultado()]
    fila = SimpleNamespace(
        IdSubProducto=2,
        IdTipoCredito=6,
        Vencimiento=date(2026, 12, 1),
        IdCuota=8,
        CapitalOriginal=Decimal(100),
        TasaNominalAnual=Decimal("0.12"),
        IdCredito=9,
        Numero=1,
    )

    assert mora._procesar_cuota(conn, fila, date(2026, 12, 2), "trace-13", {}, {}) == (
        0,
        1,
    )
    assert conn.execute.call_count == 2


def test_tarea_mora_finaliza_sin_cuotas_candidatas(monkeypatch):
    from app.modules.creditos import mora

    motor = Mock()
    lectura = Mock()
    lectura.__enter__ = Mock(return_value=Mock())
    lectura.__exit__ = Mock(return_value=False)
    motor.connect.return_value = lectura
    escritura = Mock()
    escritura.__enter__ = Mock(return_value=Mock())
    escritura.__exit__ = Mock(return_value=False)
    motor.begin.return_value = escritura
    consulta = Mock()
    consulta.return_value.all.return_value = []
    escritura.__enter__.return_value.execute = consulta
    monkeypatch.setattr(mora, "get_engine", lambda *_: motor)
    monkeypatch.setattr(
        mora,
        "obtener_fecha_contable_actual",
        lambda *_: {"fecha": date(2026, 12, 7)},
    )
    monkeypatch.setattr(mora, "trace_id", lambda: "trace-14")

    conteo = mora.ejecutar()

    assert (conteo.procesados, conteo.modificados, conteo.errores) == (0, 0, 0)
    consulta.assert_called_once()
