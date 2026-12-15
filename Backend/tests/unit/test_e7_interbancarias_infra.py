"""Huella estable y barrera de nuevas exposiciones para E7 interbancarias."""

from dataclasses import replace
from datetime import date
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.servicio import causa
from app.modules.interbancarias import configuracion
from app.modules.interbancarias.modelos import Intencion


def test_huella_estable_pero_sensible_al_alcance_y_la_obligacion():
    intencion = Intencion(
        "org_qa",
        "001",
        uuid4(),
        "QA",
        "Orden",
        "7",
        "user_qa",
        date(2026, 12, 12),
        {"uno": 1, "dos": 2},
        True,
    )
    huella = intencion.parametros()["huella"]
    assert (
        replace(intencion, contenido={"dos": 2, "uno": 1}).parametros()["huella"]
        == huella
    )
    for cambios in ({"agencia": "002"}, {"obligacion": False}, {"actor": "user_otro"}):
        assert replace(intencion, **cambios).parametros()["huella"] != huella


def test_bandera_apagada_no_consulta_configuracion(monkeypatch):
    conn = Mock()
    apagada = HTTPException(404, detail={"code": "FUNCION_NO_DISPONIBLE"})
    verificar = Mock(side_effect=apagada)
    leer_definicion = Mock()
    monkeypatch.setattr(configuracion, "definicion", leer_definicion)
    monkeypatch.setattr(configuracion, "verificar_funcion", verificar)
    fecha = date(2026, 12, 12)
    with pytest.raises(HTTPException) as error:
        configuracion.verificar_alta(conn, "org_qa", "001", fecha, configuracion.SALIDA)
    assert causa(error.value)[0] == "FUNCION_NO_DISPONIBLE"
    leer_definicion.assert_called_once_with(conn, configuracion.SALIDA, bloquear=True)
    verificar.assert_called_once_with(conn, configuracion.SALIDA, fecha, "001")
    conn.execute.assert_not_called()


@pytest.mark.parametrize("defecto", ["hito_ausente", "plantilla_ajena", "cuenta_padre"])
def test_admision_encendida_rechaza_configuracion_contable_incompleta(
    defecto, monkeypatch
):
    conn = Mock()
    fecha = date(2026, 12, 12)
    hitos = ("I01", "I02", "I03")
    verificar = Mock()
    leer_plantilla = Mock(
        return_value={
            "IdTipoAsiento": 2 if defecto == "plantilla_ajena" else 1,
            "IdPlantillaAsiento": 9,
        }
    )
    lineas = [
        {
            "OrigenCuenta": "FIJA",
            "TipoMovimiento": "DEBITO",
            "Estado": 1,
            "EsImputable": 1,
            "TieneHijas": defecto == "cuenta_padre",
            "CodigoCuenta": "99999999",
        },
        {"OrigenCuenta": "CAPITAL", "TipoMovimiento": "CREDITO"},
    ]
    conn.execute.return_value.mappings.return_value.all.return_value = [
        {
            "Hito": hito,
            "IdTipoAsiento": 1,
            "CodigoTipo": "QA",
            "CodigoCanal": "QA",
            "IdCanal": 1,
            "CodigoPlantilla": "QA",
        }
        for hito in (hitos[:-1] if defecto == "hito_ausente" else hitos)
    ]
    monkeypatch.setattr(
        configuracion,
        "definicion",
        Mock(return_value={"EsSensible": 1, "AdmiteAgencia": 1}),
    )
    monkeypatch.setattr(configuracion, "verificar_funcion", verificar)
    monkeypatch.setattr(configuracion.contabilidad, "obtener_plantilla", leer_plantilla)
    monkeypatch.setattr(
        configuracion.contabilidad,
        "obtener_lineas_plantilla",
        Mock(return_value=lineas),
    )

    with pytest.raises(HTTPException) as error:
        configuracion.verificar_alta(conn, "org_qa", "001", fecha, configuracion.SALIDA)

    assert error.value.status_code == 503
    assert causa(error.value)[0] == "CONFIGURACION_INTERBANCARIA_INCOMPLETA"
    verificar.assert_called_once_with(conn, configuracion.SALIDA, fecha, "001")
    assert conn.execute.call_count == 1
