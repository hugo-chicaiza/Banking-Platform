"""Publicación y permisos HTTP con SQL Server en una base local desechable."""

import os
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad, en_entidad, instalar_contexto
from app.core.security import plataforma
from app.modules.catalogos import oficiales
from scripts.generar_aislamiento import _base, politicas
from scripts.preparar_profesiones_par_i02 import FUENTE as FUENTE_CES
from scripts.preparar_profesiones_par_i02 import TOTAL_TITULACIONES, preparar
from tests.sesion import simular_sesion, usuario_con_roles
from tests.unit.test_par_i02_oficiales import CSV, FUENTE

pytestmark = pytest.mark.skipif(
    os.getenv("PAR_I02_SQL_LOCAL") != "1",
    reason="Requiere SQL Server aislado en 127.0.0.1:11435.",
)
MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612281750_par_i02_ediciones_oficiales"
)


@pytest.fixture
def motor_oficial():
    clave = os.environ["PAR_I02_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;DATABASE="
    )
    nombre = f"BankingPAROficial_{uuid4().hex}"
    with closing(
        pyodbc.connect(cadena + "master", autocommit=True, timeout=8)
    ) as master:
        master.execute(f"CREATE DATABASE [{nombre}]")
        motor = None
        try:
            with closing(
                pyodbc.connect(cadena + nombre, autocommit=True, timeout=8)
            ) as conn:
                _instalar(conn, nombre)
            motor = create_engine(
                "mssql+pyodbc://",
                creator=lambda: pyodbc.connect(cadena + nombre, timeout=8),
            )
            instalar_contexto(motor)
            yield motor
        finally:
            if motor is not None:
                motor.dispose()
            master.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{nombre}]")


def _instalar(conn: pyodbc.Connection, nombre: str) -> None:
    conn.execute("EXEC sys.sp_set_session_context N'migration_database',?", nombre)
    conn.execute("CREATE SCHEMA Catalogo")
    conn.execute("CREATE SCHEMA Auditoria")
    conn.execute("""
        CREATE TABLE Catalogo.Prueba(IdEntidad smallint NOT NULL);
        CREATE TABLE Auditoria.EventoPendiente (
            IdEvento uniqueidentifier PRIMARY KEY, CodigoEvento varchar(60) NOT NULL,
            Contenido nvarchar(max) NOT NULL
        );
    """)
    conn.execute(_base()["00_base.up.sql"])
    archivos = politicas(
        [
            {
                "esquema": "Catalogo",
                "tabla": "Prueba",
                "grupo": "Propia",
                "tipo": "smallint",
            }
        ]
    )
    conn.execute(archivos["10_politica_Catalogo.up.sql"])
    conn.execute(archivos["activar_Catalogo.sql"])
    up = MIGRACION.with_suffix(".up.sql").read_text(encoding="utf-8")
    down = MIGRACION.with_suffix(".down.sql").read_text(encoding="utf-8")
    conn.execute(up)
    conn.execute(up)
    conn.execute(down)
    conn.execute(down)
    conn.execute(up)


def _cliente(motor: Engine, entidad: int, actor: int) -> TestClient:
    app = FastAPI()
    app.include_router(oficiales.router)
    simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_interno=actor))

    @app.middleware("http")
    async def fijar_entidad(request: Request, call_next):
        with en_entidad(Entidad(entidad)):
            return await call_next(request)

    def conexion():
        with motor.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    return TestClient(app)


def _cargar(
    cliente: TestClient,
    csv: bytes,
    version: str,
    desde: str,
    catalogo: str = "ciiu",
    *,
    fuente: str | None = None,
):
    respuesta = cliente.post(
        f"/oficiales/{catalogo}/importaciones",
        content=csv,
        headers={
            "Content-Type": "text/csv",
            "X-Nombre-Archivo": "catalogo.csv",
            "X-Version": version,
            "X-Fuente": fuente
            or {
                "ciiu": FUENTE,
                "profesiones": "https://gaceta.ces.gob.ec/catalogo",
                "seps-t01": "https://www.seps.gob.ec/catalogo",
            }[catalogo],
            "X-Vigencia-Desde": desde,
        },
    )
    assert respuesta.status_code == 201, respuesta.text
    revision = respuesta.json()
    assert not [f for f in revision["filas"] if f["error"]]
    return f"/oficiales/importaciones/{revision['idImportacion']}/aplicar"


