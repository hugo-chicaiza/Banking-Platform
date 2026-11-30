"""E9-02 sobre CooperativaDB de laboratorio, con rollback de datos y outbox."""

import os
import re
from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config.settings import get_settings
from app.core.database.db import cooperativa, get_engine
from app.modules.creditos.situacion import router
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("E902_SQL_LOCAL") != "1",
    reason="Requiere laboratorio SQL local con migraciones E9-02 y datos QA.",
)


def test_declaracion_vigente_enmascarado_y_outbox(monkeypatch):
    settings = get_settings()
    server = settings.cooperativa_db_server.strip().lower()
    if re.fullmatch(
        r"(?:tcp:)?(?:localhost|127\.0\.0\.1)(?:,\d+)?", server
    ) is None or not settings.cooperativa_db_name.lower().endswith("_local"):
        pytest.fail("El destino E902 debe ser SQL Server loopback y base *_Local.")
    cliente = int(os.environ["E902_SQL_CLIENTE"])
    actor = int(os.environ["E902_SQL_ACTOR"])
    agencia = os.environ["E902_SQL_AGENCIA"]
    assert cliente > 0 and actor > 0
    assert re.fullmatch(r"\d{3}", agencia)

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    ruta = f"/api/v1/creditos/clientes/{cliente}/situacion-financiera"
    asesor = replace(
        usuario_con_roles("ASESOR"),
        id_interno=actor,
        id_agencia=agencia,
        permisos=("cre-evaluacion", "cre-ver-financiero"),
    )
    with get_engine("cooperativa").connect() as conn, conn.begin() as transaccion:
        assert conn.execute(text("SELECT DB_NAME()")).scalar_one() == (
            settings.cooperativa_db_name
        )
        app.dependency_overrides[cooperativa] = lambda: conn
        # Los commits de las rutas liberan un savepoint dentro del rollback exterior.
        monkeypatch.setattr(conn, "begin", conn.begin_nested)
        simular_sesion(app, asesor)
        with TestClient(app) as http:
            datos = {
                "relacionLaboral": "DEPENDIENTE",
                "antiguedadLaboralMeses": 10,
                "ingresoMensual": "1000.00",
                "gastoMensual": "400.00",
                "cuotaDeudaExterna": "100.00",
            }
            clave = {"Idempotency-Key": str(uuid4())}
            primera = http.post(ruta, json=datos, headers=clave)
            assert primera.status_code == 201, primera.json()
            assert primera.headers["cache-control"] == "no-store"
            id_anterior = primera.json()["idSituacion"]
            assert Decimal(primera.json()["capacidadPago"]) == Decimal("500.00")
            assert (
                http.post(ruta, json=datos, headers=clave).json()["idSituacion"]
                == id_anterior
            )

            segunda = http.post(
                ruta,
                json={**datos, "gastoMensual": "425.00"},
                headers={"Idempotency-Key": str(uuid4())},
            )
            assert segunda.status_code == 201, segunda.json()
            id_actual = segunda.json()["idSituacion"]
            assert id_actual != id_anterior
            assert Decimal(segunda.json()["capacidadPago"]) == Decimal("475.00")
            anterior = conn.execute(
                text(
                    "SELECT EsVigente FROM Credito.SituacionFinanciera WHERE IdSituacion=:id"
                ),
                {"id": id_anterior},
            ).scalar_one()
            assert not anterior

            simular_sesion(app, replace(asesor, permisos=("cre-evaluacion",)))
            lectura = http.get(f"{ruta}/vigente")
            assert lectura.status_code == 200, lectura.json()
            assert lectura.headers["cache-control"] == "no-store"
            assert lectura.json()["idSituacion"] == id_actual
            assert lectura.json()["enmascarada"] is True
            assert lectura.json()["ingresoMensual"] is None
            assert lectura.json()["gastoMensual"] is None
            assert lectura.json()["capacidadPago"] is None

        eventos = conn.execute(
            text("""
            SELECT CodigoEvento, JSON_VALUE(Contenido,'$.idObjetivo') AS objetivo
            FROM Auditoria.EventoPendiente
            WHERE JSON_VALUE(Contenido,'$.tipoObjetivo')='Credito.SituacionFinanciera'
              AND JSON_VALUE(Contenido,'$.idObjetivo') IN (:a,:b)
            """),
            {"a": str(id_anterior), "b": str(id_actual)},
        ).all()
        assert {
            ("CRE_SITUACION", str(id_anterior)),
            ("CRE_SITUACION", str(id_actual)),
            ("CRE_DATO_FINANCIERO_LEIDO", str(id_actual)),
        }.issubset(eventos)
        transaccion.rollback()

    with get_engine("cooperativa").connect() as verificacion:
        assert (
            verificacion.execute(
                text(
                    "SELECT COUNT(*) FROM Credito.SituacionFinanciera WHERE IdSituacion IN (:a,:b)"
                ),
                {"a": id_anterior, "b": id_actual},
            ).scalar_one()
            == 0
        )
