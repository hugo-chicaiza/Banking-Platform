"""GOB-I03 · Migraciones, aislamiento y cobro simultáneo en SQL Server real.

Crea una base desechable con las tablas ajenas mínimas. Corre en el workflow "SQL aislado E6" o
en local con GOB_SQL_LOCAL=1 (instancia por defecto, autenticación de Windows).
"""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import Engine, func, insert, select
from sqlalchemy.exc import DBAPIError

from app.core.database import entidad
from app.modules.cuentas import aportes, aportes_debito
from app.modules.cuentas.aportes_automaticos import AUTORIZACION, COBRO
from scripts import generar_aislamiento as rls
from tests.integration import test_gob_i02_certificados_sql as lab

pytestmark = lab.pytestmark

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_ORDEN = (
    "cooperativa/202612311200_gob_i03_aportes_automaticos",
    "cooperativa/202612311201_gob_i03_requisitos_aportes",
    "seguridad/202612311202_gob_i03_tarea_eventos",
)
HOY = date(2027, 1, 15)
_ESQUEMAS = (
    "Auditoria",
    "Canal",
    "Catalogo",
    "Clientes",
    "Credito",
    "Cuentas",
    "ProductosFinancieros",
    "Seguridad",
    "Sistema",
    "Transacciones",
)
_AJENAS = """
    CREATE TABLE Catalogo.ClaseDocumentoCliente(
        Codigo varchar(30) PRIMARY KEY, Nombre nvarchar(80) NOT NULL,
        ObligatorioNatural bit NOT NULL, ObligatorioJuridico bit NOT NULL,
        Estado char(1) NOT NULL DEFAULT 'A');
    CREATE TABLE Clientes.Cliente(
        IdCliente int NOT NULL, IdEntidad smallint NOT NULL, PRIMARY KEY(IdCliente, IdEntidad));
    INSERT Clientes.Cliente VALUES (100, 1), (100, 2);
    CREATE TABLE Clientes.ClienteArchivo(
        IdArchivo bigint NOT NULL, IdEntidad smallint NOT NULL, PRIMARY KEY(IdArchivo, IdEntidad));
    INSERT Clientes.ClienteArchivo VALUES (9, 1), (9, 2);
    CREATE TABLE Credito.Credito(
        IdCredito bigint NOT NULL, IdEntidad smallint NOT NULL, PRIMARY KEY(IdCredito, IdEntidad));
    CREATE TABLE Cuentas.Cuenta(
        IdCuenta int NOT NULL, IdEntidad smallint NOT NULL, PRIMARY KEY(IdCuenta, IdEntidad));
    INSERT Cuentas.Cuenta
    SELECT c.n, e.n FROM (VALUES (501), (502), (503), (504), (601)) AS c(n)
    CROSS JOIN (VALUES (1), (2)) AS e(n);
    CREATE TABLE Cuentas.CertificadoAportacion(IdCertificado bigint PRIMARY KEY);
    CREATE TABLE Transacciones.Transaccion(
        IdTransaccion bigint NOT NULL, IdEntidad smallint NOT NULL,
        PRIMARY KEY(IdTransaccion, IdEntidad));
    INSERT Transacciones.Transaccion VALUES (9001, 1), (9002, 1), (9001, 2);
    CREATE TABLE Transacciones.TipoTransaccion(
        CodigoTipo varchar(30) PRIMARY KEY, Nombre nvarchar(80) NOT NULL, Naturaleza char(1),
        AfectaSaldo bit NOT NULL, Estado char(1) NOT NULL DEFAULT 'A');
    CREATE TABLE Canal.Canal(
        IdCanal int PRIMARY KEY, CodigoCanal varchar(10) NOT NULL, Estado char(1) NOT NULL,
        RequiereJornadaCaja bit NOT NULL);
    INSERT Canal.Canal VALUES (5, 'SIS', 'A', 0);
    CREATE TABLE Transacciones.TipoTransaccionCanal(
        CodigoTipo varchar(30) NOT NULL REFERENCES Transacciones.TipoTransaccion(CodigoTipo),
        IdCanal int NOT NULL, Permitido bit NOT NULL, CodigoProcesamiento varchar(6),
        CodigoTipoAsiento varchar(30), CodigoMovimientoCaja varchar(30),
        PrefijoComprobante varchar(3), PRIMARY KEY(CodigoTipo, IdCanal));
    CREATE TABLE ProductosFinancieros.TipoRestriccion(
        Codigo varchar(30) PRIMARY KEY, Nombre varchar(80) NOT NULL, UsaDias bit NOT NULL,
        UsaMonto bit NOT NULL, UsaCantidad bit NOT NULL);
    CREATE TABLE ProductosFinancieros.ProductoRestriccion(
        IdRestriccion int IDENTITY PRIMARY KEY,
        TipoRestriccion varchar(30) NOT NULL REFERENCES ProductosFinancieros.TipoRestriccion(Codigo),
        Dias int, Monto decimal(18,2), Cantidad smallint,
        CONSTRAINT CK_ProductoRestriccion_Tipo CHECK (TipoRestriccion = 'SIN_RETIROS'));
    CREATE TABLE Auditoria.TipoEvento(
        CodigoEvento varchar(60) COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
        Modulo varchar(30) NOT NULL, Severidad varchar(20) NOT NULL, EnTransaccion bit NOT NULL,
        Estado char(1) NOT NULL DEFAULT 'A');
    CREATE TABLE Seguridad.TransaccionesInterfaz(
        CodigoTransaccion varchar(20) COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
        NombreTransaccion nvarchar(100) NOT NULL, Modulo varchar(30) NOT NULL,
        BaseObjetivo varchar(12) NOT NULL, RolesEjecucion nvarchar(300) NOT NULL,
        PermisoAprobacion varchar(100) NOT NULL, EsSensible bit NOT NULL, Estado char(1) NOT NULL);
    CREATE TABLE Sistema.Tarea(
        Codigo varchar(40) PRIMARY KEY, Descripcion nvarchar(200) NOT NULL,
        Modulo varchar(30) NOT NULL, Programacion varchar(60) NOT NULL, PermiteManual bit NOT NULL,
        VentanaEsperadaMin int NOT NULL, Estado char(1) NOT NULL);
"""


def _migrar(motor: Engine, nombre: str, paso: str) -> None:
    sql = (_MIGRACIONES / f"{nombre}.{paso}.sql").read_text(encoding="utf-8")
    with motor.connect() as conn:
        lab._confirmar_base(conn)
        conn.exec_driver_sql(sql)
        conn.commit()


@pytest.fixture(scope="module")
def motor() -> Iterator[Engine]:
    base = "LabGOB_" + uuid4().hex
    with entidad.en_entidad(entidad.Entidad(1)), lab._admin() as admin:
        admin.exec_driver_sql(f"CREATE DATABASE [{base}]")
        try:
            motor = lab._motor(base)
            entidad.instalar_contexto(motor)
            with motor.begin() as conn:
                for esquema in _ESQUEMAS:
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql(_AJENAS)
                lab._confirmar_base(conn)
                conn.exec_driver_sql(rls._base()["00_base.up.sql"])
                conn.exec_driver_sql(
                    "CREATE SECURITY POLICY Aislamiento.Entidad_Cuentas "
                    "ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Cuentas.Cuenta, "
                    "ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Cuentas.Cuenta "
                    "WITH (STATE = ON)"
                )
            # Repetible, y la reversa deja volver a subir
            for paso in ("up", "up", "down", "down", "up"):
                for nombre in reversed(_ORDEN) if paso == "down" else _ORDEN:
                    _migrar(motor, nombre, paso)
            yield motor
        finally:
            admin.exec_driver_sql(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{base}]"
            )


def _activa(motor: Engine, cuenta: int, numero: int = 1) -> int:
    with entidad.en_entidad(entidad.Entidad(numero)), motor.begin() as conn:
        conn.execute(
            insert(AUTORIZACION).values(
                IdCuenta=cuenta,
                IdCuentaAhorro=601,
                IdCliente=100,
                IdAgencia="001",
                Modalidad="DIA_FIJO",
                Dia=10,
                Monto=Decimal("5.00"),
                VigenciaDesde=date(2027, 1, 1),
                VigenciaHasta=date(2028, 12, 31),
                IdArchivo=9,
                Estado="ACTIVA",
                RegistradoPor=7,
                VerificadoPor=8,
                VerificadoUtc=func.sysutcdatetime(),
            )
        )
        return int(
            conn.execute(
                select(AUTORIZACION.c.IdAporteAutomatico).where(
                    AUTORIZACION.c.IdCuenta == cuenta
                )
            ).scalar_one()
        )


def test_la_tarea_nace_apagada_y_el_reverso_exige_aprobacion(motor: Engine) -> None:
    with motor.connect() as conn:
        tarea = conn.exec_driver_sql("SELECT Codigo, Estado FROM Sistema.Tarea").all()
        operacion = conn.exec_driver_sql(
            "SELECT PermisoAprobacion, Estado FROM Seguridad.TransaccionesInterfaz"
        ).all()
        activos = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM Auditoria.TipoEvento WHERE Estado = 'A'"
        ).scalar()
    assert [tuple(f) for f in tarea] == [("CTA_APORTE_AUTOMATICO", "I")]
    assert [tuple(f) for f in operacion] == [("cuentas:aprobar", "A")]
    assert activos == 6


# Dos ejecuciones a la vez: el bloqueo y la clave única dejan un solo cobro
def test_cobros_simultaneos_debitan_una_vez(
    motor: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    id_ = _activa(motor, 501)
    preparado = aportes_debito._Preparado("CA", 12, 11)
    debitar = Mock(return_value=9001)
    monkeypatch.setattr(aportes_debito, "_preparar", Mock(return_value=preparado))
    monkeypatch.setattr(aportes_debito, "_debitar", debitar)
    monkeypatch.setattr(aportes_debito, "encolar_evento", Mock())
    monkeypatch.setattr(aportes, "fecha_contable", lambda _: HOY)
    espera = Barrier(4)

    def cobrar(_: int) -> bool:
        with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as conn:
            espera.wait(timeout=20)
            return aportes_debito.cobrar(
                conn, id_autorizacion=id_, fecha=HOY, canal=5, actor=99
            )

    with ThreadPoolExecutor(4) as hilos:
        resultados = list(hilos.map(cobrar, range(4)))
    assert sorted(resultados) == [False, False, False, True]
    debitar.assert_called_once()


def test_una_autorizacion_en_curso_por_cuenta(motor: Engine) -> None:
    _activa(motor, 502)
    with pytest.raises(DBAPIError, match="UX_AporteAutomatico_EnCurso"):
        _activa(motor, 502)


def test_otra_entidad_no_ve_ni_escribe(motor: Engine) -> None:
    _activa(motor, 503)
    with entidad.en_entidad(entidad.Entidad(2)), motor.connect() as conn:
        for tabla in (AUTORIZACION, COBRO):
            assert conn.scalar(select(func.count()).select_from(tabla)) == 0
    with (
        entidad.en_entidad(entidad.Entidad(2)),
        pytest.raises(DBAPIError),
        motor.begin() as conn,
    ):
        conn.exec_driver_sql(
            "INSERT Cuentas.AporteAutomaticoCobro (IdEntidad, IdAporteAutomatico, IdCuenta, "
            "Periodo, Monto, Estado, CodigoMotivo, Intentos, PrimerIntento, UltimoIntento) "
            "VALUES (1, 1, 503, 202702, 5, 'PENDIENTE', 'SIN_FONDOS', 1, '20270210', '20270210')"
        )


@pytest.mark.parametrize(
    ("columnas", "valores", "admite"),
    [
        ("TipoRestriccion, Monto", "'APORTE_MINIMO', 50", True),
        ("TipoRestriccion, Dias", "'ANTIGUEDAD_APORTES_DIAS', 180", True),
        ("TipoRestriccion", "'APORTE_MINIMO'", False),
        ("TipoRestriccion, Dias, Monto", "'ANTIGUEDAD_APORTES_DIAS', 180, 5", False),
    ],
)
def test_requisitos_con_su_valor(
    motor: Engine, columnas: str, valores: str, admite: bool
) -> None:
    sql = f"INSERT ProductosFinancieros.ProductoRestriccion ({columnas}) VALUES ({valores})"
    with motor.connect() as conn:
        if admite:
            conn.exec_driver_sql(sql)
        else:
            with pytest.raises(DBAPIError, match="CK_ProductoRestriccion_Tipo"):
                conn.exec_driver_sql(sql)
        conn.rollback()


def test_la_reversa_no_borra_autorizaciones(motor: Engine) -> None:
    _activa(motor, 504)
    with pytest.raises(DBAPIError, match="debe conservarse"):
        _migrar(motor, _ORDEN[0], "down")
