from datetime import date
from unittest.mock import Mock

import pytest
from sqlalchemy import Connection

from app.modules.contabilidad import repository
from app.modules.productos.activacion import PLANTILLAS_POR_TIPO, _plantillas

FECHA = date(2026, 11, 30)


def _vigentes(*faltan: str) -> Mock:
    """obtener_plantilla: vigente salvo las que faltan."""
    return Mock(
        side_effect=lambda _c, codigo, _f: (
            None if codigo in faltan else {"IdPlantillaAsiento": 1}
        )
    )


@pytest.mark.parametrize(
    "tipo", ["CUENTA_AHORRO", "CUENTA_CORRIENTE", "CREDITO", "TARJETA"]
)
def test_con_todas_las_plantillas_vigentes_el_punto_se_cumple(monkeypatch, tipo):
    buscar = _vigentes()
    monkeypatch.setattr(repository, "obtener_plantilla", buscar)

    assert _plantillas(Mock(spec=Connection), tipo, FECHA) == ("PLANTILLAS", True, None)
    assert [c.args[1] for c in buscar.call_args_list] == list(PLANTILLAS_POR_TIPO[tipo])


def test_ahorro_informa_cada_plantilla_faltante(monkeypatch):
    monkeypatch.setattr(
        repository,
        "obtener_plantilla",
        _vigentes("CAJA_DEPOSITO", "CUENTAS_INTERES_DEVENGO"),
    )

    assert _plantillas(Mock(spec=Connection), "CUENTA_AHORRO", FECHA) == (
        "PLANTILLAS",
        False,
        "Sin vigencia: CAJA_DEPOSITO, CUENTAS_INTERES_DEVENGO.",
    )


def test_credito_exige_desembolso_pago_interes_y_seguro(monkeypatch):
    monkeypatch.setattr(
        repository, "obtener_plantilla", _vigentes("CREDITO_PAGO_CUENTA")
    )

    assert _plantillas(Mock(spec=Connection), "CREDITO", FECHA) == (
        "PLANTILLAS",
        False,
        "Sin vigencia: CREDITO_PAGO_CUENTA.",
    )
    assert set(PLANTILLAS_POR_TIPO["CREDITO"]) == {
        "CREDITO_DESEMBOLSO_CUENTA",
        "CREDITO_PAGO_CUENTA",
        "CREDITO_INTERES_DEVENGO",
        "CREDITO_SEGURO_COBRO_CUENTA",
    }


def test_deposito_a_plazo_no_se_activa_sin_sus_operaciones(monkeypatch):
    buscar = _vigentes()
    monkeypatch.setattr(repository, "obtener_plantilla", buscar)

    nombre, cumple, detalle = _plantillas(
        Mock(spec=Connection), "DEPOSITO_PLAZO", FECHA
    )
    assert (nombre, cumple) == ("PLANTILLAS", False)
    assert "plazo fijo" in (detalle or "")
    buscar.assert_not_called()


def test_tipo_sin_contrato_no_se_da_por_cumplido(monkeypatch):
    monkeypatch.setattr(repository, "obtener_plantilla", _vigentes())

    assert _plantillas(Mock(spec=Connection), "OTRO", FECHA)[1] is False
