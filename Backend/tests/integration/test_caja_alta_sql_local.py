"""Alta y estado de cajas físicas por HTTP sobre una copia desechable de SQL Server."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, text

from app.core.api.middleware import TraceIdMiddleware
from app.core.database.db import cooperativa
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.identidad import Actor
from app.modules.caja.router import router
from tests.copias_sql import copia_desechable, motor
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("CAJ_LIMITES_SQL_LOCAL") != "1",
    reason="Requiere la exportación institucional restaurada (CooperativaDB_E7_Actual_Lab).",
)

RUTA = "/api/v1/caja/cajas-fisicas"


@pytest.fixture
def engine() -> Iterator[Engine]:
    copia = contextmanager(copia_desechable)
    with copia("CooperativaDB_E7_Actual_Lab", "CooperativaDB_CajaAlta_Lab") as base:
        motor_test = motor(base)
        try:
            yield motor_test
        finally:
            motor_test.dispose()


def test_alta_caja_guarda_agencia_duplicados_estado_y_auditoria(engine: Engine) -> None:
    with engine.begin() as conn:
        agencia = conn.execute(
            text("""
            SELECT TOP (1) IdAgencia FROM Organizacion.Agencia WHERE Estado='A' ORDER BY IdAgencia
        """)
        ).scalar_one()
        segunda = "998"
        conn.execute(
            text("""
            INSERT Organizacion.Agencia (IdAgencia,Codigo,TipoAgencia,IdCiudad,Estado)
            SELECT :segunda,'QA-CAJ-ALTA','Sucursal',IdCiudad,'A'
            FROM Organizacion.Agencia WHERE IdAgencia=:agencia
        """),
            {"segunda": segunda, "agencia": agencia},
        )
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.add_middleware(TraceIdMiddleware)
    simular_sesion(app, usuario_con_roles("ADMIN"))
    actor = Actor(
        "user_caja_lab", "org_caja_lab", "Admin", 7, ("ADMIN",), frozenset(), ()
    )
    app.dependency_overrides[aprobaciones.actual] = lambda: actor

    def conexion() -> Iterator[Connection]:
        with engine.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    cliente = TestClient(app)
    codigo = f"QA-{uuid4().hex[:8].upper()}"
    traza = "alta-caja-fisica-local"
    datos = {"idAgencia": agencia, "codigoCaja": codigo}
    alta = cliente.post(RUTA, json=datos, headers={"X-Request-Id": traza})
    assert alta.status_code == 201, alta.text
    assert alta.headers["X-Request-Id"] == traza
    id_caja = alta.json()["idCajaFisica"]

    duplicada = cliente.post(RUTA, json={**datos, "codigoCaja": codigo.lower()})
    assert duplicada.status_code == 409, duplicada.text
    assert duplicada.json()["code"] == "CODIGO_CAJA_DUPLICADO"
    otra_agencia = cliente.post(
        RUTA,
        json={
            **datos,
            "idAgencia": segunda,
            "estado": False,
            "descripcionEstado": "En reserva",
        },
    )
    assert otra_agencia.status_code == 201, otra_agencia.text
    assert otra_agencia.json()["idAgencia"] == segunda
    assert otra_agencia.json()["estado"] is False

    baja = cliente.patch(
        f"{RUTA}/{id_caja}/estado", json={"activa": False, "motivo": "En mantenimiento"}
    )
    assert baja.status_code == 200, baja.text
    with engine.connect() as conn:
        caja = conn.execute(
            text("""
            SELECT IdAgencia, Estado, DescripcionEstado, LimiteEfectivoCaja
            FROM Caja.CajaFisica WHERE IdCajaFisica=:id
        """),
            {"id": id_caja},
        ).one()
        assert caja == (agencia, False, "En mantenimiento", None)
        eventos = conn.execute(
            text("""
            SELECT CodigoEvento, JSON_VALUE(Contenido,'$.agencia'), JSON_VALUE(Contenido,'$.correlacion')
            FROM Auditoria.EventoPendiente
            WHERE JSON_VALUE(Contenido,'$.idObjetivo')=:id
              AND CodigoEvento='CAJ_CAJA_CREADA'
        """),
            {"id": str(id_caja)},
        ).all()
        assert eventos == [("CAJ_CAJA_CREADA", agencia, traza)]
