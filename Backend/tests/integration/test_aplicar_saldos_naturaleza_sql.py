"""#628 · usp_E401_AplicarSaldos con el signo de cada cuenta, en SQL Server real.

Crea una base desechable con las dos tablas que usa el procedimiento y un plan de cuentas
pequeño con cuentas de naturaleza distinta a la de su superior (como en el plan de la
SEPS). Instala la versión de 20261117_e401_versiones.sql, guarda una copia como
usp_E401_AplicarSaldos_Anterior y aplica la migración 202612031320. Cada caso contabiliza
dentro de una transacción, lee los saldos y revierte: todos parten de Saldo 0.

Corre en el workflow "SQL aislado E6" (SQL Server temporal) o en local con
E628_SQL_LOCAL=1 (instancia por defecto, autenticación de Windows).
"""

import os
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import pyodbc
import pytest

from app.core.migraciones.archivos import lotes
from app.modules.contabilidad.verificacion_saldos import _COMPARAR

_EN_CI = os.getenv("GITHUB_ACTIONS") == "true" and bool(os.getenv("E6_SQL_CI_PORT"))
pytestmark = pytest.mark.skipif(
    not _EN_CI and os.getenv("E628_SQL_LOCAL") != "1",
    reason="Requiere SQL Server temporal del workflow E6 o E628_SQL_LOCAL=1",
)

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_ORIGINAL = _MIGRACIONES / "20261117_e401_versiones.sql"
_BASE = (
    _MIGRACIONES / "cooperativa" / "202612031320_contabilidad_aplicar_saldos_naturaleza"
)
_UP = _BASE.with_name(_BASE.name + ".up.sql")
_DOWN = _BASE.with_name(_BASE.name + ".down.sql")
_PROCEDIMIENTO = "Contabilidad.usp_E401_AplicarSaldos"

_NUEVO = "EXEC Contabilidad.usp_E401_AplicarSaldos @IdAsiento = ?"
_ANTERIOR = "EXEC Contabilidad.usp_E401_AplicarSaldos_Anterior @IdAsiento = ?"

# Código, naturaleza y superior. Las marcadas con * difieren de su superior.
_PLAN = [
    ("1", "DEUDORA", None),
    ("11", "DEUDORA", "1"),
    ("1101", "DEUDORA", "11"),
    ("110105", "DEUDORA", "1101"),
    ("14", "DEUDORA", "1"),
    ("1404", "DEUDORA", "14"),
    ("140405", "DEUDORA", "1404"),
    ("1499", "ACREEDORA", "14"),  # *
    ("149905", "ACREEDORA", "1499"),
    ("2", "ACREEDORA", None),
    ("21", "ACREEDORA", "2"),
    ("2101", "ACREEDORA", "21"),
    ("210135", "ACREEDORA", "2101"),
    ("3", "ACREEDORA", None),
    ("36", "ACREEDORA", "3"),
    ("3601", "ACREEDORA", "36"),
    ("360101", "ACREEDORA", "3601"),
    ("3602", "DEUDORA", "36"),  # *
    ("360201", "DEUDORA", "3602"),
    ("5", "DEUDORA", None),
    ("54", "DEUDORA", "5"),
    ("5401", "DEUDORA", "54"),
    ("7", "DEUDORA", None),
    ("73", "DEUDORA", "7"),
    ("7304", "DEUDORA", "73"),
    ("74", "ACREEDORA", "7"),  # *
    ("7404", "ACREEDORA", "74"),
    ("740405", "ACREEDORA", "7404"),
]

Linea = tuple[str, str, str]  # (cuenta, DEBITO|CREDITO, monto)


def _odbc(base: str) -> str:
    if _EN_CI:
        servidor = f"SERVER=127.0.0.1,{os.environ['E6_SQL_CI_PORT']};UID=sa;"
        clave = f"PWD={{{os.environ['E6_SQL_CI_PASSWORD']}}};"
    else:
        servidor, clave = "SERVER=localhost;", "Trusted_Connection=yes;"
    return (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        + servidor
        + clave
        + f"DATABASE={base};Encrypt=yes;TrustServerCertificate=yes;"
    )


