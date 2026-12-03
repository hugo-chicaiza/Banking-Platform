from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.modules.creditos.amortizacion import calcular_plan
from app.modules.creditos.desembolso import plan_final
from app.modules.creditos.schemas import Simulacion, SistemaAmortizacion


def test_solca_retenido_se_excluye_de_las_cuotas_del_plan_final():
    principal = Decimal("2500.00")
    impuesto = Decimal("12.50")
    primer_pago = date(2027, 1, 31)
    cuotas = calcular_plan(
        monto=principal,
        plazo_meses=3,
        tasa_nominal_anual=Decimal("0.1"),
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=date(2027, 1, 1),
        seguros=[],
        impuestos=[{"tipo_calculo": "Porcentaje", "valor": Decimal("0.50")}],
    )
    aprobado = Simulacion(
        tasa_nominal_anual=Decimal("0.1"),
        cuota_referencial=cuotas[0].valor,
        total_intereses=sum((c.interes for c in cuotas), Decimal(0)),
        total_seguros=Decimal(0),
        total_impuestos=impuesto,
        costo_total=sum((c.valor for c in cuotas), Decimal(0)),
        plan=cuotas,
    )

    resultado = plan_final(aprobado, principal, impuesto, primer_pago)
    assert principal - impuesto == Decimal("2487.50")
    assert resultado.plan[0].vencimiento == primer_pago
    assert resultado.plan[1].vencimiento == date(2027, 2, 28)
    assert sum(c.capital for c in resultado.plan) == principal
    assert all(c.total_impuestos == 0 for c in resultado.plan)
    assert resultado.costo_total == aprobado.costo_total - impuesto
    assert aprobado.total_impuestos == impuesto

    with pytest.raises(HTTPException) as error:
        plan_final(aprobado, principal, Decimal("13.00"), primer_pago)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["code"] == "PLAN_DESACTUALIZADO"
