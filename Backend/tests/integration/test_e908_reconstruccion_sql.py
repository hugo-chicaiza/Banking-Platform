"""Reconstrucción de cartera legada en el SQL Server desechable de CI."""

import os
import re
from collections.abc import Iterator
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pyodbc
import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") != "true"
    or not os.environ.get("E906_SQL_CI_PORT"),
    reason="Requiere el contenedor SQL Server temporal del workflow",
)

_BACKEND = Path(__file__).resolve().parents[2]
_MIGRACIONES = _BACKEND / "migrations" / "cooperativa"
_DIAGNOSTICOS = _BACKEND / "scripts" / "sql" / "e908"
_RECONSTRUIR = "202612031740_e908_reconstruccion_historica"
_VINCULAR = "202612071000_e908_historico_vinculos"

_LEGADO = """
CREATE TABLE Clientes.Cliente (IdCliente int PRIMARY KEY);
CREATE TABLE ProductosFinancieros.SubProducto (IdSubProducto int PRIMARY KEY);
CREATE TABLE Organizacion.Agencia (IdAgencia char(3) PRIMARY KEY);
CREATE TABLE Cuentas.Cuenta (IdCuenta int PRIMARY KEY, IdCliente int NOT NULL, Saldo decimal(18,2));
CREATE TABLE Cuentas.Retencion (IdRetencion bigint PRIMARY KEY);
CREATE TABLE Credito.CreditoSolicitud (
    IdSolicitud bigint PRIMARY KEY, IdCliente int NOT NULL, IdSubProducto int NOT NULL,
    IdAgencia char(3) NOT NULL, Estado varchar(20) NOT NULL
);
CREATE TABLE Credito.CreditoDesembolso (
    IdDesembolso bigint PRIMARY KEY, IdSolicitud bigint NOT NULL, IdCuentaDesembolso int NOT NULL,
    MontoDesembolsado decimal(18,2) NOT NULL, TasaNominalAnual decimal(6,4) NOT NULL,
    FechaDesembolso date NOT NULL, DesembolsadoPor int NOT NULL, Estado varchar(20) NOT NULL,
    IdTransaccionDesembolso bigint
);
CREATE TABLE Credito.CreditoCuota (
    IdCuota bigint IDENTITY PRIMARY KEY, IdSolicitud bigint NOT NULL, Numero int NOT NULL,
    CapitalOriginal decimal(18,2) NOT NULL, CapitalAbonado decimal(18,2) NOT NULL,
    Estado varchar(15) NOT NULL
);
CREATE TABLE Contabilidad.CuentasContables (IdCuentaContable int PRIMARY KEY, CodigoCuenta varchar(20));
CREATE TABLE Contabilidad.AsientoContable (
    IdAsientoContable int PRIMARY KEY, IdTransaccion bigint, Estado varchar(20),
    IdAsientoReversion int, TotalDebito decimal(18,2), TotalCredito decimal(18,2)
);
CREATE TABLE Contabilidad.MovimientosContables (
    IdMovimientoContable bigint IDENTITY PRIMARY KEY, IdTransaccion bigint,
    IdAsientoContable int, IdCuentaContable int, TipoMovimiento varchar(10), Monto decimal(18,2)
);

INSERT Clientes.Cliente VALUES (1);
INSERT ProductosFinancieros.SubProducto VALUES (1);
INSERT Organizacion.Agencia VALUES ('001');
INSERT Cuentas.Cuenta VALUES (1, 1, 400);
INSERT Credito.CreditoSolicitud VALUES
    (1,1,1,'001','DESEMBOLSADA'), (2,1,1,'001','DESEMBOLSADA'),
    (3,1,1,'001','DESEMBOLSADA'), (4,1,1,'001','DESEMBOLSADA');
INSERT Credito.CreditoDesembolso
SELECT IdSolicitud, IdSolicitud, 1, 100, 0.12, '20261201', 2, 'DESEMBOLSADO', 100+IdSolicitud
FROM Credito.CreditoSolicitud;
INSERT Credito.CreditoCuota (IdSolicitud,Numero,CapitalOriginal,CapitalAbonado,Estado) VALUES
    (1,1,100,0,'PENDIENTE'), (2,1,100,20,'VENCIDA'), (3,1,100,100,'PAGADA'),
    (4,1,40,40,'PAGADA'), (4,2,60,0,'PENDIENTE');
INSERT Contabilidad.CuentasContables VALUES (1, '140201'), (2, '210101');
INSERT Contabilidad.AsientoContable
SELECT IdDesembolso, IdTransaccionDesembolso, 'CONTABILIZADO', NULL, 100, 100
FROM Credito.CreditoDesembolso;
INSERT Contabilidad.MovimientosContables
    (IdTransaccion,IdAsientoContable,IdCuentaContable,TipoMovimiento,Monto)
SELECT IdTransaccion, IdAsientoContable, linea.Cuenta, linea.Tipo, 100
FROM Contabilidad.AsientoContable
CROSS JOIN (VALUES (1,'DEBITO'), (2,'CREDITO')) AS linea(Cuenta, Tipo);
"""


