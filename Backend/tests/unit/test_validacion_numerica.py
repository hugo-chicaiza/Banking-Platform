from decimal import Decimal

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError

from app.core.api.errors import ProblemDetailsRoute
from app.core.api.schemas import CamelModel
from app.modules.caja.schemas import Desglose, MontoPositivo


@pytest.mark.parametrize(
    "valor",
    [
        "abc",
        "01.20",
        " 1.20",
        "1,20",
        "1_200",
        "1e2",
        "+1",
        "１.２",
        True,
        "NaN",
        float("nan"),
        "Infinity",
        float("inf"),
        "1.001",
        "0",
        "-1",
        "10000000000000000.00",
    ],
)
def test_monto_rechaza_formatos_ambiguos_o_fuera_de_rango(valor):
    with pytest.raises(ValidationError):
        TypeAdapter(MontoPositivo).validate_python(valor)


def test_monto_conserva_los_centavos_en_el_limite():
    monto = "9999999999999999.99"
    assert TypeAdapter(MontoPositivo).validate_python(monto) == Decimal(monto)


@pytest.mark.parametrize("cantidad", ["1", "1.0", 1.0, True, 0, 100001])
def test_cantidad_exige_un_entero_en_rango(cantidad):
    with pytest.raises(ValidationError):
        Desglose.model_validate({"idDenominacion": 1, "cantidad": cantidad})


def test_api_conserva_lexema_decimal_y_rechaza_constantes_json():
    class Entrada(CamelModel):
        monto: MontoPositivo

    api = FastAPI()
    router = APIRouter(route_class=ProblemDetailsRoute)

    @router.post("/")
    def importe(datos: Entrada) -> str:
        return str(datos.monto)

    api.include_router(router)
    cliente = TestClient(api)
    encabezados = {"Content-Type": "application/json"}
    monto = "9007199254740991.01"
    respuesta = cliente.post("/", content=f'{{"monto":{monto}}}', headers=encabezados)
    assert respuesta.json() == monto
    for invalido in ("NaN", "Infinity", "1e2", "0.001"):
        assert (
            cliente.post(
                "/", content=f'{{"monto":{invalido}}}', headers=encabezados
            ).status_code
            == 400
        )
