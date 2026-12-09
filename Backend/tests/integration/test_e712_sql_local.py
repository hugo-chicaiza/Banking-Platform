"""E7-12: consultas contra una copia local de laboratorio (no modifica datos)."""

import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import URL, Connection, Engine, create_engine, text
from sqlalchemy.pool import NullPool

from app.modules.aprobaciones import router as router_aprobaciones
from app.modules.caja import fin_de_dia
from app.modules.transacciones import detalle
from app.modules.transacciones import repository as repo
from tests.caja_contexto import usuario

pytestmark = pytest.mark.skipif(
    os.getenv("E712_SQL_LOCAL") != "1", reason="Laboratorio SQL Server local"
)


def _motor(base: str) -> Engine:
    odbc = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        f"DATABASE={base};Trusted_Connection=yes;TrustServerCertificate=yes;"
    )
    return create_engine(
        URL.create("mssql+pyodbc", query={"odbc_connect": odbc}), poolclass=NullPool
    )


@pytest.fixture
def conn(monkeypatch: pytest.MonkeyPatch) -> Iterator[Connection]:
    seguridad = _motor("SeguridadDB_E7_Actual_Lab")
    monkeypatch.setattr(
        router_aprobaciones, "servicio", lambda: SimpleNamespace(seguridad=seguridad)
    )
    with _motor("CooperativaDB_E7_Actual_Lab").connect() as c:
        yield c
        c.rollback()


def _una(conn: Connection, sql: str) -> dict[str, Any]:
    fila = conn.execute(text(sql)).mappings().first()
    if fila is None:
        pytest.skip("El laboratorio no tiene datos para este caso")
    return dict(fila)


def test_filtros_nuevos(conn: Connection) -> None:
    t = _una(
        conn,
        "SELECT TOP (1) IdTransaccion, NumeroComprobante, IdJornadaCaja, CreadoPor"
        " FROM Transacciones.Transaccion"
        " WHERE NumeroComprobante IS NOT NULL AND IdJornadaCaja IS NOT NULL",
    )
    filtros = {
        "id_cajero": t["CreadoPor"],
        "id_jornada": t["IdJornadaCaja"],
        "numero_comprobante": t["NumeroComprobante"],
    }
    orden = ("fechaHoraSistema", "desc")
    filas, total = repo.listar_transacciones(conn, filtros, orden, 0, 20)
    assert total == 1
    assert filas[0]["IdTransaccion"] == t["IdTransaccion"]
    filtros["id_cajero"] = 2_000_000_000
    assert repo.listar_transacciones(conn, filtros, orden, 0, 20) == ([], 0)


@pytest.mark.parametrize(
    "condicion",
    [
        "IdJornadaCaja IS NOT NULL",
        "IdSolicitud IS NOT NULL",
        "TipoOperacion = 'Reverso'",
        "IdTransaccion IN (SELECT IdTransaccion FROM Transacciones.TransaccionPersona)",
        "IdTransaccion IN (SELECT IdTransaccion FROM Transacciones.TransaccionComision)",
    ],
)
def test_detalle(conn: Connection, condicion: str) -> None:
    t = _una(
        conn,
        "SELECT TOP (1) IdTransaccion FROM Transacciones.Transaccion"
        f" WHERE {condicion} ORDER BY IdTransaccion DESC",
    )
    datos = detalle.consultar(conn, t["IdTransaccion"], "org_prueba")
    if "Persona" in condicion:
        assert datos["persona"].nombre
        assert datos["persona"].documento_enmascarado.startswith("****")
    if "Comision" in condicion:
        assert datos["comisiones"]
    if "IdSolicitud" in condicion:
        assert datos["aprobacion"] is not None


def test_fin_de_dia(conn: Connection) -> None:
    abierta = _una(
        conn,
        "SELECT TOP (1) IdJornadaCaja, IdAgencia FROM Caja.JornadasCaja"
        " WHERE Estado = 'ABIERTA' AND FechaHoraApertura < SYSDATETIME() ORDER BY IdJornadaCaja",
    )
    agencia = abierta["IdAgencia"]
    sesion = replace(usuario("SUPERVISOR", agencia=agencia), id_organizacion="org_x")
    resultado = fin_de_dia.consultar(conn, sesion, agencia, None)
    jornadas = resultado.puntos[0]
    assert resultado.listo is False
    assert jornadas.estado == "FALLIDO"
    esperadas = conn.execute(
        text(
            "SELECT COUNT(*) FROM Caja.JornadasCaja"
            " WHERE Estado = 'ABIERTA' AND IdAgencia = :a"
            # El laboratorio tiene aperturas de prueba con fecha futura
            " AND FechaHoraApertura < DATEADD(day, 1, :f)"
        ),
        {"a": agencia, "f": resultado.fecha},
    ).scalar_one()
    assert jornadas.cantidad == esperadas


def test_jornada_cerrada_solo_cuenta_en_su_dia(conn: Connection) -> None:
    j = _una(
        conn,
        "SELECT TOP (1) j.IdJornadaCaja, j.IdAgencia, f.Fecha FROM Caja.JornadasCaja j"
        " JOIN Contabilidad.FechaContable f ON f.IdFechaContable ="
        " Contabilidad.fn_IdFechaContable(j.FechaHoraApertura)"
        " WHERE j.Estado = 'CERRADA' ORDER BY j.IdJornadaCaja DESC",
    )

    def ids(fecha: date) -> list[int]:
        filas = fin_de_dia.jornadas(conn, j["IdAgencia"], fecha)
        return [f["IdJornadaCaja"] for f in filas]

    assert j["IdJornadaCaja"] in ids(j["Fecha"])
    assert j["IdJornadaCaja"] not in ids(date(2020, 1, 2))