def _master() -> pyodbc.Connection:
    fin = monotonic() + 80
    while True:
        try:
            return pyodbc.connect(_odbc("master"), autocommit=True, timeout=3)
        except pyodbc.OperationalError:
            if monotonic() >= fin:
                raise
            sleep(2)


def _aplicar_migracion(conn: pyodbc.Connection, ruta: Path) -> None:
    (lote,) = lotes(ruta.read_text(encoding="utf-8"))
    conn.execute(lote)


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    nombre = f"Prueba628_{uuid4().hex[:8]}"
    with _master() as master:
        master.execute(f"CREATE DATABASE [{nombre}]")
    try:
        with pyodbc.connect(_odbc(nombre), autocommit=True) as conn:
            conn.execute("CREATE SCHEMA Contabilidad")
            conn.execute("""
                CREATE TABLE Contabilidad.CuentasContables (
                    IdCuentaContable int IDENTITY PRIMARY KEY,
                    CodigoCuenta varchar(20) NOT NULL UNIQUE,
                    Naturaleza varchar(10) NOT NULL,
                    IdCuentaSuperior int NULL
                        REFERENCES Contabilidad.CuentasContables (IdCuentaContable),
                    Saldo decimal(18,2) NOT NULL DEFAULT 0,
                    FechaModificacion datetime2 NULL
                );
                ALTER TABLE Contabilidad.CuentasContables
                    ADD Estado bit NOT NULL DEFAULT 1;
                CREATE TABLE Contabilidad.AsientoContable (
                    IdAsientoContable int PRIMARY KEY,
                    Estado varchar(20) NOT NULL
                );
                CREATE TABLE Contabilidad.MovimientosContables (
                    IdMovimientoContable int IDENTITY PRIMARY KEY,
                    IdAsientoContable int NOT NULL,
                    IdCuentaContable int NOT NULL
                        REFERENCES Contabilidad.CuentasContables (IdCuentaContable),
                    TipoMovimiento varchar(10) NOT NULL,
                    Monto decimal(18,2) NOT NULL
                );
            """)
            for codigo, naturaleza, superior in _PLAN:
                conn.execute(
                    "INSERT Contabilidad.CuentasContables "
                    "(CodigoCuenta, Naturaleza, IdCuentaSuperior) "
                    "SELECT ?, ?, (SELECT IdCuentaContable "
                    "FROM Contabilidad.CuentasContables WHERE CodigoCuenta = ?)",
                    codigo,
                    naturaleza,
                    superior,
                )
            # La versión vigente (E4-01) y una copia para comparar
            original = next(
                lote
                for lote in lotes(_ORIGINAL.read_text(encoding="utf-8"))
                if lote.startswith(f"CREATE OR ALTER PROCEDURE {_PROCEDIMIENTO}")
            )
            conn.execute(original)
            conn.execute(
                original.replace(_PROCEDIMIENTO, f"{_PROCEDIMIENTO}_Anterior", 1)
            )
            conn.execute(
                "EXEC sys.sp_set_session_context N'migration_database', ?", nombre
            )
            _aplicar_migracion(conn, _UP)
        yield nombre
    finally:
        with _master() as master:
            master.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{nombre}]"
            )


@pytest.fixture
def conn(base: str) -> Iterator[pyodbc.Connection]:
    with pyodbc.connect(_odbc(base), autocommit=True) as conexion:
        yield conexion


def _contabilizar(
    conn: pyodbc.Connection,
    asientos: list[list[Linea]],
    procedimiento: str = _NUEVO,
    antes: str | None = None,
) -> dict[str, Decimal]:
    """Contabiliza los asientos en una transacción, devuelve los saldos distintos de 0 y
    revierte (los saldos vuelven a 0 para el caso siguiente)."""
    conn.execute("BEGIN TRANSACTION")
    try:
        if antes:
            conn.execute(antes)
        for id_asiento, lineas in enumerate(asientos, start=1):
            for cuenta, tipo, monto in lineas:
                conn.execute(
                    "INSERT Contabilidad.MovimientosContables "
                    "(IdAsientoContable, IdCuentaContable, TipoMovimiento, Monto) "
                    "SELECT ?, IdCuentaContable, ?, ? "
                    "FROM Contabilidad.CuentasContables WHERE CodigoCuenta = ?",
                    id_asiento,
                    tipo,
                    Decimal(monto),
                    cuenta,
                )
            conn.execute(procedimiento, id_asiento)
        filas = conn.execute(
            "SELECT CodigoCuenta, Saldo FROM Contabilidad.CuentasContables "
            "WHERE Saldo <> 0"
        ).fetchall()
        return {str(cuenta): Decimal(saldo) for cuenta, saldo in filas}
    finally:
        conn.execute("IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION")


