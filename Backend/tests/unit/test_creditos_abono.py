from datetime import date
from decimal import Decimal

import pytest

from app.modules.creditos.amortizacion import (
    calcular_plan,
    recalcular_capital_interes_abono,
)
from app.modules.creditos.schemas import SistemaAmortizacion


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
