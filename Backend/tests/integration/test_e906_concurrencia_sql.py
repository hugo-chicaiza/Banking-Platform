"""Locking exercise against a disposable SQL Server in GitHub Actions."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Event
from time import monotonic, sleep

import pytest
from fastapi import HTTPException
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import OperationalError

from app.modules.creditos import resolucion

pytestmark = pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") != "true"
    or not os.environ.get("E906_SQL_CI_PORT"),
    reason="Requiere el SQL Server temporal dedicado del workflow E9-06",
)


def test_dos_conexiones_resuelven_la_solicitud_una_sola_vez(monkeypatch):
    motor = create_engine(
        URL.create(
            "mssql+pyodbc",
            username="sa",
            password=os.environ["E906_SQL_CI_PASSWORD"],
            host="127.0.0.1",
            port=int(os.environ["E906_SQL_CI_PORT"]),
            database="tempdb",
            query={
                "driver": "ODBC Driver 18 for SQL Server",
                "TrustServerCertificate": "yes",
            },
        ),
        connect_args={"timeout": 3},
    )
    try:
        fin = monotonic() + 80
        while True:
            try:
                with motor.connect() as conn:
                    assert (
                        conn.execute(text("SELECT DB_NAME()")).scalar_one() == "tempdb"
                    )
                break
            except OperationalError:
                if monotonic() >= fin:
                    raise
                sleep(2)
        with motor.begin() as conn:
            conn.execute(text("CREATE SCHEMA Credito"))
            conn.execute(text("CREATE SCHEMA Clientes"))
            conn.execute(
                text("""
                CREATE TABLE Clientes.Cliente (IdCliente int PRIMARY KEY, Identificacion varchar(30));
                INSERT Clientes.Cliente VALUES (1,'QA-SINTETICO');
                CREATE TABLE Credito.CreditoSolicitud (
                    IdSolicitud bigint PRIMARY KEY, IdCliente int, IdGarante int, CreadoPor int,
                    Estado varchar(20), Monto decimal(18,2), PlazoMeses smallint,
                    IdTipoCredito int, IdProducto int, IdSubProducto int, SistemaAmortizacion varchar(12),
                    DeclaraLicitudFondos bit, CapacidadPago decimal(18,2),
                    TasaNominalAnual decimal(18,2), CuotaReferencial decimal(18,2), TotalIntereses decimal(18,2),
                    TotalSeguros decimal(18,2), TotalImpuestos decimal(18,2), IdAgencia char(3),
                    TipoRevision varchar(20), FechaResolucion datetime2
                );
                INSERT Credito.CreditoSolicitud (IdSolicitud,IdCliente,CreadoPor,Estado,Monto,IdAgencia)
                VALUES (1,1,1,'REVISION_MANUAL',100,'002');
                CREATE TABLE Credito.CreditoAprobacion (
                    IdAprobacion bigint IDENTITY PRIMARY KEY, IdSolicitud bigint, UsuarioID int,
                    NivelJerarquia int, Decision varchar(10), Observacion nvarchar(300),
                    UNIQUE(IdSolicitud,UsuarioID)
                );
                CREATE TABLE Credito.CreditoCondicionesAprobacion (
                    IdSolicitud bigint PRIMARY KEY, Monto decimal(18,2), Plazo smallint,
                    NivelRequerido int, VotosRequeridos int, Simulacion nvarchar(max),
                    RequiereConfirmacion bit, ConfirmadoUTC datetime2, ReferenciaAceptacion uniqueidentifier
                );
                CREATE TABLE Credito.CreditoSolicitudHistorialEstado (
                    IdSolicitud bigint, Observacion nvarchar(300), ModificadoPor int,
                    EstadoAnterior varchar(20), EstadoNuevo varchar(20), CodigoMotivo varchar(40), Valores nvarchar(max)
                );
            """)
            )
        # The authorization and policy fixtures are tested separately; contention,
        # row locks, status, vote and history below are real SQL Server operations.
        monkeypatch.setattr(resolucion, "_excluir_participantes", lambda *_: None)
        monkeypatch.setattr(resolucion, "regla", lambda *_: (3, 1))
        listo = Event()
        segundo_listo = Event()
        decidir = resolucion.Decision(decision="RECHAZAR", observacion="QA sintetico")
        fecha = date(2026, 12, 1)

        def primera():
            with motor.begin() as conn:
                conn.execute(text("SET LOCK_TIMEOUT 10000"))
                resultado = resolucion.decidir(conn, 1, "002", 2, 3, decidir, fecha)
                listo.set()
                assert segundo_listo.wait(10)
                sleep(1)
                return resultado.estado

        def segunda():
            assert listo.wait(10)
            with motor.begin() as conn:
                conn.execute(text("SET LOCK_TIMEOUT 10000"))
                segundo_listo.set()
                try:
                    resolucion.decidir(conn, 1, "002", 3, 3, decidir, fecha)
                except HTTPException as exc:
                    return exc.status_code
            return 200

        with ThreadPoolExecutor(max_workers=2) as concurrencia:
            primero = concurrencia.submit(primera)
            segundo = concurrencia.submit(segunda)
            assert primero.result(timeout=15) == "RECHAZADA"
            assert segundo.result(timeout=15) == 409
        with motor.connect() as conn:
            assert (
                conn.execute(
                    text("SELECT Estado FROM Credito.CreditoSolicitud")
                ).scalar_one()
                == "RECHAZADA"
            )
            assert conn.execute(
                text("SELECT UsuarioID FROM Credito.CreditoAprobacion")
            ).scalars().all() == [2]
            assert conn.execute(
                text("SELECT EstadoNuevo FROM Credito.CreditoSolicitudHistorialEstado")
            ).scalars().all() == ["RECHAZADA"]
    finally:
        motor.dispose()
