"""Cálculo único de días, vencimientos e intereses (PAR-I03, #867)."""

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import pytest

from app.modules.creditos import amortizacion, devengo, mora
from app.modules.creditos.schemas import SistemaAmortizacion
from app.modules.cuentas import intereses
from app.modules.parametros import calendario as c

D = Decimal
SIGUIENTE = c.Regla(desplazamiento=c.Desplazamiento.SIGUIENTE)
ANTERIOR = c.Regla(desplazamiento=c.Desplazamiento.ANTERIOR)
REALES = c.Regla(conteo_meses=c.ConteoMeses.REALES)


@pytest.mark.parametrize(("base", "esperado"), [(360, "8.33"), (365, "8.22")])
def test_mil_dolares_al_diez_por_ciento_treinta_dias(base, esperado):
    assert c.interes_simple(D(1000), D("0.10"), 30, base) == D(esperado)


@pytest.mark.parametrize("tasa", ["0.0001", "0.0999", "0.1133", "0.156", "0.2850"])
@pytest.mark.parametrize("capital", ["0.01", "1234.56", "9999999999999999.99"])
def test_el_mes_completo_es_la_doceava_parte_de_la_tasa(capital, tasa):
    capital, tasa = D(capital), D(tasa)
    assert c.tasa_periodo(tasa) == tasa / 12
    assert c.interes_simple(capital, tasa, 30) == (capital * tasa / 12).quantize(
        D("0.01"), ROUND_HALF_UP
    )


@pytest.mark.parametrize("tasa", ["0", "0.75", "1.5", "4.3333"])
@pytest.mark.parametrize("saldo", ["0.01", "1000", "7654321.99"])
def test_ahorros_y_creditos_dan_el_mismo_interes_diario(saldo, tasa):
    saldo, tasa = D(saldo), D(tasa)
    esperado = (saldo * tasa / 36000).quantize(D("0.000001"), ROUND_HALF_UP)
    assert intereses.interes_diario(saldo, tasa) == esperado
    assert devengo.interes_diario(saldo, tasa / 100) == esperado
    assert mora.recargo_diario(saldo, tasa / 100) == (saldo * tasa / 36000).quantize(
        D("0.01"), ROUND_HALF_UP
    )


def test_ahorros_con_base_365():
    assert intereses.interes_diario(D(36500), D(1), 365) == D("1.000000")


def test_base_dias_y_valores_invalidos():
    with pytest.raises(ValueError, match="360 o 365"):
        c.Regla(base_dias=364)
    for capital, tasa, dias, base in (
        (D("NaN"), D("0.1"), 30, 360),
        (D(1), D("Infinity"), 30, 360),
        (D(1), D("0.1"), -1, 360),
        (D(1), D("0.1"), 30, 364),
    ):
        with pytest.raises(ValueError):
            c.interes_simple(capital, tasa, dias, base)


def test_el_vencimiento_salta_feriados_y_fin_de_semana():
    viernes = date(2027, 3, 26)
    feriados = {viernes}
    assert c.mover(viernes, c.Desplazamiento.NINGUNO, feriados) == viernes
    assert c.mover(viernes, c.Desplazamiento.SIGUIENTE, feriados) == date(2027, 3, 29)
    assert c.mover(viernes, c.Desplazamiento.ANTERIOR, feriados) == date(2027, 3, 25)
    # Un día hábil no se mueve aunque el producto tenga la regla
    assert c.mover(date(2027, 3, 24), c.Desplazamiento.SIGUIENTE, feriados) == date(
        2027, 3, 24
    )
    # Sábado y domingo no son hábiles, aunque nadie los registre
    assert c.mover(date(2027, 3, 27), c.Desplazamiento.SIGUIENTE, ()) == date(
        2027, 3, 29
    )
    assert c.mover(date(2027, 3, 28), c.Desplazamiento.ANTERIOR, ()) == viernes


def test_cada_vencimiento_se_mueve_desde_su_fecha_contractual():
    # El 6 de diciembre de 2026 es domingo: esa cuota pasa al lunes 7 y la siguiente
    # vuelve al día 6
    fechas = c.periodos(date(2026, 11, 6), date(2026, 12, 6), 3, SIGUIENTE)
    assert [f.contractual for f in fechas] == [
        date(2026, 12, 6),
        date(2027, 1, 6),
        date(2027, 2, 6),
    ]
    assert [f.vencimiento for f in fechas] == [
        date(2026, 12, 7),
        date(2027, 1, 6),
        date(2027, 2, 8),
    ]
    assert {f.dias for f in fechas} == {30}
    assert c.periodos(date(2026, 11, 6), date(2026, 12, 6), 1, ANTERIOR)[
        0
    ].vencimiento == date(2026, 12, 4)


