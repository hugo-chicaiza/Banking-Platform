"""Vigencia, persistencia y auditoría de cónyuge y referencia en SQL Server LocalDB."""

import os
from datetime import date
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core.database.db import cooperativa
from app.core.migraciones.archivos import lotes
from app.core.security import audit
from app.modules.clientes import vinculos_personales
from app.modules.seguridad import funciones
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("E5387_VINCULOS_SQL_LOCAL") != "1", reason="Requiere SQL Server LocalDB"
)
DSN = (
    r"DRIVER={ODBC Driver 18 for SQL Server};SERVER=(localdb)\EnquoAccesosQA;"
    "Trusted_Connection=yes;Encrypt=no;DATABASE="
)
MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations/cooperativa"
RUTA = "/clientes/1/relaciones/personales"


@pytest.fixture
def bd():
    nombre = "E5387Vinculos_" + uuid4().hex
    with pyodbc.connect(DSN + "master", autocommit=True, timeout=5) as admin:
        admin.execute(f"CREATE DATABASE [{nombre}]")
        motor = create_engine(
            "mssql+pyodbc://",
            creator=lambda: pyodbc.connect(DSN + nombre, timeout=5),
            hide_parameters=True,
        )
        try:
            with motor.begin() as conn:
                for esquema in ("Clientes", "Organizacion", "Catalogo", "Cuentas"):
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql("""
                    CREATE TABLE Organizacion.Agencia(IdAgencia char(3) PRIMARY KEY);
                    CREATE TABLE Cuentas.Cuenta(IdCuenta int PRIMARY KEY);
                    CREATE TABLE Clientes.Cliente(IdCliente int PRIMARY KEY, Nombres nvarchar(80),
                        Apellidos nvarchar(80), FechaNacimiento date, Estado varchar(20), TipoCliente varchar(15));
                    INSERT Clientes.Cliente VALUES
                        (1,'Sofia','Prueba','19920512','Activo','Natural'),
                        (2,'Rosa','Prueba','19900615','Activo','Natural'),
                        (3,'Luis','Prueba','19920301','Activo','Natural'),
                        (4,'Empresa','Prueba','20000101','Activo','Juridico'),
                        (5,'Ana','Prueba','20170615','Activo','Natural');
                """)
                conn.exec_driver_sql(
                    "DECLARE @base sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_database',@base;"
                )
                for archivo in (
                    "202611172000_parametros_estructura.up.sql",
                    "202611232332_clientes_relaciones_autorizados.up.sql",
                    "202611262000_firmantes_cliente.up.sql",
                ):
                    for lote in lotes(
                        (MIGRACIONES / archivo).read_text(encoding="utf-8")
                    ):
                        conn.exec_driver_sql(lote)
            yield motor
        finally:
            motor.dispose()
            admin.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;"
            )
            admin.execute(f"DROP DATABASE [{nombre}];")


def test_alta_fin_y_consulta_de_vigencia(bd, monkeypatch):
    app = FastAPI()
    app.include_router(vinculos_personales.router, prefix="/clientes")
    simular_sesion(app, usuario_con_roles("ASESOR"))

    def conexion():
        with bd.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    eventos: list[audit.EventoAuditoria] = []
    monkeypatch.setattr(audit, "registrar", eventos.append)
    monkeypatch.setattr(funciones, "autorizar_operacion", lambda *_: False)
    monkeypatch.setattr(vinculos_personales, "hoy", lambda: date(2026, 11, 28))

    with TestClient(app) as cliente:
        datos = {
            "tipo": "Conyuge",
            "idClienteRelacionado": 2,
            "fechaInicio": "2026-11-25",
        }
        assert (
            cliente.post(RUTA, json={**datos, "idClienteRelacionado": 1}).status_code
            == 422
        )
        assert (
            cliente.post(RUTA, json={**datos, "idClienteRelacionado": 5}).status_code
            == 422
        )
        assert cliente.post(RUTA.replace("/1/", "/4/"), json=datos).status_code == 422
        respuesta = cliente.post(RUTA, json=datos)
        assert respuesta.status_code == 201, respuesta.text
        conyuge = respuesta.json()
        assert cliente.post(RUTA, json=datos).status_code == 409
        respuesta = cliente.post(
            RUTA, json={**datos, "tipo": "Referencia", "idClienteRelacionado": 3}
        )
        assert respuesta.status_code == 201, respuesta.text
        referencia = respuesta.json()

        fin = {"fechaFin": "2026-11-27"}
        ruta_fin = f"{RUTA}/{conyuge}/fin"
        assert cliente.post(ruta_fin, json=fin).status_code == 204
        assert cliente.post(ruta_fin, json=fin).status_code == 409
        historial = cliente.get(RUTA)
        assert historial.headers["cache-control"] == "no-store"
        assert {fila["tipo"]: fila["fechaFin"] for fila in historial.json()} == {
            "Conyuge": "2026-11-27",
            "Referencia": None,
        }
        for fecha, esperados in (
            ("2026-11-26", {conyuge, referencia}),
            ("2026-11-27", {referencia}),
        ):
            vigente = cliente.get(RUTA, params={"aFecha": fecha})
            assert {fila["idRelacion"] for fila in vigente.json()} == esperados

        simular_sesion(app, usuario_con_roles("SUPERVISOR"))
        assert cliente.get(RUTA).status_code == 200
        assert cliente.post(RUTA, json=datos).status_code == 403
        assert cliente.post(f"{RUTA}/{referencia}/fin", json=fin).status_code == 403

    with bd.connect() as conn:
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Clientes.ClienteRelacion")
            ).scalar_one()
            == 2
        )
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Cuentas.CuentaAutorizado")
            ).scalar_one()
            == 0
        )
    assert [(e.accion, e.id_registro) for e in eventos] == [
        ("CLI_RELACION_INICIADA", str(conyuge)),
        ("CLI_RELACION_INICIADA", str(referencia)),
        ("CLI_RELACION_TERMINADA", str(conyuge)),
    ]
