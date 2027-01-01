"""Consultas consentidas vía HTTP con SQL Server desechable y dos entidades."""

import json
import os
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError

from app.core.api.middleware import TraceIdMiddleware
from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad, en_entidad, instalar_contexto
from app.core.security import audit
from app.integrations.conectores import simulador
from app.modules.clientes import consultas_externas as consultas
from app.modules.seguridad import funciones
from scripts.generar_aislamiento import _base, politicas
from scripts.verificar_aislamiento import _PREDICADOS_SQL, revisar
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("PAR_I02_SQL_LOCAL") != "1", reason="SQL Server aislado"
)
RAIZ = Path(__file__).resolve().parents[2] / "migrations"
SOLICITUD = {"finalidad": "CONSULTA_IDENTIDAD", "motivo": "ACTUALIZACION_FICHA"}
AUTORIZACION = {
    "finalidad": "CONSULTA_IDENTIDAD",
    "versionAviso": 1,
    "idArchivo": 101,
    "confirmaFirma": True,
}


@pytest.fixture
def motor() -> Iterator[Engine]:
    clave = os.environ["PAR_I02_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;DATABASE="
    )
    nombre = f"BankingCLI949_{uuid4().hex}"
    with closing(
        pyodbc.connect(cadena + "master", autocommit=True, timeout=8)
    ) as master:
        master.execute(f"CREATE DATABASE [{nombre}]")
        engine = None
        try:
            with closing(
                pyodbc.connect(cadena + nombre, autocommit=True, timeout=8)
            ) as conn:
                _preparar(conn, nombre)
            engine = create_engine(
                "mssql+pyodbc://", creator=lambda: pyodbc.connect(cadena + nombre)
            )
            instalar_contexto(engine)
            yield engine
        finally:
            if engine is not None:
                engine.dispose()
            master.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{nombre}]")


def _preparar(conn: pyodbc.Connection, nombre: str) -> None:
    conn.execute("EXEC sys.sp_set_session_context N'migration_database',?", nombre)
    for esquema in ("Clientes", "Auditoria"):
        conn.execute(f"CREATE SCHEMA {esquema}")
    conn.execute("""
        CREATE ROLE multientidad_aplicacion;
        CREATE TABLE Clientes.Cliente (
            IdCliente int NOT NULL, IdEntidad smallint NOT NULL,
            IdAgenciaRegistro char(3) NOT NULL, Estado varchar(16) NOT NULL,
            TipoCliente varchar(16) NOT NULL, TipoDocumento char(1) NOT NULL,
            Identificacion varchar(16) NOT NULL, FechaNacimiento date NULL,
            PRIMARY KEY (IdCliente, IdEntidad)
        );
        CREATE TABLE Clientes.ClienteArchivo (
            IdArchivo bigint NOT NULL, IdEntidad smallint NOT NULL, IdCliente int NOT NULL,
            ClaseDocumento varchar(20) NOT NULL, EstadoAnalisis varchar(16) NOT NULL,
            Reemplazado bit NOT NULL,
            PRIMARY KEY (IdArchivo, IdEntidad), UNIQUE (IdEntidad, IdArchivo)
        );
        CREATE TABLE Auditoria.EventoPendiente (
            IdEvento uniqueidentifier PRIMARY KEY, CodigoEvento varchar(40) NOT NULL,
            Contenido nvarchar(max) NOT NULL
        );
        CREATE TABLE Auditoria.TipoEvento (
            CodigoEvento varchar(40) PRIMARY KEY, Modulo varchar(20) NOT NULL,
            Severidad varchar(20) NOT NULL, EnTransaccion bit NOT NULL,
            Estado char(1) NOT NULL DEFAULT 'A'
        );
        INSERT Clientes.Cliente VALUES
            (1,1,'001','Activo','Natural','C','1723456789','1990-01-01'),
            (1,2,'001','Activo','Natural','C','1723456790','1990-01-01'),
            (2,1,'002','Activo','Natural','R','1723456789001','1990-01-01'),
            (3,1,'001','Activo','Natural','R','1723456790001','1990-01-01'),
            (4,1,'001','Activo','Natural','C','1723456791','2020-01-01');
        INSERT Clientes.ClienteArchivo VALUES
            (101,1,1,'CONSENTIMIENTO','Limpio',0), (102,2,1,'CONSENTIMIENTO','Limpio',0),
            (103,1,3,'CONSENTIMIENTO','Limpio',0), (104,1,4,'CONSENTIMIENTO','Limpio',0);
    """)
    conn.execute(_base()["00_base.up.sql"])
    archivos = politicas(
        [
            {
                "esquema": "Clientes",
                "tabla": tabla,
                "grupo": "Propia",
                "tipo": "smallint",
            }
            for tabla in ("Cliente", "ClienteArchivo")
        ]
    )
    conn.execute(archivos["10_politica_Clientes.up.sql"])
    conn.execute(archivos["activar_Clientes.sql"])
    for archivo in (
        "cooperativa/202612292300_cli_i06_consultas_consentidas.up.sql",
        "seguridad/202612292301_cli_i06_eventos.up.sql",
    ):
        sql = (RAIZ / archivo).read_text(encoding="utf-8")
        conn.execute(sql)
        conn.execute(sql)


