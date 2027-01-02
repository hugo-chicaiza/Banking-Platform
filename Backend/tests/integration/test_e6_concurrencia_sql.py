"""E6-01/02: row locks and rollback on a disposable SQL Server."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import HTTPException
from sqlalchemy import URL, create_engine
from sqlalchemy.exc import DBAPIError, OperationalError

from app.modules.cuentas import inactividad, service
from app.modules.notificaciones import eventos as trx_eventos
from app.modules.transacciones.repository import (
    CapasAutorizacion,
    aplicar_movimiento_cuenta,
    autorizar_operacion,
)

pytestmark = pytest.mark.skipif(
    os.getenv("GITHUB_ACTIONS") != "true" or not os.getenv("E6_SQL_CI_PORT"),
    reason="Requiere SQL Server temporal del workflow E6",
)


@pytest.fixture(scope="module")
def motor_sql():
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
                    MontoAperturaAplicado decimal(18,2), IdAgencia varchar(3), FechaActivacion datetime2,
                    FechaUltimoMovimientoCliente datetime2, FechaApertura datetime2
                );
                CREATE TABLE Cuentas.CuentaEvento (
                    IdCuenta int, TipoEvento varchar(20), EstadoAnterior varchar(20),
                    EstadoActual varchar(20), Detalle nvarchar(80), RealizadoPor int,
                    IdAgencia varchar(3), FechaEvento datetime2 DEFAULT SYSUTCDATETIME(),
                    IdCuentaEvento int IDENTITY
                );
                INSERT Cuentas.Cuenta VALUES (1,'PendienteDeposito',1,1,20,'002',NULL,NULL,'2026-01-01');
            """)
        yield motor
    finally:
        motor.dispose()


def test_primer_deposito_respeta_minimo_rollback_y_concurrencia(monkeypatch, motor_sql):
    motor = motor_sql
    monkeypatch.setattr(
        service.repository,
        "obtener_subproducto",
        lambda *_: {"estado_producto": "A", "estado_subproducto": "A"},
    )
    monkeypatch.setattr(
        service, "cliente_habilitado", lambda *_: SimpleNamespace(habilitado=True)
    )
    monkeypatch.setattr(service.requisitos_producto, "exigir", lambda *_: None)
    with pytest.raises(HTTPException) as rechazo, motor.begin() as conn:
        service.activar_si_corresponde(conn, 1, Decimal(10), 10)
    assert rechazo.value.status_code == 422
    assert cast(dict[str, str], rechazo.value.detail)["code"] == "MONTO_BAJO_APERTURA"

    with motor.connect() as conn:
        with conn.begin() as transaccion:
            assert service.activar_si_corresponde(conn, 1, Decimal(20), 10)
            transaccion.rollback()
        assert (
            conn.exec_driver_sql(
                "SELECT Estado FROM Cuentas.Cuenta WHERE IdCuenta=1"
            ).scalar_one()
            == "PendienteDeposito"
        )
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Cuentas.CuentaEvento WHERE IdCuenta=1"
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
            "SELECT Estado, FechaActivacion FROM Cuentas.Cuenta WHERE IdCuenta=1"
        ).one()
        assert estado == "Activa" and fecha is not None
        assert conn.exec_driver_sql(
            "SELECT TipoEvento, RealizadoPor FROM Cuentas.CuentaEvento WHERE IdCuenta=1"
        ).all() == [("Activacion", 10)]


