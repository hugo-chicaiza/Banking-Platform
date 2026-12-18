"""Alta y estado de cajas físicas por HTTP sobre una copia desechable de SQL Server."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, text

from app.core.api.middleware import TraceIdMiddleware
from app.core.database.db import cooperativa
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.identidad import Actor
from app.modules.auth import agencias
from app.modules.caja.router import router
from app.modules.seguridad import funciones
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
            archivo = (
                Path(__file__).resolve().parents[2]
                / "migrations/cooperativa/202612181230_caj_limite_alta.up.sql"
            )
            sql = archivo.read_text().replace("N'CooperativaDB'", f"N'{base}'")
            with motor_test.begin() as conn:
                conn.execute(
                    text(
                        "EXEC sys.sp_set_session_context N'migration_database', :base"
                    ),
                    {"base": base},
                )
                for _ in range(2):
                    conn.exec_driver_sql(sql)
                assert (
                    conn.scalar(
                        text(
                            "SELECT COUNT(*) FROM Caja.CajaFisica WHERE RequiereLimiteApertura=1"
                        )
                    )
                    == 0
                )
            yield motor_test
        finally:
            motor_test.dispose()


@pytest.fixture
def seguridad_local() -> Iterator[Engine]:
    with contextmanager(copia_desechable)(
        "SeguridadDB_E7_Actual_Lab", "SeguridadDB_AltaPermiso_Lab"
    ) as base:
        local = motor(base)
        try:
            yield local
        finally:
            local.dispose()


def test_alta_caja_guarda_agencia_duplicados_estado_y_auditoria(
    engine: Engine, seguridad_local: Engine, monkeypatch
) -> None:
    monkeypatch.setattr(agencias, "get_engine", lambda _: engine)
    monkeypatch.setattr(funciones, "get_engine", lambda _: seguridad_local)
    with engine.begin() as conn:
        agencia = conn.execute(
            text("""
            SELECT TOP (1) IdAgencia FROM Organizacion.Agencia WHERE Estado='A' AND TipoAgencia='Matriz' ORDER BY IdAgencia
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
    simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_agencia=agencia))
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
    simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_agencia=segunda))
    rechazo = cliente.post(RUTA, json=datos)
    assert rechazo.status_code == 403, rechazo.text
    assert rechazo.json()["code"] == "ACCESO_EXCLUSIVO_MATRIZ"
    simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_agencia=agencia))
    barrera = Barrier(2)

    def crear(valor):
        barrera.wait(timeout=10)
        return cliente.post(
            RUTA, json={**datos, "codigoCaja": valor}, headers={"X-Request-Id": traza}
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        alta, conflicto = sorted(
            pool.map(crear, [codigo, codigo.lower()]), key=lambda r: r.status_code
        )
    assert conflicto.status_code == 409, conflicto.text
    assert conflicto.json()["code"] == "CODIGO_CAJA_DUPLICADO"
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
            SELECT IdAgencia, Estado, DescripcionEstado, LimiteEfectivoCaja, RequiereLimiteApertura
            FROM Caja.CajaFisica WHERE IdCajaFisica=:id
        """),
            {"id": id_caja},
        ).one()
        assert caja == (agencia, False, "En mantenimiento", None, True)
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


def test_migracion_alta_idempotente():
    archivo = (
        Path(__file__).resolve().parents[2]
        / "migrations/seguridad/202612181220_caj_alta_caja_fisica_evento.up.sql"
    )
    with contextmanager(copia_desechable)(
        "SeguridadDB_E7_Actual_Lab", "SeguridadDB_CajaAlta_Lab"
    ) as base:
        sql = archivo.read_text(encoding="utf8").replace("N'SeguridadDB'", f"N'{base}'")
        motor_test = motor(base)
        try:
            with motor_test.begin() as conn:
                conn.execute(
                    text(
                        "EXEC sys.sp_set_session_context N'migration_database', :base"
                    ),
                    {"base": base},
                )
                for _ in range(2):
                    conn.exec_driver_sql(sql)
                assert (
                    conn.scalar(
                        text(
                            "SELECT COUNT(*) FROM Auditoria.TipoEvento WHERE CodigoEvento='CAJ_CAJA_CREADA'"
                        )
                    )
                    == 1
                )
        finally:
            motor_test.dispose()