def _d(saldos: dict[str, str]) -> dict[str, Decimal]:
    return {cuenta: Decimal(valor) for cuenta, valor in saldos.items()}


def test_provision_bajo_1499_resta_en_cartera_y_activo(conn):
    # Provisión de 100: gasto (5401) contra la provisión acreedora 149905
    saldos = _contabilizar(
        conn, [[("5401", "DEBITO", "100"), ("149905", "CREDITO", "100")]]
    )

    assert saldos == _d(
        {
            "149905": "100",
            "1499": "100",
            "14": "-100",
            "1": "-100",
            "5401": "100",
            "54": "100",
            "5": "100",
        }
    )


def test_perdida_en_3602_resta_en_resultados_y_patrimonio(conn):
    # Pérdida de 100 en 3602 (deudora bajo 36 acreedora), pagada con caja (110105)
    saldos = _contabilizar(
        conn, [[("360201", "DEBITO", "100"), ("110105", "CREDITO", "100")]]
    )

    assert saldos == _d(
        {
            "360201": "100",
            "3602": "100",
            "36": "-100",
            "3": "-100",
            "110105": "-100",
            "1101": "-100",
            "11": "-100",
            "1": "-100",
        }
    )


def test_cuentas_de_orden_dejan_igual_la_cuenta_7(conn):
    # Ajuste de no cubiertos de E4-09: débito 7304, crédito 740405 (bajo 74 acreedora)
    asiento = [[("7304", "DEBITO", "50"), ("740405", "CREDITO", "50")]]

    saldos = _contabilizar(conn, asiento)

    assert saldos == _d(
        {"7304": "50", "73": "50", "740405": "50", "7404": "50", "74": "50"}
    )
    assert "7" not in saldos
    # La versión anterior le sumaba dos veces el monto (el error del #628)
    assert _contabilizar(conn, asiento, _ANTERIOR)["7"] == 100


def test_un_asiento_y_su_reverso_dejan_todo_como_estaba(conn):
    asiento = [
        ("5401", "DEBITO", "100.00"),
        ("360201", "DEBITO", "35.55"),
        ("7304", "DEBITO", "12.34"),
        ("149905", "CREDITO", "100.00"),
        ("110105", "CREDITO", "35.55"),
        ("740405", "CREDITO", "12.34"),
    ]
    reverso = [
        (cuenta, "CREDITO" if tipo == "DEBITO" else "DEBITO", monto)
        for cuenta, tipo, monto in asiento
    ]

    assert _contabilizar(conn, [asiento])  # el asiento solo sí mueve saldos
    assert _contabilizar(conn, [asiento, reverso]) == {}


def test_misma_naturaleza_da_lo_mismo_que_la_version_anterior(conn):
    # Solo cuentas cuya cadena de superiores tiene una sola naturaleza
    asientos = [
        [("110105", "DEBITO", "300.00"), ("210135", "CREDITO", "300.00")],
        [("5401", "DEBITO", "20.10"), ("110105", "CREDITO", "20.10")],
        [("140405", "DEBITO", "1000.00"), ("110105", "CREDITO", "1000.00")],
        [
            ("110105", "DEBITO", "75.25"),
            ("140405", "CREDITO", "70.00"),
            ("360101", "CREDITO", "5.25"),
        ],
        # La misma cuenta dos veces y a ambos lados en un asiento
        [
            ("210135", "DEBITO", "40.00"),
            ("210135", "DEBITO", "2.50"),
            ("210135", "CREDITO", "10.00"),
            ("110105", "CREDITO", "32.50"),
        ],
        [("5401", "DEBITO", "0.01"), ("360101", "CREDITO", "0.01")],
    ]

    nuevo = _contabilizar(conn, asientos)
    anterior = _contabilizar(conn, asientos, _ANTERIOR)

    assert nuevo == anterior
    assert len(nuevo) == 18  # todas las cuentas de esas cadenas, ninguna en 0