def test_inactividad_respeta_movimiento_del_cliente_y_no_duplica_eventos(motor_sql):
    with motor_sql.begin() as conn:
        conn.exec_driver_sql("CREATE SCHEMA ProductosFinancieros")
        conn.exec_driver_sql("""
            CREATE TABLE ProductosFinancieros.SubProductoCondicion (
                IdCondicion int PRIMARY KEY, IdSubProducto int, MesesInactividad int,
                Estado varchar(12), VigenciaDesde date, VigenciaHasta date
            );
            INSERT ProductosFinancieros.SubProductoCondicion
            VALUES (1,2,3,'Vigente','2026-01-01',NULL);
            INSERT Cuentas.Cuenta VALUES
                (2,'Activa',1,2,20,'002','2026-01-01','2026-01-01','2026-01-01'),
                (3,'Activa',1,2,20,'002','2026-01-01','2026-11-15','2026-01-01'),
                (4,'Activa',1,2,20,'002','2026-01-01','2026-01-01','2026-01-01');
            INSERT Cuentas.CuentaEvento
                (IdCuenta,TipoEvento,EstadoAnterior,EstadoActual,FechaEvento)
            VALUES (4,'Reactivacion','Inactiva','Activa','2026-11-15');
        """)
        assert inactividad.inactivar_cuentas(conn, date(2026, 12, 1)).modificados == 1
        assert inactividad.inactivar_cuentas(conn, date(2026, 12, 1)).modificados == 0
        assert conn.exec_driver_sql(
            "SELECT IdCuenta,Estado FROM Cuentas.Cuenta WHERE IdCuenta BETWEEN 2 AND 4 ORDER BY IdCuenta"
        ).all() == [(2, "Inactiva"), (3, "Activa"), (4, "Activa")]
        assert conn.exec_driver_sql(
            "SELECT IdCuenta FROM Cuentas.CuentaEvento WHERE TipoEvento='Inactivacion'"
        ).all() == [(2,)]