# REQ asvs 8.2.2
def test_http_publicacion_vigente_historial_e_importacion_privada(
    motor_oficial, monkeypatch
):
    monkeypatch.setattr(plataforma, "_consultar", lambda id_: id_ in {1, 2})
    monkeypatch.setattr(oficiales, "hoy", lambda: date(2027, 1, 1))
    with (
        _cliente(motor_oficial, 41, 1) as a,
        _cliente(motor_oficial, 42, 1) as otra_entidad,
        _cliente(motor_oficial, 41, 2) as otro_actor,
    ):
        primera = _cargar(a, CSV, "4.1-v1", "2027-01-01")
        assert otra_entidad.post(primera).status_code == 404
        assert otro_actor.post(primera).status_code == 404
        for _ in range(2):
            assert a.post(primera).json() == {"filasAplicadas": 4}
        repetida = _cargar(otra_entidad, CSV, "4.1-v1", "2027-01-01")
        assert otra_entidad.post(repetida).json() == {"filasAplicadas": 4}
        nueva = CSV + b"A0111.1,Detalle nuevo,A0111\n"
        conflicto = _cargar(a, nueva, "4.1-v1", "2027-01-01")
        assert a.post(conflicto).status_code == 409
        futura = _cargar(a, nueva, "4.1-v2", "2027-01-02")
        assert a.post(futura).json() == {"filasAplicadas": 5}
        ruta = "/oficiales/ciiu/valores"
        assert (
            otra_entidad.get(ruta, params={"buscar": "A0111.1"}).json()["valores"] == []
        )

        assert len(a.get(ruta, params={"version": "4.1-v2"}).json()["valores"]) == 5
        assert a.get(ruta, params={"idEntidad": 42}).status_code == 400
        assert (
            a.get("/oficiales/ciiu/ediciones").json()[1]["vigenciaHasta"]
            == "2027-01-01"
        )
        monkeypatch.setattr(oficiales, "hoy", lambda: date(2027, 1, 2))
        assert len(otra_entidad.get(ruta).json()["valores"]) == 5
        for nombre in ("profesiones", "seps-t01"):
            archivo = _cargar(
                a, b"Codigo,Nombre,Padre\n01,Valor QA,\n", "1", "2027-01-01", nombre
            )
            assert a.post(archivo).json() == {"filasAplicadas": 1}
            assert (
                otra_entidad.get(f"/oficiales/{nombre}/valores").json()["valores"][0][
                    "codigo"
                ]
                == "01"
            )
    with motor_oficial.connect() as conn:
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Auditoria.EventoPendiente")
            ).scalar_one()
            == 4
        )


@pytest.mark.skipif(
    not os.getenv("PAR_I02_PDF_CES"),
    reason="Indique el PDF histórico oficial para validar todas las titulaciones.",
)
def test_http_titulaciones_del_corte_ces(motor_oficial, monkeypatch):
    pdf = Path(os.environ["PAR_I02_PDF_CES"])
    csv_datos, manifiesto = preparar(pdf.read_bytes())
    assert manifiesto["corte_ces"] == "2026-02-25"
    monkeypatch.setattr(plataforma, "_consultar", lambda id_: id_ == 1)
    version = "ces-20260225-historico"
    with (
        _cliente(motor_oficial, 41, 1) as operador,
        _cliente(motor_oficial, 42, 2) as lector,
    ):
        carga = _cargar(
            operador, csv_datos, version, "2026-02-25", "profesiones", fuente=FUENTE_CES
        )
        assert lector.post(carga).status_code == 403
        for _ in range(2):
            resp = operador.post(carga)
            assert resp.status_code == 200
            assert resp.json() == {"filasAplicadas": TOTAL_TITULACIONES}
        consulta = lector.get(
            "/oficiales/profesiones/valores",
            params={"version": version, "buscar": "MAE-09-1-5-F-01j"},
        )
        assert consulta.status_code == 200
        valores = consulta.json()["valores"]
        assert len(valores) == 1
        assert valores[0]["nombre"].endswith(
            "Clínica Psicodinámica en niños y adolescentes"
        )
    with motor_oficial.connect() as conn:
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Catalogo.EdicionOficial")
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Catalogo.ValorOficial")
            ).scalar_one()
            == TOTAL_TITULACIONES
        )
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Auditoria.EventoPendiente")
            ).scalar_one()
            == 1
        )
