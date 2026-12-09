from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.modules.creditos import abono
from app.modules.creditos.amortizacion import (
    calcular_plan,
    recalcular_capital_interes_abono,
)
from app.modules.creditos.schemas import Simulacion, SistemaAmortizacion


def test_abono_reutiliza_amortizacion_sin_alterar_plan_original():
    condiciones = {
        "tasa_nominal_anual": Decimal("0.12"),
        "sistema": SistemaAmortizacion.FRANCES,
        "primer_vencimiento": date(2027, 1, 31),
    }
    original = calcular_plan(
        monto=Decimal(1000), plazo_meses=10, seguros=(), impuestos=(), **condiciones
    )
    anterior = [cuota.model_dump() for cuota in original]
    argumentos = {
        "capital_pendiente": Decimal(1000),
        "abono_capital": Decimal(250),
        "plazo_restante": 10,
        **condiciones,
    }
    menor_cuota = recalcular_capital_interes_abono(**argumentos)
    menor_plazo = recalcular_capital_interes_abono(
        **argumentos, cuota_francesa_fija=original[0].valor
    )

    assert len(menor_cuota) == 10
    assert len(menor_plazo) < 10
    assert menor_cuota[0].valor < original[0].valor
    assert all(cuota.valor == original[0].valor for cuota in menor_plazo[:-1])
    assert 0 < menor_plazo[-1].valor <= original[0].valor
    for plan in (menor_cuota, menor_plazo):
        assert sum(cuota.capital for cuota in plan) == Decimal(750)
        assert plan[-1].saldo_final == 0
        assert all(cuota.total_impuestos == 0 for cuota in plan)
    assert [cuota.model_dump() for cuota in original] == anterior


def test_abono_rechaza_cuota_que_no_cubre_interes():
    with pytest.raises(ValueError, match="no amortiza"):
        recalcular_capital_interes_abono(
            capital_pendiente=Decimal(1000),
            abono_capital=Decimal(50),
            plazo_restante=10,
            tasa_nominal_anual=Decimal("0.12"),
            sistema=SistemaAmortizacion.FRANCES,
            primer_vencimiento=date(2027, 1, 31),
            cuota_francesa_fija=Decimal(5),
        )


@pytest.mark.parametrize("modalidad", list(abono.ModalidadAbono))
def test_revision_preserva_documento_previo_y_recalcula_desde_corte(modalidad):
    inicio = date(2026, 12, 1)
    corte = date(2026, 12, 17)
    original = calcular_plan(
        monto=Decimal(1200),
        plazo_meses=12,
        tasa_nominal_anual=Decimal("0.12"),
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=date(2027, 1, 1),
        seguros=(),
        impuestos=(),
    )
    previo = Simulacion(
        tasa_nominal_anual=Decimal("0.12"),
        cuota_referencial=original[0].valor,
        total_intereses=sum((q.interes for q in original), Decimal(0)),
        total_seguros=Decimal(0),
        total_impuestos=Decimal(0),
        costo_total=sum((q.valor for q in original), Decimal(0)),
        plan=original,
    ).model_dump_json()
    conn = Mock()
    conn.execute.side_effect = [
        Mock(
            one=lambda: SimpleNamespace(
                CapitalPendiente=Decimal(1200),
                TasaNominalAnual=Decimal("0.12"),
                PlanEstructurado=previo,
                IdSolicitud=10,
                VersionPlan=2,
                FechaDesembolso=inicio,
                SistemaAmortizacion="FRANCES",
            )
        ),
        Mock(
            all=lambda: [
                SimpleNamespace(
                    IdCuota=q.numero,
                    Numero=q.numero,
                    Vencimiento=q.vencimiento,
                    Capital=q.capital,
                    Interes=q.interes,
                    Seguros=Decimal(0),
                    Impuestos=Decimal(0),
                    InteresDevengadoAlInicio=None,
                )
                for q in original
            ]
        ),
        Mock(scalar_one=lambda: None),
    ]
    resultado = abono.calcular(conn, 11, corte, Decimal(300), modalidad)

    assert resultado.interes_previo == Decimal("6.19")
    assert resultado.nuevo.plan[0].interes == Decimal("10.54")
    assert resultado.nuevo.plan[0].saldo_inicial == Decimal(900)
    assert resultado.anterior == original
    assert resultado.version_anterior == 2
    assert len(resultado.huella) == 64
    if modalidad is abono.ModalidadAbono.CUOTA:
        assert len(resultado.nuevo.plan) == len(original)
        assert resultado.nuevo.plan[0].valor < original[0].valor
    else:
        assert len(resultado.nuevo.plan) < len(original)
        assert resultado.nuevo.plan[0].valor == original[0].valor