def test_cierre_mensual_exige_cierres_diarios(motor_sql):
    """E4-07 (#385): usp_CerrarPeriodo y trg_PeriodoContable_Cierre (tests/sql/e407_*,
    las mismas definiciones que la migración cooperativa/202612031200)."""
    definiciones = Path(__file__).resolve().parents[1] / "sql"

    def cerrar(anio: int, mes: int) -> None:
        with motor_sql.begin() as conn:
            conn.exec_driver_sql(f"EXEC Contabilidad.usp_CerrarPeriodo {anio},{mes},42")

    def estados() -> list[tuple[int, int, str]]:
        with motor_sql.connect() as conn:
            return [
                tuple(fila)
                for fila in conn.exec_driver_sql(
                    "SELECT Anio, Mes, Estado FROM Contabilidad.PeriodoContable "
                    "ORDER BY Anio, Mes"
                ).all()
            ]

    with motor_sql.begin() as conn:
        conn.exec_driver_sql("CREATE SCHEMA Contabilidad")
        conn.exec_driver_sql("""
            CREATE TABLE Contabilidad.PeriodoContable (
                IdPeriodoContable int PRIMARY KEY, Anio smallint, Mes tinyint,
                Estado varchar(12), FechaCierre datetime2, CerradoPor int
            );
            CREATE TABLE Contabilidad.FechaContable (
                IdFechaContable int PRIMARY KEY, Fecha date, EsDiaContable bit
            );
            CREATE TABLE Contabilidad.CierreDiario (
                IdCierreDiario int IDENTITY PRIMARY KEY, IdFechaContable int,
                Estado varchar(10)
            );
            CREATE TABLE Contabilidad.AsientoContable (
                IdAsientoContable int PRIMARY KEY, FechaAsiento date,
                Estado varchar(32), TotalDebito decimal(18,2), TotalCredito decimal(18,2)
            );
            CREATE TABLE Contabilidad.MovimientosContables (
                IdAsientoContable int, TipoMovimiento varchar(12), Monto decimal(18,2)
            );
            INSERT Contabilidad.PeriodoContable VALUES
                (1,2026,11,'ABIERTO',NULL,NULL),
                (2,2026,12,'ABIERTO',NULL,NULL),
                (3,2027,1,'ABIERTO',NULL,NULL);
            INSERT Contabilidad.FechaContable VALUES
                (1,'2026-11-30',1), (2,'2026-12-01',1), (3,'2026-12-02',1),
                (4,'2026-12-05',0), (5,'2027-01-04',1);
            INSERT Contabilidad.AsientoContable VALUES (1,'2026-12-01','BORRADOR',0,0);
        """)
        for nombre in ("usp_CerrarPeriodo", "trg_PeriodoContable_Cierre"):
            sql = (definiciones / f"e407_{nombre}.sql").read_text(encoding="utf-8")
            conn.exec_driver_sql(sql)

    # Sin cierres diarios el mes no se cierra (antes sí: QA E6). Noviembre no bloquea:
    # es anterior al sistema (sin días cerrados, todos sus días lo son)
    with pytest.raises(DBAPIError, match="51505"):
        cerrar(2026, 12)
    # Un UPDATE directo tampoco pasa: el trigger repite las reglas. Revisa primero los
    # asientos (56002, diciembre tiene uno en BORRADOR) y después los días (56013,
    # noviembre no tiene asientos y su único día contable está sin cerrar)
    for mes, numero in ((12, "56002"), (11, "56013")):
        with pytest.raises(DBAPIError, match=numero), motor_sql.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE Contabilidad.PeriodoContable SET Estado='CERRADO', "
                "FechaCierre=SYSDATETIME(), CerradoPor=42 "
                f"WHERE Anio=2026 AND Mes={mes}"
            )

    with motor_sql.begin() as conn:
        conn.exec_driver_sql(
            "INSERT Contabilidad.CierreDiario (IdFechaContable, Estado) "
            "VALUES (2,'CERRADO'), (3,'CERRADO'), (5,'CERRADO')"
        )
    # Todos los días cerrados, pero queda un asiento en BORRADOR
    with pytest.raises(DBAPIError, match="51506"):
        cerrar(2026, 12)
    # Enero no se cierra antes que diciembre (que ya no es anterior al sistema)
    with pytest.raises(DBAPIError, match="51503"):
        cerrar(2027, 1)
    assert estados() == [
        (2026, 11, "ABIERTO"),
        (2026, 12, "ABIERTO"),
        (2027, 1, "ABIERTO"),
    ]

    with motor_sql.begin() as conn:
        conn.exec_driver_sql("DELETE Contabilidad.AsientoContable")
    cerrar(2026, 12)
    with pytest.raises(DBAPIError, match="51502"):
        cerrar(2026, 12)
    cerrar(2027, 1)
    assert estados() == [
        (2026, 11, "ABIERTO"),
        (2026, 12, "CERRADO"),
        (2027, 1, "CERRADO"),
    ]
    with motor_sql.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT CerradoPor FROM Contabilidad.PeriodoContable WHERE Mes = 12"
            ).scalar_one()
            == 42
        )

    with pytest.raises(DBAPIError, match="56001"), motor_sql.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE Contabilidad.PeriodoContable SET Estado='ABIERTO' WHERE Mes = 12"
        )


