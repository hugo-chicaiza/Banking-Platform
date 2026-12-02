"""E6-01/02: row locks and rollback on a disposable SQL Server."""

import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import HTTPException
from sqlalchemy import URL, create_engine
from sqlalchemy.exc import OperationalError

from app.modules.cuentas import service

pytestmark = pytest.mark.skipif(
    os.getenv("GITHUB_ACTIONS") != "true" or not os.getenv("E6_SQL_CI_PORT"),
    reason="Requiere SQL Server temporal del workflow E6",
)


def test_primer_deposito_respeta_minimo_rollback_y_concurrencia(monkeypatch):
    motor = create_engine(
        URL.create(
            "mssql+pyodbc",
            username="sa",
            password=os.environ["E6_SQL_CI_PASSWORD"],
            host="127.0.0.1",
            port=int(os.environ["E6_SQL_CI_PORT"]),
            database="tempdb",
            query={
                "driver": "ODBC Driver 18 for SQL Server",
                "TrustServerCertificate": "yes",
            },
        ),
        connect_args={"timeout": 3},
    )
    monkeypatch.setattr(
        service.repository,
        "obtener_subproducto",
        lambda *_: {"estado_producto": "A", "estado_subproducto": "A"},
    )
    monkeypatch.setattr(
        service, "cliente_habilitado", lambda *_: SimpleNamespace(habilitado=True)
    )
    try:
        fin = monotonic() + 80
        while True:
            try:
                with motor.connect() as conn:
                    assert (
                        conn.exec_driver_sql("SELECT DB_NAME()").scalar_one()
                        == "tempdb"
                    )
                break
            except OperationalError:
                if monotonic() >= fin:
                    raise
                sleep(2)
        with motor.begin() as conn:
            conn.exec_driver_sql("CREATE SCHEMA Cuentas")
            conn.exec_driver_sql("""
                CREATE TABLE Cuentas.Cuenta (
                    IdCuenta int PRIMARY KEY, Estado varchar(20), IdCliente int, IdSubProducto int,
                    MontoAperturaAplicado decimal(18,2), IdAgencia varchar(3), FechaActivacion datetime2
                );
                CREATE TABLE Cuentas.CuentaEvento (
                    IdCuenta int, TipoEvento varchar(20), EstadoAnterior varchar(20),
                    EstadoActual varchar(20), Detalle nvarchar(80), RealizadoPor int,
                    IdAgencia varchar(3), FechaEvento datetime2
                );
                INSERT Cuentas.Cuenta VALUES (1,'PendienteDeposito',1,1,20,'002',NULL);
            """)
        with pytest.raises(HTTPException) as rechazo, motor.begin() as conn:
            service.activar_si_corresponde(conn, 1, Decimal(10), 10)
        assert rechazo.value.status_code == 422
        assert (
            cast(dict[str, str], rechazo.value.detail)["code"] == "MONTO_BAJO_APERTURA"
        )

        with motor.connect() as conn:
            with conn.begin() as transaccion:
                assert service.activar_si_corresponde(conn, 1, Decimal(20), 10)
                transaccion.rollback()
            assert (
                conn.exec_driver_sql("SELECT Estado FROM Cuentas.Cuenta").scalar_one()
                == "PendienteDeposito"
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT COUNT(*) FROM Cuentas.CuentaEvento"
                ).scalar_one()
                == 0
            )

        esperando = Event()

        def segundo():
            with motor.begin() as conn:
                conn.exec_driver_sql("SET LOCK_TIMEOUT 10000")
                esperando.set()
                return service.activar_si_corresponde(conn, 1, Decimal(20), 11)

        with ThreadPoolExecutor(max_workers=1) as ejecutor:
            with motor.begin() as conn:
                assert service.activar_si_corresponde(conn, 1, Decimal(20), 10)
                pendiente = ejecutor.submit(segundo)
                assert esperando.wait(5)
                assert not pendiente.done()
            assert pendiente.result(timeout=12) is False

        with motor.connect() as conn:
            estado, fecha = conn.exec_driver_sql(
                "SELECT Estado, FechaActivacion FROM Cuentas.Cuenta"
            ).one()
            assert estado == "Activa" and fecha is not None
            assert conn.exec_driver_sql(
                "SELECT TipoEvento, RealizadoPor FROM Cuentas.CuentaEvento"
            ).all() == [("Activacion", 10)]
    finally:
        motor.dispose()
