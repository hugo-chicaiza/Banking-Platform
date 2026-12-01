from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.creditos.configuracion_schemas import Condiciones

BASE = {
    "plazoMinimoMeses": 1,
    "plazoMaximoMeses": 60,
    "sistemasAmortizacion": ["FRANCES"],
    "diasGraciaMora": 0,
}


@pytest.mark.parametrize(
    ("monto", "cuota", "exige"),
    [("17000", "200", False), ("10000", "350", True), ("20000", "100", True)],
)
def test_condicional_exige_al_alcanzar_cualquiera_de_los_umbrales(monto, cuota, exige):
    condiciones = Condiciones.model_validate(
        BASE
        | {
            "garantePersonal": "CONDICIONAL",
            "garanteMontoDesde": "20000",
            "garanteCuotaCapacidadDesde": "35",
        }
    )
    assert (
        condiciones.exige_garante(Decimal(monto), Decimal(cuota), Decimal(1000))
        is exige
    )


@pytest.mark.parametrize(
    "regla",
    [
        {"garantePersonal": "CONDICIONAL"},
        {"garantePersonal": "NO_EXIGIDO", "garanteMontoDesde": "20000"},
        {"garantePersonal": "CONDICIONAL", "garanteCuotaCapacidadDesde": "101"},
    ],
)
def test_rechaza_umbrales_incoherentes(regla):
    with pytest.raises(ValidationError):
        Condiciones.model_validate(BASE | regla)


def test_condiciones_historicas_conservan_regla_sin_definir():
    assert Condiciones.model_validate(BASE).garante_personal is None