def test_autorizador_e7_aplica_retenciones_y_cupos_por_fecha_contable(
    motor_sql, monkeypatch
):
    # Sin las tablas de avisos: el aviso del movimiento se prueba en
    # test_eventos_avisos_sql.py
    monkeypatch.setattr(trx_eventos, "movimiento", lambda *_: None)
    with motor_sql.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql("CREATE DATABASE E6_Autorizador_QA")
    motor = create_engine(motor_sql.url.set(database="E6_Autorizador_QA"))
    carpetas = Path(__file__).resolve().parents[1]
    try:
        with motor.begin() as conn:
            assert (
                conn.exec_driver_sql("SELECT DB_NAME()").scalar_one()
                == "E6_Autorizador_QA"
            )
            for esquema in (
                "Cuentas",
                "Clientes",
                "Contabilidad",
                "Canal",
                "ProductosFinancieros",
                "Transacciones",
                "Parametros",
            ):
                conn.exec_driver_sql(f"CREATE SCHEMA [{esquema}]")
            for nombre in (
                "autorizador_semilla",
                "fn_CupoVigenteFecha",
                "fn_CalcularComision",
                "usp_AutorizarOperacion",
                "usp_AplicarMovimientoCuenta",
            ):
                ruta = carpetas / "sql" / f"e6_qa_{nombre}.sql"
                conn.exec_driver_sql(ruta.read_text(encoding="utf-8"))

        with motor.begin() as conn:

            def codigo(cuenta, monto, fecha=1, tipo="Retiro"):
                resultado = autorizar_operacion(
                    conn,
                    cuenta,
                    4,
                    tipo,
                    Decimal(monto),
                    fecha_hora=datetime(2026, 11, 30, 21),
                    capas=CapasAutorizacion(fecha, True, id_agencia_limite="002"),
                )
                return resultado["CodigoRespuesta"], resultado["CapaLimite"]

            assert conn.exec_driver_sql(
                "SELECT Naturaleza, Estado FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Retiro'"
            ).one() == ("D", "A")
            assert conn.exec_driver_sql(
                "SELECT Saldo, SaldoRetenido FROM Cuentas.Cuenta WHERE IdCuenta=1"
            ).one() == (Decimal(100), Decimal(60))
            assert codigo(1, 50) == ("51", None)
            assert codigo(1, 40) == ("00", None)
            assert codigo(3, 20) == ("05", None)
            assert codigo(3, 20, tipo="Deposito") == ("00", None)
            assert codigo(2, 81) == ("61", "INSTITUCION")
            assert codigo(2, 71, fecha=2) == ("61", "CUENTA")
            assert codigo(2, 41) == ("61", "CUENTA")
            assert codigo(2, 41, fecha=2) == ("00", None)
            conn.exec_driver_sql(
                "UPDATE ProductosFinancieros.ProductoCanalCupo SET MontoMaxTransaccion=30"
            )
            assert codigo(2, 31, fecha=2)[0] == "61"
            assert conn.exec_driver_sql(
                "SELECT MontoMaxTransaccion FROM Canal.CanalCupoClienteCustom WHERE IdCuenta=2"
            ).scalar_one() == Decimal(70)

        with motor.connect() as conn:
            with conn.begin() as transaccion:
                aplicar_movimiento_cuenta(conn, 10, 1, "D", None, Decimal(30), 1)
                assert conn.exec_driver_sql(
                    "SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=1"
                ).scalar_one() == Decimal(70)
                transaccion.rollback()
            assert (
                conn.exec_driver_sql(
                    "SELECT COUNT(*) FROM Cuentas.MovimientoTransaccion"
                ).scalar_one()
                == 0
            )

        inicio = Event()

        def segundo_debito():
            with motor.begin() as conn:
                conn.exec_driver_sql("SET LOCK_TIMEOUT 10000")
                inicio.set()
                with pytest.raises(DBAPIError, match="52203"):
                    aplicar_movimiento_cuenta(conn, 12, 1, "D", None, Decimal(30), 1)
                conn.rollback()

        with ThreadPoolExecutor(max_workers=1) as ejecutor:
            with motor.begin() as conn:
                aplicar_movimiento_cuenta(conn, 11, 1, "D", None, Decimal(30), 1)
                futuro = ejecutor.submit(segundo_debito)
                assert inicio.wait(5)
                assert not futuro.done()
            futuro.result(timeout=12)

        with motor.connect() as conn:
            assert conn.exec_driver_sql(
                "SELECT Saldo, SaldoRetenido FROM Cuentas.Cuenta WHERE IdCuenta=1"
            ).one() == (Decimal(70), Decimal(60))
            assert conn.exec_driver_sql(
                "SELECT IdTransaccion, SaldoAnterior, SaldoPosterior FROM Cuentas.MovimientoTransaccion"
            ).all() == [(11, Decimal(100), Decimal(70))]
    finally:
        motor.dispose()
