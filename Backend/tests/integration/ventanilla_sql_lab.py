"""Base desechable con una ventanilla que deposita, retira y reversa (PAR-I04 y PAR-I05).

Reglas, autorizador, movimiento, efectivo, asiento, comprobante y reverso son los reales.
Solo SQL Server local en 127.0.0.1:11435; datos ficticios. PAR_I04_SQL_LOCAL=1 y
PAR_I04_SQL_PASSWORD la activan.
"""

import os
import re
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.pool import NullPool

from app.core.database.db import cooperativa
from app.core.migraciones.archivos import lotes
from app.modules.caja.router import router as rutas_caja
from app.modules.catalogos.tipos_transaccion import router as rutas_tipos
from app.modules.transacciones.router import router as rutas_transacciones
from tests.caja_contexto import usuario
from tests.sesion import simular_sesion

requiere_sql = pytest.mark.skipif(
    os.environ.get("PAR_I04_SQL_LOCAL") != "1",
    reason="Requiere SQL Server aislado en 127.0.0.1:11435.",
)
BACKEND = Path(__file__).resolve().parents[2]
CAJERO = 7


def abrir(base: str, *, autocommit: bool = False) -> pyodbc.Connection:
    clave = os.environ["PAR_I04_SQL_PASSWORD"].replace("}", "}}")
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;DATABASE={base}",
        autocommit=autocommit,
        timeout=8,
    )


def migrar(conn: pyodbc.Connection, migracion: str, sentido: str) -> None:
    conn.execute(
        "DECLARE @b sysname=DB_NAME();"
        "EXEC sys.sp_set_session_context N'migration_database',@b"
    )
    ruta = BACKEND / "migrations/cooperativa" / f"{migracion}.{sentido}.sql"
    conn.execute(ruta.read_text(encoding="utf-8"))


@contextmanager
def base_desechable() -> Iterator[str]:
    nombre = f"CooperativaDB_ParI04_{uuid4().hex[:10]}"
    with closing(abrir("master", autocommit=True)) as master:
        master.execute(f"CREATE DATABASE {nombre}")
        try:
            guion = (BACKEND / "linea_base/cooperativa.sql").read_text("utf-8-sig")
            with closing(abrir(nombre, autocommit=True)) as conn:
                for lote in lotes(guion):
                    # Directivas de sqlcmd y cambio de base: ya se está en ella.
                    if not re.search(r"\AUSE |^:|\$\(__IsSqlCmd", lote, re.MULTILINE):
                        conn.execute(lote)
            yield nombre
        finally:
            master.execute(
                f"ALTER DATABASE {nombre} SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE {nombre}")


def motor(base: str, entidad: int) -> Engine:
    def crear() -> pyodbc.Connection:
        conn = abrir(base)
        conn.execute(
            "DECLARE @e smallint=?;EXEC sys.sp_set_session_context N'IdEntidad',@e",
            entidad,
        )
        conn.commit()
        return conn

    return create_engine(
        "mssql+pyodbc://", creator=crear, poolclass=NullPool, hide_parameters=True
    )


@dataclass(frozen=True)
class Ventanilla:
    motor: Engine
    cuenta: int
    canal: int
    jornada: int
    titular: int
    subproducto: int
    denominacion: int


def sembrar(base: str) -> Ventanilla:
    semilla = (BACKEND / "tests/sql/par_i04_ventanilla_semilla.sql").read_text("utf-8")
    conexiones = motor(base, 1)
    with closing(conexiones.raw_connection()) as conn:
        cursor = conn.cursor()
        cursor.execute(semilla)
        while cursor.description is None:
            assert cursor.nextset()
        ids = cursor.fetchone()
        assert ids is not None
        conn.commit()
    return Ventanilla(conexiones, *ids)


def cliente(conexiones: Engine, rol: str) -> TestClient:
    app = FastAPI()
    for router in (rutas_caja, rutas_transacciones):
        app.include_router(router)
    app.include_router(rutas_tipos, prefix="/catalogos")

    def conexion() -> Iterator[Connection]:
        with conexiones.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    simular_sesion(
        app, replace(usuario(rol), id_interno=CAJERO, id_organizacion="org_lab")
    )
    return TestClient(app)


def cuerpo_operacion(
    v: Ventanilla, base: str, monto: int, tipo: str | None
) -> dict[str, Any]:
    cuerpo: dict[str, Any] = {
        "idCuenta": v.cuenta,
        "monto": f"{monto}.00",
        "desglose": [{"idDenominacion": v.denominacion, "cantidad": monto // 10}],
        "registroUnico": uuid4().hex[:12].upper(),
    }
    if base == "Retiro":
        cuerpo |= {
            "idClientePresentante": v.titular,
            "tipoDocumentoVerificado": "P",
            "numeroDocumentoVerificado": "E7FICTICIO",
        }
    return cuerpo | ({"codigoTipoPropio": tipo} if tipo else {})


def operar(
    v: Ventanilla, base: str, monto: int, tipo: str | None = None
) -> dict[str, Any]:
    ruta = "depositos" if base == "Deposito" else "retiros"
    r = cliente(v.motor, "CAJERO").post(
        f"/caja/jornadas/{v.jornada}/{ruta}",
        json=cuerpo_operacion(v, base, monto, tipo),
    )
    assert r.status_code == 201, r.text
    return r.json()