def _conectar(base: str) -> pyodbc.Connection:
    puerto = int(os.environ["E906_SQL_CI_PORT"])
    clave = os.environ["E906_SQL_CI_PASSWORD"]
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER=127.0.0.1,{puerto};DATABASE={base};UID=sa;PWD={clave};"
        "Encrypt=yes;TrustServerCertificate=yes",
        autocommit=True,
        timeout=5,
    )


def _resultados(conn: pyodbc.Connection, sql: str) -> list[list[dict]]:
    tablas = []
    with closing(conn.cursor()) as cursor:
        cursor.execute(sql)
        while True:
            if cursor.description:
                columnas = [columna[0] for columna in cursor.description]
                tablas.append(
                    [
                        dict(zip(columnas, fila, strict=True))
                        for fila in cursor.fetchall()
                    ]
                )
            if not cursor.nextset():
                return tablas


def _aplicar(conn: pyodbc.Connection, migracion: str) -> list[list[dict]]:
    script = (_MIGRACIONES / f"{migracion}.up.sql").read_text(encoding="utf-8-sig")
    resultados = []
    for lote in re.split(r"^\s*GO\s*$", script, flags=re.MULTILINE | re.IGNORECASE):
        if lote.strip():
            resultados.extend(_resultados(conn, lote))
    return resultados