def test_dias_reales_entre_fechas_contractuales():
    regla = c.Regla(c.Desplazamiento.SIGUIENTE, 360, c.ConteoMeses.REALES)
    fechas = c.periodos(date(2027, 1, 31), date(2027, 2, 28), 3, regla)
    assert [f.dias for f in fechas] == [28, 28, 31]
    # Mover el 28 de febrero (domingo) no cambia los días de ningún período
    assert fechas[0].vencimiento == date(2027, 3, 1)
    with pytest.raises(ValueError, match="posterior al inicio"):
        c.periodos(date(2027, 1, 31), date(2027, 1, 31), 1, REALES)


def test_el_rango_de_feriados_cubre_todo_el_plan():
    desde, hasta = c.rango_feriados(date(2027, 1, 31), 12)
    assert desde == date(2027, 1, 31) - timedelta(days=60)
    assert hasta == date(2027, 12, 31) + timedelta(days=60)


def _plan(sistema=SistemaAmortizacion.FRANCES, **extra):
    return amortizacion.calcular_plan(
        monto=D(1000),
        plazo_meses=12,
        tasa_nominal_anual=D("0.12"),
        sistema=sistema,
        primer_vencimiento=date(2027, 1, 31),
        seguros=[],
        impuestos=[],
        **extra,
    )


@pytest.mark.parametrize("sistema", list(SistemaAmortizacion))
def test_mover_fechas_no_cambia_importes(sistema):
    normal = _plan(sistema)
    movido = _plan(
        sistema,
        fechas=c.periodos(date(2026, 12, 31), date(2027, 1, 31), 12, SIGUIENTE),
    )
    importes = {"saldo_inicial", "capital", "interes", "valor", "saldo_final"}
    assert [q.model_dump(include=importes) for q in movido] == [
        q.model_dump(include=importes) for q in normal
    ]
    assert movido[0].vencimiento == date(2027, 2, 1)  # el 31 de enero es domingo
    assert movido[0].vencimiento_original == date(2027, 1, 31)
    assert movido[2].vencimiento_original is None  # miércoles
    # La respuesta de hoy no cambia mientras no se mueva ninguna fecha
    assert "vencimientoOriginal" not in normal[0].model_dump(by_alias=True)


@pytest.mark.parametrize("sistema", list(SistemaAmortizacion))
def test_plan_con_dias_reales(sistema):
    plan = _plan(
        sistema,
        fechas=c.periodos(date(2026, 12, 31), date(2027, 1, 31), 12, REALES),
    )
    assert [q.interes for q in plan[:2]] == [
        c.interes_simple(D(1000), D("0.12"), 31),
        c.interes_simple(plan[1].saldo_inicial, D("0.12"), 28),
    ]
    assert plan[-1].saldo_final == 0
    assert sum(q.capital for q in plan) == 1000
    if sistema is SistemaAmortizacion.FRANCES:
        # Una sola cuota para todo el plazo; la última absorbe el redondeo
        assert len({q.valor for q in plan[:-1]}) == 1
        assert abs(plan[-1].valor - plan[0].valor) <= D("0.12")


def test_abono_con_dias_reales_usa_los_dias_de_cada_periodo():
    fechas = c.periodos(date(2027, 1, 31), date(2027, 2, 28), 6, REALES)
    plan = amortizacion.recalcular_capital_interes_abono(
        capital_pendiente=D(1000),
        abono_capital=D(100),
        plazo_restante=6,
        tasa_nominal_anual=D("0.12"),
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=date(2027, 2, 28),
        fechas=fechas,
    )
    assert plan[0].interes == c.interes_simple(D(900), D("0.12"), 28)
    assert [f.dias for f in fechas[:4]] == [28, 28, 31, 30]
    assert plan[2].interes == c.interes_simple(plan[2].saldo_inicial, D("0.12"), 31)
    assert plan[-1].saldo_final == 0
