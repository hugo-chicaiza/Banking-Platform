"""Vigencia y límites de parentesco contra SQL Server aislado."""

import os
from contextlib import closing
from datetime import date
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import URL, create_engine, text
from sqlalchemy.pool import NullPool

from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad, en_entidad, instalar_contexto
from app.core.security import audit
from app.modules.clientes import vinculos_personales
from scripts.generar_aislamiento import _base, politicas
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.environ.get("CLI_I08_SQL_LOCAL") != "1", reason="Requiere SQL Server aislado."
)
MIGRACION = Path(__file__).resolve().parents[2] / (
    "migrations/cooperativa/202612311330_cli_i08_parentesco.up.sql"
)


@pytest.fixture
def motor():
    base = f"BankingCLII08_{uuid4().hex}"
    clave = os.environ["CLI_I08_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;"
    )
    with closing(
        pyodbc.connect(cadena + "DATABASE=master", autocommit=True, timeout=5)
    ) as admin:
        admin.execute(f"CREATE DATABASE [{base}]")
        try:
            conexion = cadena + f"DATABASE={base}"
            with closing(pyodbc.connect(conexion, autocommit=True, timeout=5)) as conn:
                assert conn.execute("SELECT DB_NAME()").fetchval() == base
                conn.execute(
                    "EXEC sys.sp_set_session_context N'migration_database',?", base
                )
                conn.execute("CREATE SCHEMA Clientes")
                conn.execute("CREATE SCHEMA Catalogo")
                conn.execute("""
                    CREATE TABLE Clientes.Cliente (
                        IdEntidad smallint NOT NULL, IdCliente int NOT NULL, Nombres nvarchar(80),
                        Apellidos nvarchar(80), Estado varchar(20), TipoCliente varchar(15),
                        PRIMARY KEY (IdEntidad,IdCliente)
                    );
                    INSERT Clientes.Cliente VALUES (41,1,'Ana','QA','Activo','Natural'),
                        (41,2,'Sofia','QA','Activo','Natural'), (42,1,'Sara','QA','Activo','Natural'),
                        (42,3,'Rosa','QA','Activo','Natural');
                    CREATE TABLE Clientes.ClienteRelacion (
                        IdEntidad smallint NOT NULL, IdRelacion int IDENTITY PRIMARY KEY,
                        IdCliente int NOT NULL, IdClienteRelacionado int NOT NULL, TipoRelacion varchar(20) NOT NULL,
                        FechaInicio date NOT NULL, FechaFin date NULL, CreadoPor int NULL,
                        FechaCreacion datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
                        FinalizadoPor int NULL, FinalizadoEn datetime2 NULL
                    );
                    CREATE TABLE Catalogo.TipoRelacionCliente (
                        Codigo varchar(20) PRIMARY KEY, Nombre nvarchar(60) NOT NULL,
                        UnaVigente bit NOT NULL, RequiereSoporte bit NOT NULL,
                        Estado char(1) NOT NULL DEFAULT 'A', VigenciaDesde date NULL, VigenciaHasta date NULL
                    );
                """)
                conn.execute(_base()["00_base.up.sql"])
                reglas = politicas(
                    [
                        {
                            "esquema": "Clientes",
                            "tabla": tabla,
                            "grupo": "Propia",
                            "tipo": "smallint",
                        }
                        for tabla in ("Cliente", "ClienteRelacion")
                    ]
                )
                conn.execute(reglas["10_politica_Clientes.up.sql"])
                conn.execute(reglas["activar_Clientes.sql"])
                for _ in range(2):
                    conn.execute(MIGRACION.read_text(encoding="utf-8"))
                assert (
                    conn.execute(
                        "SELECT COUNT(*) FROM Catalogo.TipoRelacionCliente"
                    ).fetchval()
                    == 2
                )

            engine = create_engine(
                URL.create("mssql+pyodbc", query={"odbc_connect": conexion}),
                poolclass=NullPool,
                hide_parameters=True,
            )
            instalar_contexto(engine)
            try:
                yield engine
            finally:
                engine.dispose()
        finally:
            admin.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{base}]")


def test_registra_grado_y_vigencia_sin_cruzar_entidades(motor, monkeypatch):
    app = FastAPI()
    app.include_router(vinculos_personales.router, prefix="/clientes")
    simular_sesion(app, usuario_con_roles("ASESOR"))

    def conexion():
        with motor.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    eventos = []
    monkeypatch.setattr(audit, "registrar", eventos.append)
    monkeypatch.setattr(vinculos_personales, "hoy", lambda: date(2026, 12, 29))
    ruta = "/clientes/1/relaciones/personales"
    datos = {
        "tipo": "Consanguinidad",
        "idClienteRelacionado": 2,
        "fechaInicio": "2026-12-20",
    }
    with TestClient(app) as http:
        with en_entidad(Entidad(41)):
            assert http.post(ruta, json=datos).status_code == 400
            assert (
                http.post(
                    ruta, json={**datos, "tipo": "Afinidad", "grado": 3}
                ).status_code
                == 400
            )
            assert (
                http.post(
                    ruta, json={**datos, "idClienteRelacionado": 3, "grado": 2}
                ).status_code
                == 422
            )
            respuesta = http.post(ruta, json={**datos, "grado": 2})
            assert respuesta.status_code == 201, respuesta.text
            relacion = respuesta.json()
            with motor.connect() as conn:
                assert conn.execute(
                    text(
                        "SELECT IdEntidad,GradoParentesco FROM Clientes.ClienteRelacion WHERE IdRelacion=:id",
                    ),
                    {"id": relacion},
                ).one() == (41, 2)
            assert http.post(ruta, json={**datos, "grado": 2}).status_code == 409
            historial = http.get(ruta)
            assert historial.headers["cache-control"] == "no-store"
            assert historial.json()[0]["grado"] == 2

        with en_entidad(Entidad(42)):
            assert http.get(ruta).json() == []
            assert (
                http.post(
                    f"{ruta}/{relacion}/fin", json={"fechaFin": "2026-12-25"}
                ).status_code
                == 404
            )

        with en_entidad(Entidad(41)):
            assert (
                http.post(
                    f"{ruta}/{relacion}/fin", json={"fechaFin": "2026-12-25"}
                ).status_code
                == 204
            )
            assert (
                http.get(ruta, params={"aFecha": "2026-12-24"}).json()[0]["grado"] == 2
            )
            assert http.get(ruta, params={"aFecha": "2026-12-25"}).json() == []

    assert [(e.accion, e.id_registro) for e in eventos] == [
        ("CLI_RELACION_INICIADA", str(relacion)),
        ("CLI_RELACION_TERMINADA", str(relacion)),
    ]
