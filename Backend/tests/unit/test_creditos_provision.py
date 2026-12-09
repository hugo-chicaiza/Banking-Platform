from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.modules.creditos.configuracion_schemas import Categoria
from app.modules.creditos.provision import ProvisionMes, calcular

CATEGORIAS = [
    Categoria(
        dias_desde=0, dias_hasta=30, categoria="A1", porcentaje_provision=Decimal(1)
    ),
    Categoria(
        dias_desde=31, dias_hasta=60, categoria="B1", porcentaje_provision=Decimal(10)
    ),
    Categoria(dias_desde=61, categoria="C1", porcentaje_provision=Decimal(30)),
]


@pytest.mark.parametrize(
    ("actual", "anterior", "aumento", "liberacion", "recuperacion"),
    [(20, 50, 30, 0, 0), (50, 50, 0, 0, 0), (10, 120, 0, 10, 20)],
)
def test_cuarenta_dias_califica_y_calcula_solo_la_diferencia(
    actual: int, anterior: int, aumento: int, liberacion: int, recuperacion: int
) -> None:
    assert calcular(
        capital=Decimal(1000),
        dias_mora=40,
        categorias=CATEGORIAS,
        provision_ejercicio=Decimal(actual),
        provision_anteriores=Decimal(anterior),
    ) == ProvisionMes(
        "B1",
        Decimal(10),
        Decimal(100),
        Decimal(aumento),
        Decimal(liberacion),
        Decimal(recuperacion),
    )


@pytest.mark.parametrize("categorias", [[], [CATEGORIAS[1], CATEGORIAS[1]]])
def test_detiene_calificacion_si_falta_una_categoria_inequivoca(
    categorias: list[Categoria],
) -> None:
    with pytest.raises(HTTPException, match="CATEGORIA_RIESGO_NO_DETERMINADA"):
        calcular(
            capital=Decimal(1000),
            dias_mora=40,
            categorias=categorias,
            provision_ejercicio=Decimal(0),
            provision_anteriores=Decimal(0),
        )