@pytest.fixture
def legado() -> Iterator[pyodbc.Connection]:
    # El bloque de vínculos exige este nombre. El servidor de CI es desechable.
    with closing(_conectar("master")) as admin:
        admin.execute(
            "CREATE DATABASE CooperativaDB COLLATE SQL_Latin1_General_CP1_CI_AS"
        )
        try:
            with closing(_conectar("CooperativaDB")) as conn:
                for esquema in (
                    "Clientes",
                    "ProductosFinancieros",
                    "Organizacion",
                    "Cuentas",
                    "Credito",
                    "Contabilidad",
                ):
                    conn.execute(f"CREATE SCHEMA {esquema}")
                conn.execute(
                    "EXEC sys.sp_set_session_context "
                    "@key=N'migration_database', @value=N'CooperativaDB'"
                )
                _resultados(conn, _LEGADO)
                _aplicar(conn, "202612031700_e908_credito")
                yield conn
        finally:
            admin.execute(
                "ALTER DATABASE CooperativaDB SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute("DROP DATABASE CooperativaDB")


def _mayor_y_saldo(conn: pyodbc.Connection) -> list[list[dict]]:
    return _resultados(
        conn,
        """
        SELECT * FROM Contabilidad.AsientoContable ORDER BY IdAsientoContable;
        SELECT * FROM Contabilidad.MovimientosContables ORDER BY IdMovimientoContable;
        SELECT IdCuenta, Saldo FROM Cuentas.Cuenta ORDER BY IdCuenta;
        """,
    )


def test_reconstruye_y_concilia_cuatro_creditos(legado):
    mayor = _mayor_y_saldo(legado)
    assert _aplicar(legado, _RECONSTRUIR)[0] == [
        {"CreditosReconstruidos": 4, "CapitalPendiente": Decimal("240.00")}
    ]
    assert _aplicar(legado, _VINCULAR)[0] == [
        {
            "DesembolsosActualizados": 4,
            "CuotasActualizadas": 5,
            "VinculosVerificados": True,
        }
    ]
    creditos, eventos = _resultados(
        legado,
        """
        SELECT Estado, CapitalPendiente FROM Credito.Credito ORDER BY IdSolicitud;
        SELECT COUNT(*) AS Total FROM Credito.CreditoEvento WHERE TipoEvento='Migracion';
        """,
    )
    assert [(fila["Estado"], fila["CapitalPendiente"]) for fila in creditos] == [
        ("Vigente", Decimal("100.00")),
        ("Vencido", Decimal("80.00")),
        ("Cancelado", Decimal("0.00")),
        ("Vigente", Decimal("60.00")),
    ]
    assert eventos == [{"Total": 4}]
    _, fks, desembolsos, sin_desembolso, duplicados, huerfanas = _resultados(
        legado,
        (_DIAGNOSTICOS / "diagnosticar_historico_vinculos.sql").read_text(
            encoding="utf-8-sig"
        ),
    )
    assert len(fks) == 2
    assert all(not fila["is_disabled"] and not fila["is_not_trusted"] for fila in fks)
    assert len(desembolsos) == 4
    assert all(
        fila["EstadoVinculoDesembolso"] == "DESEMBOLSO_VINCULADO"
        for fila in desembolsos
    )
    assert sin_desembolso == duplicados == huerfanas == []
    resumen, cuotas, cuentas = _resultados(
        legado,
        (_DIAGNOSTICOS / "conciliar_auxiliares_historicos.sql").read_text(
            encoding="utf-8-sig"
        ),
    )
    assert len(resumen) == len(cuentas) == 4
    assert cuotas == []
    for fila in resumen:
        assert fila["PrincipalNetoContabilizado"] == fila["MontoDesembolsado"]
        assert fila["AsientosContabilizados"] == 1
        assert not fila["AsientoNoLocalizado"]
        assert not fila["PrincipalMayorNoCuadra"]
    assert _aplicar(legado, _RECONSTRUIR)[0][0]["CreditosReconstruidos"] == 0
    assert _aplicar(legado, _VINCULAR)[0] == [
        {
            "DesembolsosActualizados": 0,
            "CuotasActualizadas": 0,
            "VinculosVerificados": True,
        }
    ]
    assert _mayor_y_saldo(legado) == mayor


def test_vinculacion_aborta_sin_cambios_si_hay_dos_desembolsos(legado):
    _aplicar(legado, _RECONSTRUIR)
    legado.execute(
        """
        INSERT Credito.CreditoDesembolso (
            IdDesembolso,IdSolicitud,IdCuentaDesembolso,MontoDesembolsado,
            TasaNominalAnual,FechaDesembolso,DesembolsadoPor,Estado,IdTransaccionDesembolso
        )
        SELECT 5, IdSolicitud, IdCuentaDesembolso, MontoDesembolsado,
               TasaNominalAnual, FechaDesembolso, DesembolsadoPor, Estado, 105
        FROM Credito.CreditoDesembolso WHERE IdDesembolso=1
        """
    )
    mayor = _mayor_y_saldo(legado)
    with pytest.raises(pyodbc.Error, match="57726"):
        _aplicar(legado, _VINCULAR)
    assert _resultados(
        legado,
        """
        SELECT COUNT(IdCredito) AS Vinculos FROM Credito.CreditoDesembolso;
        SELECT COUNT(IdCredito) AS Vinculos FROM Credito.CreditoCuota;
        SELECT @@TRANCOUNT AS Transacciones;
        """,
    ) == [[{"Vinculos": 0}], [{"Vinculos": 0}], [{"Transacciones": 0}]]
    assert _mayor_y_saldo(legado) == mayor
