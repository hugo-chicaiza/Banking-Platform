from datetime import date
from decimal import Decimal

from app.modules.creditos.schemas import SimulacionRequest
from app.modules.creditos.service import _condiciones_seguro


def test_consentimiento_cambia_si_cambia_la_version_o_el_monto():
    datos = SimulacionRequest.model_validate(
        {
            "idTipoCredito": 1,
            "idSubProducto": 2,
            "monto": "1000.00",
            "plazoMeses": 12,
            "sistemaAmortizacion": "FRANCES",
        }
    )
    rubro = {
        "id": 701,
        "codigo": "QA",
        "nombre": "Seguro sintético",
        "tipo_calculo": "Fijo",
        "valor": Decimal("2.50"),
        "obligatorio": True,
    }
    fecha = date(2026, 12, 3)
    aceptado = _condiciones_seguro(datos, [rubro], fecha)
    otra_version = _condiciones_seguro(datos, [{**rubro, "id": 801}], fecha)
    otro_monto = _condiciones_seguro(
        datos.model_copy(update={"monto": Decimal("1000.01")}), [rubro], fecha
    )
    assert aceptado and otra_version and otro_monto
    assert len({aceptado.huella, otra_version.huella, otro_monto.huella}) == 3
    assert _condiciones_seguro(datos, [], fecha) is None
