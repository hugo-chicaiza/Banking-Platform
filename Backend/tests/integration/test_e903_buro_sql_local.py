"""Pruebas de E9-03 en SQL Server LocalDB con bases y datos sintéticos."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from unittest.mock import MagicMock
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import DBAPIError

from app.core.config.settings import Settings
from app.core.database.db import cooperativa
from app.core.security import audit
from app.modules.creditos import buro, buro_api
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("E903_SQL_LOCAL") != "1", reason="Requiere SQL Server LocalDB"
)
DSN = (
    r"DRIVER={ODBC Driver 18 for SQL Server};SERVER=(localdb)\MSSQLLocalDB;"
    "Trusted_Connection=yes;Encrypt=no;DATABASE="
)
MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
BURO = "cooperativa/202611292300_creditos_buro.up.sql"
EVENTO = "seguridad/202611292300_creditos_buro_evento.up.sql"
POST = "/creditos/buro/consultas"
PETICION = {"idCliente": 1, "consentimientoTitular": True}
GET = "/creditos/clientes/1/buro/vigente"
HOY = date(2026, 11, 29)


def _migrar(conn, archivo):
    conn.exec_driver_sql((MIGRACIONES / archivo).read_text(encoding="utf-8"))


@pytest.fixture
def bd(request, monkeypatch):
    nombre = "E903_" + uuid4().hex
    with pyodbc.connect(DSN + "master", autocommit=True, timeout=5) as admin:
        admin.execute(f"CREATE DATABASE [{nombre}]")
        motor = create_engine(
            "mssql+pyodbc://",
            creator=lambda: pyodbc.connect(DSN + nombre, timeout=5),
            hide_parameters=True,
        )
        try:
            with motor.begin() as conn:
                for esquema in ("Clientes", "Credito", "Organizacion"):
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql("""
                    CREATE TABLE Organizacion.Agencia (IdAgencia char(3) PRIMARY KEY);
                    CREATE TABLE Clientes.Cliente (
                        IdCliente int PRIMARY KEY, TipoDocumento char(1), Identificacion varchar(20),
                        IdAgenciaRegistro char(3), Estado varchar(15), ConsentimientoDatos bit,
                        FechaConsentimiento datetime2(7)
                    );
                    INSERT Clientes.Cliente VALUES
                        (1,'C','0100000000','001','Activo',1,'2026-11-30T02:00:00.1234567'),
                        (2,'C','0200000000','001','Activo',0,NULL),
                        (3,'C','0300000000','002','Activo',1,'2026-11-28T12:00:00.0000000');
                    DECLARE @base sysname=DB_NAME();
                    EXEC sys.sp_set_session_context N'migration_database', @base;
                """)
                _migrar(conn, "cooperativa/202611172000_parametros_estructura.up.sql")
                _migrar(conn, "cooperativa/202611180802_aprobaciones_entrega.up.sql")
                conn.exec_driver_sql("""
                    CREATE TABLE Auditoria.TipoEvento (
                        CodigoEvento varchar(40) PRIMARY KEY, Modulo varchar(30),
                        Severidad varchar(20), EnTransaccion bit
                    );
                """)
                if getattr(request, "param", False):
                    conn.exec_driver_sql("""
                        CREATE TABLE Credito.ReporteBuro (
                            IdReporte bigint IDENTITY PRIMARY KEY, IdCliente int, Score smallint,
                            DiasMoraMaxima smallint, OperacionesCastigadas smallint, DeudaSistema decimal(18,2),
                            HistorialPositivo smallint, HistorialFraude bit, FechaConsulta datetime2(7)
                        );
                        INSERT Credito.ReporteBuro VALUES (1,590,20,0,250,10,0,'2026-11-28');
                    """)

            with (
                pytest.raises(DBAPIError, match="Falta confirmar"),
                motor.begin() as conn,
            ):
                conn.exec_driver_sql(
                    "EXEC sys.sp_set_session_context N'migration_database', N'otra';"
                )
                _migrar(conn, BURO)
            with motor.begin() as conn:
                assert (
                    conn.exec_driver_sql(
                        "SELECT COL_LENGTH('Credito.ReporteBuro','Origen')"
                    ).scalar()
                    is None
                )
                conn.exec_driver_sql("""
                    DECLARE @base sysname=DB_NAME();
                    EXEC sys.sp_set_session_context N'migration_database', @base;
                """)
                for archivo in (BURO, EVENTO, BURO, EVENTO):
                    _migrar(conn, archivo)

            app = FastAPI()
            app.include_router(buro_api.router)
            simular_sesion(app, usuario_con_roles("ASESOR"))

            def conexion():
                with motor.connect() as conn:
                    yield conn

            app.dependency_overrides[cooperativa] = conexion
            monkeypatch.setattr(audit, "registrar", MagicMock())
            monkeypatch.setattr(buro_api, "hoy", lambda: HOY)
            monkeypatch.setattr(buro, "hoy", lambda: HOY)
            ajustes = Settings.model_construct(
                app_env="development",
                cre_buro_simulado_habilitado=True,
                cooperativa_db_server=r"(localdb)\MSSQLLocalDB",
                seguridad_db_server=r"(localdb)\MSSQLLocalDB",
            )
            monkeypatch.setattr(buro, "get_settings", lambda: ajustes)
            with TestClient(app) as api:
                yield motor, api
        finally:
            motor.dispose()
            admin.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{nombre}]")


@pytest.mark.parametrize("bd", [False, True], indirect=True, ids=["nueva", "legacy"])
def test_migraciones_y_flujo_solo_insercion(bd):
    motor, api = bd
    assert api.get(GET).json()["code"] == "BURO_SIN_REPORTE_VIGENTE"
    assert (
        api.post(POST, json={**PETICION, "idCliente": 2}).json()["code"]
        == "CONSENTIMIENTO_REQUERIDO"
    )
    assert (
        api.post(POST, json={**PETICION, "idCliente": 3}).json()["code"]
        == "CLIENTE_NO_ENCONTRADO"
    )
    respuesta = api.post(POST, json=PETICION)
    assert respuesta.status_code == 201, respuesta.text
    assert respuesta.json()["origen"] == "Simulado"
    assert respuesta.json()["vigenteHasta"] == "2026-12-28"
    assert api.post(POST, json=PETICION).status_code == 200
    assert api.get(GET).json() == respuesta.json()
    with motor.begin() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Credito.ReporteBuro WHERE Origen IS NOT NULL"
            ).scalar_one()
            == 1
        )
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Auditoria.TipoEvento"
            ).scalar_one()
            == 1
        )
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Auditoria.EventoPendiente"
            ).scalar_one()
            == 3
        )
    for sentencia in (
        "UPDATE Credito.ReporteBuro SET Score=900",
        "DELETE Credito.ReporteBuro",
    ):
        with pytest.raises(DBAPIError, match="57501"), motor.begin() as conn:
            conn.exec_driver_sql(sentencia)


def test_proveedor_no_disponible_sin_reporte_y_expiracion_inclusiva(bd, monkeypatch):
    motor, api = bd
    proveedor = MagicMock(wraps=buro.ProveedorSimulado())
    monkeypatch.setitem(buro._PROVEEDORES, "simulado", proveedor)
    assert api.post(POST, json=PETICION).status_code == 201

    proveedor.consultar.side_effect = buro.ProveedorNoDisponible()
    monkeypatch.setattr(buro_api, "hoy", lambda: date(2026, 12, 28))
    assert api.post(POST, json=PETICION).status_code == 200
    monkeypatch.setattr(buro_api, "hoy", lambda: date(2026, 12, 29))
    assert api.get(GET).json()["code"] == "BURO_SIN_REPORTE_VIGENTE"
    respuesta = api.post(POST, json=PETICION)
    assert respuesta.status_code == 503
    assert respuesta.json()["code"] == "BURO_NO_DISPONIBLE"
    assert proveedor.consultar.call_count == 2
    with motor.begin() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Credito.ReporteBuro"
            ).scalar_one()
            == 1
        )
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Auditoria.EventoPendiente"
            ).scalar_one()
            == 2
        )


def test_dos_consultas_simultaneas_crean_un_solo_reporte(bd, monkeypatch):
    _, api = bd
    proveedor = MagicMock(wraps=buro.ProveedorSimulado())
    monkeypatch.setitem(buro._PROVEEDORES, "simulado", proveedor)
    partida = Barrier(2, timeout=5)

    def consultar():
        partida.wait()
        return api.post(POST, json=PETICION)

    with ThreadPoolExecutor(max_workers=2) as pool:
        respuestas = [
            t.result(timeout=15)
            for t in (pool.submit(consultar), pool.submit(consultar))
        ]
    assert sorted(r.status_code for r in respuestas) == [200, 201]
    assert respuestas[0].json() == respuestas[1].json()
    proveedor.consultar.assert_called_once()


def test_reporte_simulado_vigente_no_llega_a_la_evaluacion_fuera_del_laboratorio(
    bd, monkeypatch
):
    motor, api = bd
    simulado = api.post(POST, json=PETICION)
    assert simulado.status_code == 201

    ajustes = buro.get_settings().model_copy(update={"app_env": "production"})
    monkeypatch.setattr(buro, "get_settings", lambda: ajustes)
    assert api.get(GET).status_code == 404
    assert api.post(POST, json=PETICION).status_code == 503
    with motor.begin() as conn, pytest.raises(HTTPException) as error:
        buro.exigir_reporte_vigente(conn, 1, "001", HOY)
    assert error.value.status_code == 404

    proveedor = MagicMock()
    proveedor.consultar.return_value = buro.DatosProveedor(
        score=610,
        dias_mora_maxima=30,
        operaciones_castigadas=0,
        deuda_sistema=Decimal(800),
        historial_positivo=12,
        historial_fraude=False,
        fecha_reporte=HOY,
        origen="Servicio",
        referencia_proveedor="reporte-qa",
    )
    monkeypatch.setitem(buro._PROVEEDORES, "servicio", proveedor)
    parametros = {"CRE_BURO_ADAPTADOR": "servicio", "CRE_BURO_VIGENCIA_DIAS": 7}
    monkeypatch.setattr(buro.general, "valor", lambda _, clave, __: parametros[clave])

    respuesta = api.post(POST, json=PETICION)
    assert respuesta.status_code == 201, respuesta.text
    assert respuesta.json()["origen"] == "Servicio"
    assert respuesta.json()["vigenteHasta"] < simulado.json()["vigenteHasta"]
    assert api.get(GET).json() == respuesta.json()
    assert api.post(POST, json=PETICION).json() == respuesta.json()
    proveedor.consultar.assert_called_once()
    with motor.begin() as conn:
        reporte = buro.exigir_reporte_vigente(conn, 1, "001", HOY)
        assert reporte.id_reporte == respuesta.json()["idReporte"]
        assert reporte.origen == "Servicio"
