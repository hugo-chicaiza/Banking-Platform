from datetime import date
from decimal import Decimal
from typing import cast

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.modules.aprobaciones import router as aprobaciones
from app.modules.creditos import configuracion as c
from app.modules.creditos.configuracion_api import router
from app.modules.creditos.configuracion_schemas import Tasa
from tests.sesion import simular_sesion

HOY = date(2026, 11, 30)
TASA = {
    "montoMinimo": "0",
    "montoMaximo": "1000",
    "plazoMinimoMeses": 1,
    "plazoMaximoMeses": 24,
    "tasaNominalAnual": "0.1600",
}


def test_tasas_solapadas_incluyen_los_extremos():
    with pytest.raises(HTTPException) as error:
        c.validar_filas(
            "tasas", [TASA, {**TASA, "plazoMinimoMeses": 24, "plazoMaximoMeses": 36}]
        )
    assert cast(dict[str, object], error.value.detail)["code"] == "TASAS_SOLAPADAS"
    assert (
        len(
            c.validar_filas(
                "tasas",
                [TASA, {**TASA, "plazoMinimoMeses": 25, "plazoMaximoMeses": 36}],
            )
        )
        == 2
    )


def test_tope_por_segmento_consultado_en_vigencia(monkeypatch):
    consultas = []

    def valor(conn, clave, fecha):
        consultas.append((clave, fecha))
        return Decimal("15.99")

    monkeypatch.setattr(c.general, "valor", valor)
    with pytest.raises(HTTPException) as error:
        c.validar_tasas(
            cast(Connection, None),
            {"Subsegmento": "CO", "CodigoTipoCredito": "CRE-CO"},
            [Tasa.model_validate(TASA)],
            HOY,
        )
    assert cast(dict[str, object], error.value.detail)["code"] == "TASA_SUPERA_TOPE"
    assert consultas == [("CRE_TASA_MAXIMA_CO", HOY)]


def test_politica_responde_202_y_usa_la_cola(monkeypatch):
    class Conexion:
        def rollback(self):
            pass

    class Cola:
        def solicitar(self, _actor, codigo, objetivo, contenido, fecha, _contexto):
            assert codigo == "PAR-EDITAR"
            assert objetivo.id == "CRE_EDAD_MINIMA"
            assert contenido == {"valor": "21", "vigenciaDesde": "2026-12-01"}
            assert fecha == HOY
            return 15

    monkeypatch.setattr(c, "fecha_contable", lambda _: HOY)
    monkeypatch.setattr(
        c.general, "definicion", lambda _, clave: {"Clave": clave, "Modulo": "Creditos"}
    )
    monkeypatch.setattr(aprobaciones, "contexto", lambda *_: None)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[cooperativa] = Conexion
    app.dependency_overrides[aprobaciones.actual] = lambda: None
    app.dependency_overrides[aprobaciones.servicio] = Cola
    simular_sesion(app)
    respuesta = TestClient(app).put(
        "/creditos/parametros-politica/EDAD_MINIMA",
        json={"valor": "21", "vigenciaDesde": "2026-12-01"},
    )
    assert respuesta.status_code == 202, respuesta.text
    assert respuesta.json() == {
        "idSolicitud": 15,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }
