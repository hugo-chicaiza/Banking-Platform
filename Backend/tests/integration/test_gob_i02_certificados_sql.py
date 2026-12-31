"""GOB-I02 · Migraciones, aislamiento y numeración simultánea en SQL Server real.

Crea una base desechable con las tablas ajenas mínimas. Corre en el workflow "SQL aislado E6" o
en local con GOB_SQL_LOCAL=1 (instancia por defecto, autenticación de Windows).
"""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep
from uuid import uuid4

import pytest
from sqlalchemy import URL, Connection, Engine, create_engine, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.core.database import entidad
from app.modules.cuentas import certificados_libro as libro
from app.modules.verificacion import codigos
from scripts import generar_aislamiento as rls

_EN_CI = os.getenv("GITHUB_ACTIONS") == "true" and bool(os.getenv("E6_SQL_CI_PORT"))
pytestmark = pytest.mark.skipif(
    not _EN_CI and os.getenv("GOB_SQL_LOCAL") != "1",
    reason="Requiere SQL Server temporal del workflow E6 o GOB_SQL_LOCAL=1",
)

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations/cooperativa"
_OFICIALES = "202612281750_par_i02_ediciones_oficiales"
_LIBRO = "202612301200_gob_i02_certificados"
_CAPITAL = "202612301201_gob_i02_capital_valores"
HOY = date(2026, 12, 29)

_AJENAS = """
    CREATE TABLE Clientes.Cliente(
        IdCliente int NOT NULL, IdEntidad smallint NOT NULL, Identificacion varchar(20),
        Nombres varchar(50), Apellidos varchar(50), RazonSocial varchar(50),
        PRIMARY KEY(IdCliente, IdEntidad));
    INSERT Clientes.Cliente VALUES (100, 1, '0000000001', 'Uno', 'Prueba', NULL),
                                   (100, 2, '0000000002', 'Dos', 'Prueba', NULL);
    CREATE TABLE Cuentas.Cuenta(
        IdCuenta int NOT NULL, IdEntidad smallint NOT NULL, PRIMARY KEY(IdCuenta, IdEntidad));
    INSERT Cuentas.Cuenta VALUES (501, 1), (501, 2);
    CREATE TABLE Transacciones.Transaccion(
        IdTransaccion bigint NOT NULL, IdEntidad smallint NOT NULL,
        PRIMARY KEY(IdTransaccion, IdEntidad));
    INSERT Transacciones.Transaccion
    SELECT t.n, e.n FROM (SELECT TOP (200) ROW_NUMBER() OVER (ORDER BY object_id) AS n
                          FROM sys.all_objects) AS t CROSS JOIN (VALUES (1), (2)) AS e(n);
    CREATE TABLE Seguridad.AprobacionAplicada(IdEntidad smallint NOT NULL);
    CREATE TABLE Catalogo.Base(IdEntidad smallint NOT NULL);
    CREATE TABLE Parametros.Parametro(
        IdParametro int IDENTITY PRIMARY KEY,
        Clave varchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL UNIQUE,
        Modulo varchar(30) NOT NULL, Descripcion nvarchar(250) NOT NULL,
        TipoDato varchar(10) NOT NULL, Unidad varchar(20), ValorMinimo decimal(18,4),
        ValorMaximo decimal(18,4), EsSensible bit NOT NULL);
    INSERT Parametros.Parametro VALUES
        ('CTA_APORTE_TOPE_PORCENTAJE', 'Cuentas', N'Tope', 'Decimal', 'porcentaje', 0, 100, 1);
    CREATE TABLE Parametros.ParametroValor(
        IdParametroValor int IDENTITY PRIMARY KEY, IdEntidad smallint NOT NULL,
        IdParametro int NOT NULL, IdAgencia char(3), Valor nvarchar(500) NOT NULL,
        VigenciaDesde date NOT NULL, VigenciaHasta date, CreadoPor int, IdSolicitud bigint,
        Estado char(1) NOT NULL DEFAULT 'A');
"""


def _motor(base: str) -> Engine:
    consulta = {
        "driver": "ODBC Driver 18 for SQL Server",
        "TrustServerCertificate": "yes",
    }
    if _EN_CI:
        url = URL.create(
            "mssql+pyodbc",
            username="sa",
            password=os.environ["E6_SQL_CI_PASSWORD"],
            host="127.0.0.1",
            port=int(os.environ["E6_SQL_CI_PORT"]),
            database=base,
            query=consulta,
        )
    else:
        url = URL.create("mssql+pyodbc", host=".", database=base, query=consulta)
    return create_engine(url, poolclass=NullPool)


@contextmanager
def _admin() -> Iterator[Connection]:
    motor = _motor("master").execution_options(isolation_level="AUTOCOMMIT")
    fin = monotonic() + 80
    while True:
        try:
            conn = motor.connect()
            break
        except DBAPIError:
            if monotonic() >= fin:
                raise
            sleep(2)
    with conn:
        yield conn


def _confirmar_base(conn: Connection) -> None:
    conn.exec_driver_sql(
        "DECLARE @db sysname = DB_NAME(); "
        "EXEC sys.sp_set_session_context N'migration_database', @db;"
    )


def _migrar(motor: Engine, nombre: str, paso: str) -> None:
    sql = (_MIGRACIONES / f"{nombre}.{paso}.sql").read_text(encoding="utf-8")
    with motor.connect() as conn:
        _confirmar_base(conn)
        conn.exec_driver_sql(sql)
        conn.commit()


@pytest.fixture(scope="module")
def motor() -> Iterator[Engine]:
    base = "LabGOB_" + uuid4().hex
    with entidad.en_entidad(entidad.Entidad(1)), _admin() as admin:
        admin.exec_driver_sql(f"CREATE DATABASE [{base}]")
        try:
            motor = _motor(base)
            entidad.instalar_contexto(motor)
            with motor.begin() as conn:
                for esquema in (
                    "Catalogo",
                    "Clientes",
                    "Cuentas",
                    "Parametros",
                    "Seguridad",
                    "Transacciones",
                ):
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql(_AJENAS)
                _confirmar_base(conn)
                conn.exec_driver_sql(rls._base()["00_base.up.sql"])
                for esquema, tabla in (
                    ("Catalogo", "Base"),
                    ("Cuentas", "Cuenta"),
                    ("Seguridad", "AprobacionAplicada"),
                ):
                    conn.exec_driver_sql(
                        f"CREATE SECURITY POLICY Aislamiento.Entidad_{esquema} "
                        f"ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON {esquema}.{tabla}, "
                        f"ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON {esquema}.{tabla} "
                        "WITH (STATE = ON)"
                    )
            _migrar(motor, _OFICIALES, "up")
            # Repetible, y la reversa deja la base como estaba
            for paso in ("up", "up", "down", "down", "up"):
                orden = (_LIBRO, _CAPITAL)
                for nombre in reversed(orden) if paso == "down" else orden:
                    _migrar(motor, nombre, paso)
            yield motor
        finally:
            admin.exec_driver_sql(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{base}]"
            )


def _emitir(
    motor: Engine, transaccion: int, numero: int = 1, espera: Barrier | None = None
) -> libro.CertificadoEmitido:
    with entidad.en_entidad(entidad.Entidad(numero)), motor.begin() as conn:
        if espera is not None:
            espera.wait(timeout=20)
        return libro.emitir(
            conn,
            id_cuenta=501,
            id_cliente=100,
            id_transaccion=transaccion,
            motivo="CA",
            monto=Decimal("20.00"),
            fecha=HOY,
        )


def test_parametros_quedan_con_sus_limites(motor: Engine) -> None:
    with motor.connect() as conn:
        limites = conn.exec_driver_sql(
            "SELECT Clave, ValorMinimo, ValorMaximo FROM Parametros.Parametro ORDER BY Clave"
        ).all()
        valores = conn.exec_driver_sql(
            "SELECT Valor FROM Parametros.ParametroValor ORDER BY Valor"
        ).scalars()
        assert [tuple(f) for f in limites] == [
            ("CTA_APORTE_TOPE_PORCENTAJE", 0, 5),
            ("CTA_CAPITAL_MINIMO_EXENTO", None, None),
            ("CTA_CAPITAL_SOCIAL_MINIMO", 200000, None),
        ]
        assert list(valores) == ["200000", "false"]


def test_emisiones_simultaneas_no_repiten_ni_saltan_numero(motor: Engine) -> None:
    espera = Barrier(8)
    with ThreadPoolExecutor(8) as hilos:
        emitidos = list(
            hilos.map(lambda t: _emitir(motor, t, espera=espera), range(1, 9))
        )
    assert sorted(e.numero for e in emitidos) == [
        libro.formatear_numero(n) for n in range(1, 9)
    ]


def test_otra_entidad_no_ve_ni_cambia_el_libro(motor: Engine) -> None:
    propio = _emitir(motor, 50)
    with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as conn:
        codigo = codigos.emitir(conn, libro.TIPO_DOCUMENTO, propio.id_certificado)
        assert codigos.buscar(conn, codigo) == (
            libro.TIPO_DOCUMENTO,
            propio.id_certificado,
        )
    with entidad.en_entidad(entidad.Entidad(2)), motor.begin() as conn:
        for tabla in (libro.CERTIFICADO, libro.MOVIMIENTO, codigos.CODIGO):
            assert conn.scalar(select(func.count()).select_from(tabla)) == 0
        assert codigos.buscar(conn, codigo) is None
        assert libro.anular(conn, 50, 51) == 0
        assert libro.publicar(conn, propio.id_certificado) is None
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        publicado = libro.publicar(conn, propio.id_certificado)
    assert publicado is not None
    assert publicado.valido


def test_escribir_en_otra_entidad_lo_bloquea_la_base(motor: Engine) -> None:
    with (
        entidad.en_entidad(entidad.Entidad(2)),
        pytest.raises(DBAPIError),
        motor.begin() as conn,
    ):
        conn.exec_driver_sql(
            "INSERT Seguridad.CodigoVerificacion (IdEntidad, HashCodigo, Tipo, IdDocumento) "
            "VALUES (1, 0x01, 'CERTIFICADO_APORTACION', 1)"
        )


def test_anular_y_redimir_dejan_historial(motor: Engine) -> None:
    uno, dos = _emitir(motor, 60, 2), _emitir(motor, 61, 2)
    with entidad.en_entidad(entidad.Entidad(2)), motor.begin() as conn:
        assert libro.anular(conn, 60, 62) == 1
        assert libro.redimir(conn, 501, "RetiroVoluntario", 63) == 1
        movimientos = conn.execute(
            select(
                libro.MOVIMIENTO.c.IdCertificado,
                libro.MOVIMIENTO.c.Tipo,
                libro.MOVIMIENTO.c.Motivo,
            ).order_by(libro.MOVIMIENTO.c.IdMovimiento)
        ).all()
    assert [tuple(m) for m in movimientos] == [
        (uno.id_certificado, "EMISION", "CA"),
        (dos.id_certificado, "EMISION", "CA"),
        (uno.id_certificado, "ANULACION", None),
        (dos.id_certificado, "REDENCION", "RV"),
    ]


def test_la_reversa_no_borra_certificados(motor: Engine) -> None:
    _emitir(motor, 70)
    with pytest.raises(DBAPIError, match="debe conservarse"):
        _migrar(motor, _LIBRO, "down")