def test_naturaleza_desconocida_se_detiene_sin_tocar_saldos(conn):
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute(
            "UPDATE Contabilidad.CuentasContables SET Naturaleza = 'OTRA' "
            "WHERE CodigoCuenta = '14'"
        )
        for cuenta, tipo in (("5401", "DEBITO"), ("149905", "CREDITO")):
            conn.execute(
                "INSERT Contabilidad.MovimientosContables "
                "(IdAsientoContable, IdCuentaContable, TipoMovimiento, Monto) "
                "SELECT 1, IdCuentaContable, ?, 100 "
                "FROM Contabilidad.CuentasContables WHERE CodigoCuenta = ?",
                tipo,
                cuenta,
            )
        with pytest.raises(pyodbc.Error, match="56107|DEUDORA ni ACREEDORA"):
            conn.execute(_NUEVO, 1)
        # Sin XACT_ABORT la transacción sigue abierta: ningún saldo cambió
        assert conn.execute("SELECT @@TRANCOUNT").fetchval() == 1
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM Contabilidad.CuentasContables WHERE Saldo <> 0"
            ).fetchval()
            == 0
        )
    finally:
        conn.execute("IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION")


def test_reversion_y_reaplicacion(base, conn):
    asiento = [[("7304", "DEBITO", "50"), ("740405", "CREDITO", "50")]]
    conn.execute("EXEC sys.sp_set_session_context N'migration_database', ?", base)
    try:
        _aplicar_migracion(conn, _DOWN)
        assert _contabilizar(conn, asiento)["7"] == 100
        _aplicar_migracion(conn, _DOWN)  # idempotente
    finally:
        _aplicar_migracion(conn, _UP)
    _aplicar_migracion(conn, _UP)  # idempotente

    assert "7" not in _contabilizar(conn, asiento)


def test_la_verificacion_nocturna_usa_la_misma_regla(conn):
    """#386: lo que guarda el procedimiento coincide con lo que recalcula la tarea, y un
    saldo alterado o un asiento sin contabilizar se distinguen."""

    def distintas() -> dict[str, tuple[Decimal, Decimal]]:
        return {
            codigo: (guardado, lineas)
            for _, codigo, _, guardado, lineas in conn.execute(_COMPARAR.text)
            if guardado != lineas
        }

    asientos = {
        1: ("CONTABILIZADO", [("5401", "DEBITO"), ("149905", "CREDITO")]),
        2: ("REVERSADO", [("360201", "DEBITO"), ("110105", "CREDITO")]),
        3: ("PENDIENTE", [("7304", "DEBITO"), ("740405", "CREDITO")]),
    }
    conn.execute("BEGIN TRANSACTION")
    try:
        for id_asiento, (estado, lineas) in asientos.items():
            conn.execute(
                "INSERT Contabilidad.AsientoContable VALUES (?, ?)", id_asiento, estado
            )
            for cuenta, tipo in lineas:
                conn.execute(
                    "INSERT Contabilidad.MovimientosContables "
                    "(IdAsientoContable, IdCuentaContable, TipoMovimiento, Monto) "
                    "SELECT ?, IdCuentaContable, ?, 100 "
                    "FROM Contabilidad.CuentasContables WHERE CodigoCuenta = ?",
                    id_asiento,
                    tipo,
                    cuenta,
                )
            if estado != "PENDIENTE":
                conn.execute(_NUEVO, id_asiento)
        assert distintas() == {}

        conn.execute(
            "UPDATE Contabilidad.CuentasContables SET Saldo = Saldo + 7 "
            "WHERE CodigoCuenta = '14'"
        )
        assert distintas() == {"14": (Decimal("-93.00"), Decimal("-100.00"))}
    finally:
        conn.execute("IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION")