def _cliente(engine: Engine, id_entidad: int, rol: str = "ASESOR") -> TestClient:
    app = FastAPI()
    app.include_router(consultas.router)
    simular_sesion(app, replace(usuario_con_roles(rol), id_interno=71))

    @app.middleware("http")
    async def fijar_entidad(request: Request, call_next):
        with en_entidad(Entidad(id_entidad)):
            return await call_next(request)

    app.add_middleware(TraceIdMiddleware)

    def conexion():
        with engine.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    return TestClient(app)


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    monkeypatch.setattr(audit, "registrar", lambda *_: None)
    monkeypatch.setattr(funciones, "activa", lambda: False)
    for modulo in (consultas, simulador):
        monkeypatch.setattr(
            modulo, "get_settings", lambda: SimpleNamespace(app_env="development")
        )


def test_fk_impide_registrar_un_archivo_exclusivo_de_otra_entidad(motor):
    with (
        en_entidad(Entidad(1)),
        motor.connect() as db,
        pytest.raises(IntegrityError, match="FK_ConsentimientoFinalidad_Archivo"),
    ):
        db.execute(
            text("""
                INSERT Clientes.ConsentimientoFinalidad
                    (IdEntidad, IdCliente, Finalidad, VersionAviso, Canal, IdArchivo, OtorgadoPor)
                VALUES (1, 1, 'CONSULTA_IDENTIDAD', 1, 'OFICINA', 102, 71)
            """)
        )


# REQ asvs 8.2.2
# REQ cruce K-DAT-17
def test_consulta_requiere_consentimiento_propio_vigente_y_persiste_minimo(motor):
    ruta = "/1/consultas-externas"
    with (
        _cliente(motor, 1) as a,
        _cliente(motor, 2) as b,
        _cliente(motor, 1, "SUPERVISOR") as supervisor,
    ):
        assert a.post(ruta, json=SOLICITUD).status_code == 409
        assert a.post("/2/consultas-externas", json=SOLICITUD).status_code == 404
        assert (
            a.post(
                f"{ruta}/consentimientos", json={**AUTORIZACION, "idArchivo": 102}
            ).status_code
            == 422
        )
        assert (
            a.post(
                f"{ruta}/consentimientos", json={**AUTORIZACION, "confirmaFirma": False}
            ).status_code
            == 400
        )
        assert a.post(f"{ruta}/consentimientos", json=AUTORIZACION).status_code == 204
        assert b.post(ruta, json=SOLICITUD).status_code == 409
        assert supervisor.post(ruta, json=SOLICITUD).status_code == 403
        respuesta = a.post(
            ruta, json=SOLICITUD, headers={"X-Request-Id": "cli949-prueba"}
        )
        assert respuesta.status_code == 201, respuesta.text
        resultado = respuesta.json()
        assert resultado["resultado"] == "ENCONTRADO"
        assert resultado["idConsentimiento"] > 0
        assert b.get(ruta).json()["historial"] == []
        assert a.get(ruta).json()["historial"] == [resultado]
        retiro = f"{ruta}/consentimientos/{resultado['idConsentimiento']}"
        assert b.delete(retiro).status_code == 404
        assert a.delete(retiro).status_code == 204
        assert a.post(ruta, json=SOLICITUD).status_code == 409
        assert a.get(ruta).json()["historial"] == [resultado]

    with en_entidad(Entidad(1)), motor.connect() as conn:
        consulta = conn.execute(
            text("""
            SELECT IdEntidad, BaseLegal, Motivo, Actor, IdTrace, Resultado FROM Clientes.ConsultaExterna
        """)
        ).one()
        assert consulta == (
            1,
            "CONSENTIMIENTO",
            "ACTUALIZACION_FICHA",
            71,
            "cli949-prueba",
            "ENCONTRADO",
        )
        eventos = conn.execute(
            text("SELECT CodigoEvento, Contenido FROM Auditoria.EventoPendiente")
        ).all()
        assert {x.CodigoEvento for x in eventos} == {
            "CLI_CONSENTIMIENTO_OTORGADO",
            "CLI_CONSENTIMIENTO_REVOCADO",
            "CLI_CONSULTA_SIMULADA",
        }
        assert all("1723456789" not in evento.Contenido for evento in eventos)
        assert all(isinstance(json.loads(evento.Contenido), dict) for evento in eventos)
        propias = [
            {"esquema": "Clientes", "tabla": nombre, "grupo": "Propia"}
            for nombre in ("ConsentimientoFinalidad", "ConsultaExterna")
        ]
        assert revisar(propias, conn.execute(_PREDICADOS_SQL).mappings()) == []


def test_consulta_tributaria_separada_y_menor_rechazado(motor, monkeypatch):
    with _cliente(motor, 1) as cliente:
        assert (
            cliente.post(
                "/4/consultas-externas/consentimientos",
                json={**AUTORIZACION, "idArchivo": 104},
            ).status_code
            == 422
        )
        ruta = "/3/consultas-externas"
        finalidad = "CONSULTA_SRI"
        assert (
            cliente.post(
                f"{ruta}/consentimientos",
                json={**AUTORIZACION, "idArchivo": 103, "finalidad": finalidad},
            ).status_code
            == 204
        )
        assert cliente.post(ruta, json=SOLICITUD).status_code == 409
        respuesta = cliente.post(ruta, json={**SOLICITUD, "finalidad": finalidad})
        assert respuesta.status_code == 201, respuesta.text
        assert respuesta.json()["resultado"] == "ACTIVO"
        monkeypatch.setattr(
            consultas, "get_settings", lambda: SimpleNamespace(app_env="production")
        )
        assert cliente.get(ruta).status_code == 404
