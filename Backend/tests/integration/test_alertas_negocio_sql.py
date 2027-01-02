"""NOT-I04 (#848, #849) · Reglas y alertas de negocio, y su atención, en SQL Server real.

Base desechable con las tablas ajenas que leen las reglas y las migraciones 202612292100 y
202612292101. Corre igual que test_notificaciones_sql.py: workflow "SQL aislado E6" o
NOT_SQL_LOCAL=1.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError

from app.core.database import entidad
from app.core.trazabilidad import en_traza
from app.modules.notificaciones import alertas_atencion as atencion
from app.modules.notificaciones import alertas_negocio as alertas
from app.modules.notificaciones import canales, service
from app.modules.notificaciones import reglas_negocio as reglas
from app.modules.organizacion import organigrama
from scripts import generar_aislamiento as rls
from tests.integration.test_notificaciones_sql import (
    _AJENAS,
    _EN_CI,
    _ENVIOS,
    _PLANTILLAS,
    _TAREA,
    _admin,
    _migrar,
    _motor,
    pytestmark,
)
from tests.sesion import USUARIO

__all__ = ["_EN_CI", "pytestmark"]

_ALERTAS = "cooperativa/202612292100_not_i04_alertas_negocio"
_AVISO = "cooperativa/202701012100_e405_aviso_calendario"
_EVENTO = "seguridad/202701012101_e405_evento_calendario"
_CATALOGOS = "seguridad/202612292101_not_i04_alertas_negocio"
_ENT = (
    "IdEntidad smallint NOT NULL DEFAULT "
    "(ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1))"
)
RESPONSABLE, DE_BAJA, OTRA, CARGO = 7, 8, 9, 3

_NEGOCIO = f"""
    CREATE TABLE Organizacion.Entidad(IdEntidad smallint PRIMARY KEY);
    INSERT Organizacion.Entidad VALUES (1), (2);
    CREATE TABLE Organizacion.Usuarios(
        UsuarioID int PRIMARY KEY, Nombres varchar(50), Apellidos varchar(50),
        Estado varchar(10), RolesWorkOS varchar(200), {_ENT},
        KeyUsuario varchar(100), Email varchar(100));
    INSERT Organizacion.Usuarios VALUES
        ({RESPONSABLE}, 'Uno', 'Prueba', 'Activo', 'CAJERO', 1, 'u7', 'uno@example.com'),
        ({DE_BAJA}, 'Dos', 'Prueba', 'Inactivo', 'CAJERO', 1, 'u8', 'dos@example.com'),
        ({OTRA}, 'Tres', 'Prueba', 'Activo', 'CAJERO', 1, 'u9', 'tres@example.com'),
        (1, 'Sistema', 'Prueba', 'Activo', NULL, 1, 'sys', NULL);
    CREATE TABLE Organizacion.Cargo(
        IdCargo int PRIMARY KEY, Nombre nvarchar(120), VigenciaDesde date,
        VigenciaHasta date, {_ENT});
    INSERT Organizacion.Cargo VALUES ({CARGO}, N'Jefatura de operación', '2020-01-01', NULL, 1);
    CREATE TABLE Organizacion.Ocupacion(
        IdOcupacion int IDENTITY PRIMARY KEY, IdCargo int, UsuarioID int, Desde date,
        Hasta date, {_ENT});
    INSERT Organizacion.Ocupacion(IdCargo, UsuarioID, Desde, IdEntidad)
    VALUES ({CARGO}, {RESPONSABLE}, '2020-01-01', 1), ({CARGO}, {OTRA}, '2020-01-01', 1);
    CREATE TABLE Auditoria.EventoPendiente(
        IdEvento uniqueidentifier PRIMARY KEY, CodigoEvento varchar(50),
        Contenido nvarchar(max));
    CREATE TABLE Cuentas.Cuenta(
        IdCuenta int PRIMARY KEY, Saldo decimal(18,2) NOT NULL,
        SaldoRetenido decimal(18,2) NOT NULL DEFAULT 0, {_ENT},
        NumeroCuenta varchar(20) NOT NULL DEFAULT '4010000012345678',
        CONSTRAINT CK_Cuenta_Saldo CHECK (Saldo >= 0),
        CONSTRAINT CK_Cuenta_Retenido CHECK (SaldoRetenido >= 0 AND SaldoRetenido <= Saldo));
    CREATE TABLE Boveda.Boveda(
        IdBoveda int PRIMARY KEY, LimiteMinimo decimal(18,2), LimiteMaximo decimal(18,2),
        SaldoActual decimal(18,2), Estado char(1), {_ENT},
        CodigoBoveda varchar(10) NOT NULL DEFAULT 'BOV-1', IdAgencia char(3) NOT NULL DEFAULT '001');
    CREATE TABLE Boveda.NovedadCajero(
        IdNovedad bigint PRIMARY KEY, FechaVencimiento datetime2(7) NOT NULL,
        FechaResolucion datetime2(7), {_ENT});
    CREATE TABLE Caja.CajaFisica(
        IdCajaFisica int PRIMARY KEY, LimiteEfectivoCaja decimal(18,2), {_ENT},
        CodigoCaja varchar(10) NOT NULL DEFAULT 'CAJ-1', IdAgencia char(3) NOT NULL DEFAULT '001');
    CREATE TABLE Caja.JornadasCaja(
        IdJornadaCaja int PRIMARY KEY, IdCajaFisica int, DineroInicial decimal(18,2),
        Estado varchar(10), {_ENT});
    CREATE TABLE Caja.DotacionesCaja(
        IdJornadaCaja int, Monto decimal(18,2), TipoDotacion varchar(10), Estado varchar(12));
    CREATE TABLE Caja.DevolucionesCaja(
        IdJornadaCaja int, Monto decimal(18,2), Estado varchar(12), IdCuadreCaja int);
    CREATE TABLE Caja.TipoMovimientoCaja(IdTipoMovimientoCaja int, Naturaleza char(1));
    CREATE TABLE Caja.MovimientosCaja(
        IdJornadaCaja int, IdTipoMovimiento int, IdTransaccion int, Monto decimal(18,2));
    CREATE TABLE Transacciones.Transaccion(
        IdTransaccion int, TipoTransaccion varchar(30));
"""
_VACIAR = """
    DISABLE TRIGGER Notificaciones.trg_AlertaNegocioHistorial_Inmutable
        ON Notificaciones.AlertaNegocioHistorial;
    DELETE Notificaciones.AlertaNegocioHistorial;
    ENABLE TRIGGER Notificaciones.trg_AlertaNegocioHistorial_Inmutable
        ON Notificaciones.AlertaNegocioHistorial;
    DELETE Notificaciones.AlertaNegocio; DELETE Auditoria.EventoPendiente;
    UPDATE Notificaciones.ReglaNegocio SET Activa = 0, IdUsuarioResponsable = NULL,
        IdCargoResponsable = NULL, UltimaEvaluacionUtc = NULL, Version = 1;
    DELETE Cuentas.Cuenta; DELETE Boveda.Boveda; DELETE Boveda.NovedadCajero;
    DELETE Contabilidad.FechaContable;
    DELETE Caja.CajaFisica; DELETE Caja.JornadasCaja; DELETE Caja.DotacionesCaja;
"""


@pytest.fixture(scope="module")
def motor():
    base = "LabALN_" + uuid4().hex
    with entidad.en_entidad(entidad.Entidad(1)), _admin() as admin:
        admin.exec_driver_sql(f"CREATE DATABASE [{base}]")
        try:
            motor = _motor(base)
            entidad.instalar_contexto(motor)
            with motor.begin() as conn:
                for esquema in (
                    "Clientes",
                    "Parametros",
                    "Contabilidad",
                    "Auditoria",
                    "Sistema",
                    "Organizacion",
                    "Cuentas",
                    "Boveda",
                    "Caja",
                    "Transacciones",
                    "Seguridad",
                ):
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql("CREATE ROLE multientidad_aplicacion")
                conn.exec_driver_sql(_AJENAS)
                conn.exec_driver_sql(_NEGOCIO)
                # Con ellos un saldo negativo no se puede ni sembrar
                conn.exec_driver_sql(
                    "ALTER TABLE Cuentas.Cuenta "
                    "DROP CONSTRAINT CK_Cuenta_Saldo, CK_Cuenta_Retenido"
                )
                conn.exec_driver_sql(
                    "CREATE VIEW Auditoria.vw_Bitacora AS "
                    "SELECT CodigoEvento, NombreAccion FROM Auditoria.Bitacora"
                )
                conn.exec_driver_sql(
                    "DECLARE @db sysname = DB_NAME(); "
                    "EXEC sys.sp_set_session_context N'migration_database', @db;"
                )
                conn.exec_driver_sql(rls._base()["00_base.up.sql"])
            for ruta in (_ENVIOS, _TAREA, _PLANTILLAS):
                _migrar(motor, ruta, "up")
            # Repetible, y la reversa deja la base como estaba
            for paso in ("up", "up", "down", "down", "up"):
                orden = (_ALERTAS, _CATALOGOS)
                for ruta in reversed(orden) if paso == "down" else orden:
                    _migrar(motor, ruta, paso)
                if paso == "down":
                    assert not _filas(
                        motor,
                        "SELECT name FROM sys.tables WHERE name IN "
                        "('ReglaNegocio', 'AlertaNegocio', 'AlertaNegocioHistorial')",
                    )
            # La regla del calendario se agrega por entidad, también repetible y reversible
            for numero in (1, 2):
                with entidad.en_entidad(entidad.Entidad(numero)):
                    for paso in ("up", "up", "down", "down", "up"):
                        _migrar(motor, _AVISO, paso)
                        _migrar(motor, _EVENTO, paso)
            yield motor
        finally:
            admin.exec_driver_sql(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{base}]"
            )


@pytest.fixture(autouse=True)
def _limpio(motor, monkeypatch):
    for modulo in (alertas, reglas, atencion, service):
        monkeypatch.setattr(modulo, "get_engine", lambda _db: motor)
    monkeypatch.setattr(service, "remitente", lambda _c: "Cooperativa de prueba")
    ajustes = type("A", (), {"app_env": "development"})()
    monkeypatch.setattr(canales, "get_settings", lambda: ajustes)
    for numero in (1, 2):
        _sql(motor, _VACIAR, numero)


def _sql(motor, sentencia: str, numero: int = 1) -> None:
    with entidad.en_entidad(entidad.Entidad(numero)), motor.begin() as conn:
        conn.exec_driver_sql(sentencia)


def _filas(motor, consulta: str, numero: int = 1) -> list[tuple[Any, ...]]:
    with entidad.en_entidad(entidad.Entidad(numero)), motor.connect() as conn:
        return [tuple(f) for f in conn.exec_driver_sql(consulta)]


def _activar(motor, codigo: str, numero: int = 1, responsable: str = "Usuario") -> None:
    id_ = RESPONSABLE if responsable == "Usuario" else CARGO
    _sql(
        motor,
        f"UPDATE Notificaciones.ReglaNegocio SET Activa = 1, "
        f"Id{responsable}Responsable = {id_} WHERE Codigo = '{codigo}'",
        numero,
    )


def _evaluar(horas: int = 0, numero: int = 1):
    ahora = datetime.now(UTC) + timedelta(hours=horas)
    with entidad.en_entidad(entidad.Entidad(numero)), en_traza("traza-sql"):
        return alertas.ejecutar(ahora)


def _alertas(motor, numero: int = 1) -> list[tuple[Any, ...]]:
    return _filas(
        motor,
        "SELECT Referencia, Estado, Vigente, Cerrada FROM Notificaciones.AlertaNegocio "
        "ORDER BY IdAlerta",
        numero,
    )


def _en_paralelo(funcion: Callable[[], Any]) -> list[Any]:
    salida = Barrier(2)

    def correr(_: int) -> Any:
        with entidad.en_entidad(entidad.Entidad(1)), en_traza():
            salida.wait(10)
            return funcion()

    with ThreadPoolExecutor(2) as hilos:
        return list(hilos.map(correr, range(2)))


def test_las_reglas_nacen_inactivas_y_sin_responsable_en_cada_entidad(motor):
    for numero in (1, 2):
        filas = _filas(
            motor,
            "SELECT Codigo, Umbral, Activa, IdUsuarioResponsable, IdCargoResponsable "
            "FROM Notificaciones.ReglaNegocio",
            numero,
        )
        assert {f[0] for f in filas} == set(reglas.CATALOGO)
        assert {f[2:] for f in filas} == {(False, None, None)}
        for codigo, umbral, *_ in filas:
            catalogo = reglas.CATALOGO[codigo]
            assert catalogo.minimo <= umbral <= catalogo.maximo
    assert (
        _filas(
            motor,
            "SELECT t.Estado, i.Estado, e.Estado, e.EnTransaccion FROM Sistema.Tarea AS t "
            "CROSS JOIN Seguridad.TransaccionesInterfaz AS i "
            "CROSS JOIN Auditoria.TipoEvento AS e WHERE t.Codigo = 'NOT_EVALUAR_REGLAS' "
            "AND i.CodigoTransaccion = 'NOT-REGLA-NEGOCIO' AND e.CodigoEvento IN "
            "('NOT_REGLA_NEGOCIO_ACTUALIZADA', 'NOT_ALERTA_NEGOCIO_ACTUALIZADA')",
        )
        == [("A", "A", "A", True)] * 2
    )


def test_un_saldo_negativo_da_una_sola_alerta_tras_dos_corridas(motor):
    _activar(motor, "SALDO_NEGATIVO")
    _sql(motor, "INSERT Cuentas.Cuenta(IdCuenta, Saldo) VALUES (12, -10), (13, 0)")
    primera, segunda = _evaluar(), _evaluar(horas=2)
    assert (primera.modificados, segunda.modificados) == (1, 0)
    assert primera.errores == segunda.errores == 0
    assert _filas(
        motor,
        "SELECT Referencia, ValorObservado, IdUsuarioResponsable, IdCargoResponsable, "
        "TraceId FROM Notificaciones.AlertaNegocio",
    ) == [("CUENTA:12", -10, RESPONSABLE, None, "traza-sql")]


def test_dos_corridas_en_paralelo_no_duplican(motor):
    _activar(motor, "SALDO_NEGATIVO", responsable="Cargo")
    _sql(
        motor,
        "INSERT Cuentas.Cuenta(IdCuenta, Saldo) "
        "SELECT value, -10 FROM GENERATE_SERIES(1, 40)",
    )
    conteos = _en_paralelo(alertas.ejecutar)
    assert sum(c.modificados for c in conteos) == 40
    assert sum(c.errores for c in conteos) == 0
    assert len(_alertas(motor)) == 40


def test_sin_el_bloqueo_de_la_regla_el_insert_tampoco_duplica(motor):
    """El turno por regla podría faltar: la inserción se protege sola."""
    _activar(motor, "SALDO_NEGATIVO")
    _sql(
        motor,
        "INSERT Cuentas.Cuenta(IdCuenta, Saldo) "
        "SELECT value, -10 FROM GENERATE_SERIES(1, 40)",
    )

    def insertar() -> int:
        with motor.connect() as conn:
            regla = dict(conn.execute(alertas._activas()).mappings().one())
        nuevas = 0
        for cuenta in range(1, 41):
            hallazgo = alertas.Hallazgo(f"CUENTA:{cuenta}", regla["Umbral"], 0)  # type: ignore[arg-type]
            with motor.begin() as conn:
                nuevas += alertas._crear(conn, regla, hallazgo) is not None
        return nuevas

    assert sum(_en_paralelo(insertar)) == 40
    assert len(_alertas(motor)) == 40


def test_ciclo_de_cierre_y_reaparicion(motor):
    _activar(motor, "SALDO_NEGATIVO")
    _sql(motor, "INSERT Cuentas.Cuenta(IdCuenta, Saldo) VALUES (12, -10)")
    _evaluar()
    _sql(motor, "UPDATE Cuentas.Cuenta SET Saldo = 5")
    _evaluar(horas=2)
    assert _alertas(motor) == [("CUENTA:12", "Pendiente", False, False)]
    _sql(motor, "UPDATE Cuentas.Cuenta SET Saldo = -1")
    _evaluar(horas=4)
    assert _alertas(motor) == [("CUENTA:12", "Pendiente", True, False)]
    _sql(motor, "UPDATE Notificaciones.AlertaNegocio SET Estado = 'Atendida'")
    _evaluar(horas=6)
    assert _alertas(motor) == [("CUENTA:12", "Atendida", True, False)]
    _sql(motor, "UPDATE Cuentas.Cuenta SET Saldo = 5")
    _evaluar(horas=8)
    assert _alertas(motor) == [("CUENTA:12", "Atendida", False, True)]
    _sql(motor, "UPDATE Cuentas.Cuenta SET Saldo = -1")
    _evaluar(horas=10)
    assert _alertas(motor)[1:] == [("CUENTA:12", "Pendiente", True, False)]


def test_bovedas_cajas_y_novedades(motor):
    for codigo in ("SALDO_BOVEDA_BAJO", "LIMITE_SUPERADO", "EXCEPCION_VENCIDA"):
        _activar(motor, codigo)
    _sql(
        motor,
        """INSERT Boveda.Boveda(IdBoveda, LimiteMinimo, LimiteMaximo, SaldoActual, Estado)
           VALUES (1, 100, 1000, 99.99, 'A'), (2, 100, 1000, 0, 'I'),
                  (3, 100, 1000, 1000.01, 'A'), (4, 100, 1000, 500, 'A');
           INSERT Caja.CajaFisica(IdCajaFisica, LimiteEfectivoCaja)
           VALUES (5, 500), (6, NULL), (7, 500);
           INSERT Caja.JornadasCaja(IdJornadaCaja, IdCajaFisica, DineroInicial, Estado)
           VALUES (50, 5, 400, 'ABIERTA'), (60, 6, 900, 'ABIERTA'), (70, 7, 900, 'CERRADA');
           INSERT Caja.DotacionesCaja VALUES (50, 100.01, 'ADICIONAL', 'RECIBIDA');
           INSERT Boveda.NovedadCajero(IdNovedad, FechaVencimiento, FechaResolucion)
           VALUES (9, DATEADD(day, -3, SYSUTCDATETIME()), NULL),
                  (10, DATEADD(day, 3, SYSUTCDATETIME()), NULL),
                  (11, DATEADD(day, -3, SYSUTCDATETIME()), SYSUTCDATETIME());""",
    )
    assert _evaluar().errores == 0
    assert set(
        _filas(
            motor,
            "SELECT CodigoRegla, Referencia, ValorObservado, UmbralAplicado "
            "FROM Notificaciones.AlertaNegocio WHERE CodigoRegla <> 'EXCEPCION_VENCIDA'",
        )
    ) == {
        ("SALDO_BOVEDA_BAJO", "BOVEDA:1", Decimal("99.99"), 100),
        ("LIMITE_SUPERADO", "BOVEDA:3", Decimal("1000.01"), 1000),
        ("LIMITE_SUPERADO", "CAJA:5", Decimal("500.01"), 500),
    }
    assert "NOVEDAD:9" in {f[0] for f in _alertas(motor)}
    assert len(_alertas(motor)) == 4


def test_no_espera_a_quien_tiene_reservada_una_cuenta_o_boveda(motor):
    """Una operación en curso (UPDLOCK, como el motor del dinero) no la detiene."""
    _activar(motor, "SALDO_NEGATIVO")
    _activar(motor, "SALDO_BOVEDA_BAJO")
    _sql(motor, "INSERT Cuentas.Cuenta(IdCuenta, Saldo) VALUES (12, -10)")
    _sql(motor, "INSERT Boveda.Boveda VALUES (1, 100, 1000, 0, 'A', 1, 'BOV-1', '001')")
    with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as operacion:
        operacion.exec_driver_sql(
            "SELECT * FROM Cuentas.Cuenta WITH (UPDLOCK, HOLDLOCK)"
        ).all()
        operacion.exec_driver_sql(
            "SELECT * FROM Boveda.Boveda WITH (UPDLOCK, HOLDLOCK)"
        ).all()
        with ThreadPoolExecutor(1) as hilo:
            assert hilo.submit(_evaluar).result(timeout=20).modificados == 2


def test_una_entidad_no_ve_ni_evalua_lo_de_otra(motor):
    for numero in (1, 2):
        _activar(motor, "SALDO_NEGATIVO", numero)
        _sql(
            motor,
            f"INSERT Cuentas.Cuenta(IdCuenta, Saldo) VALUES ({numero}00, -10)",
            numero,
        )
    _evaluar(numero=1)
    assert _alertas(motor, 2) == []
    _evaluar(numero=2)
    assert [f[0] for f in _alertas(motor, 1)] == ["CUENTA:100"]
    assert [f[0] for f in _alertas(motor, 2)] == ["CUENTA:200"]
    todas = alertas.Alcance(True, RESPONSABLE)
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        pagina = alertas.listar(conn, todas, alertas.FiltrosAlertas(), 1, 25)
        assert [a.referencia for a in pagina.items] == ["CUENTA:100"]
        assert pagina.total == 1
    with pytest.raises(DBAPIError):
        _sql(
            motor,
            "INSERT Notificaciones.AlertaNegocio(IdEntidad, CodigoRegla, Referencia, "
            "ValorObservado, UmbralAplicado, IdUsuarioResponsable, TraceId) "
            "VALUES (2, 'SALDO_NEGATIVO', 'CUENTA:1', 0, 0, 7, 't')",
        )


@pytest.mark.parametrize("cargos,esperadas", [(frozenset(), 0), ({CARGO}, 1)])
def test_consulta_por_cargo_y_paginas(motor, cargos, esperadas):
    _activar(motor, "SALDO_NEGATIVO", responsable="Cargo")
    _sql(motor, "INSERT Cuentas.Cuenta(IdCuenta, Saldo) VALUES (12, -10)")
    _evaluar()
    alcance = alertas.Alcance(False, RESPONSABLE, frozenset(cargos))
    filtros = alertas.FiltrosAlertas(regla="SALDO_NEGATIVO", antiguedad_dias=0)
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        pagina = alertas.listar(conn, alcance, filtros, 1, 1)
        assert len(pagina.items) == pagina.total == esperadas


@pytest.mark.parametrize(
    "sentencia",
    [
        "UPDATE Notificaciones.ReglaNegocio SET Activa = 1",
        "UPDATE Notificaciones.ReglaNegocio SET IdUsuarioResponsable = 1, IdCargoResponsable = 1",
        "UPDATE Notificaciones.ReglaNegocio SET FrecuenciaMinutos = 4",
        "UPDATE Notificaciones.AlertaNegocio SET Cerrada = 1",
        "UPDATE Notificaciones.AlertaNegocio SET Estado = 'Atendida', Vigente = 0",
        "UPDATE Notificaciones.AlertaNegocio SET Estado = 'Otro'",
        "UPDATE Notificaciones.AlertaNegocio SET IdCargoResponsable = 1",
    ],
)
def test_la_base_rechaza_estados_incoherentes(motor, sentencia):
    _activar(motor, "SALDO_NEGATIVO")
    _sql(motor, "INSERT Cuentas.Cuenta(IdCuenta, Saldo) VALUES (12, -10)")
    _evaluar()
    with pytest.raises(DBAPIError, match="CHECK"):
        _sql(motor, sentencia)


def test_la_aplicacion_no_altera_lo_observado_ni_borra(motor):
    _activar(motor, "SALDO_NEGATIVO")
    _sql(motor, "INSERT Cuentas.Cuenta(IdCuenta, Saldo) VALUES (12, -10)")
    _evaluar()
    _sql(
        motor,
        "IF USER_ID('app_prueba') IS NULL BEGIN CREATE USER app_prueba WITHOUT LOGIN; "
        "ALTER ROLE multientidad_aplicacion ADD MEMBER app_prueba; END",
    )

    def como_aplicacion(sentencia: str) -> None:
        with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
            conn.exec_driver_sql("EXECUTE AS USER = 'app_prueba'")
            try:
                conn.exec_driver_sql(sentencia)
            finally:
                conn.exec_driver_sql("REVERT")
                conn.rollback()

    como_aplicacion("UPDATE Notificaciones.AlertaNegocio SET Estado = 'EnAtencion'")
    for sentencia in (
        "UPDATE Notificaciones.AlertaNegocio SET CodigoRegla = 'X'",
        "DELETE Notificaciones.AlertaNegocio",
        "DELETE Notificaciones.AlertaNegocioHistorial",
        "UPDATE Notificaciones.AlertaNegocioHistorial SET Comentario = 'x'",
        "DELETE Notificaciones.ReglaNegocio",
    ):
        with pytest.raises(DBAPIError, match="permission|permiso"):
            como_aplicacion(sentencia)


def test_con_alertas_registradas_la_reversa_se_niega(motor):
    _activar(motor, "SALDO_NEGATIVO")
    _sql(motor, "INSERT Cuentas.Cuenta(IdCuenta, Saldo) VALUES (12, -10)")
    _evaluar()
    with (
        entidad.en_entidad(entidad.Entidad(1)),
        pytest.raises(DBAPIError, match="alertas registradas"),
    ):
        _migrar(motor, _ALERTAS, "down")
    assert len(_alertas(motor)) == 1
    assert _filas(
        motor,
        "SELECT is_enabled FROM sys.security_policies WHERE name = 'Entidad_Notificaciones'",
    ) == [(True,)]


# --- Atención (#849) ---------------------------------------------------------------


def _una_alerta(motor, responsable: str = "Usuario") -> int:
    _activar(motor, "SALDO_NEGATIVO", responsable=responsable)
    _sql(motor, "INSERT Cuentas.Cuenta(IdCuenta, Saldo) VALUES (12, -10)")
    _evaluar()
    return _filas(motor, "SELECT IdAlerta FROM Notificaciones.AlertaNegocio")[0][0]


def _alcance(usuario: int = RESPONSABLE, *, todas: bool = False) -> alertas.Alcance:
    return alertas.Alcance(todas, usuario, frozenset({CARGO}))


def _cambiar(motor, id_: int, cambio: atencion.Cambio, usuario: int = RESPONSABLE):
    with motor.connect() as conn:
        return atencion.cambiar(
            conn, _alcance(usuario), USUARIO, "192.0.2.1", id_, cambio
        )


def _reasignar(motor, id_: int, version: int, **destino: int):
    datos = atencion.ReasignarEntrada.model_validate({"version": version, **destino})
    alcance = _alcance(1, todas=True)
    with (
        entidad.en_entidad(entidad.Entidad(1)),
        en_traza("traza-reasigna"),
        motor.connect() as conn,
    ):
        return atencion.reasignar(conn, alcance, USUARIO, "192.0.2.1", id_, datos)


def _contar(motor, tabla: str) -> int:
    return _filas(motor, f"SELECT COUNT(*) FROM {tabla}")[0][0]


ATENDER = atencion.Cambio("atender", 1, "Se corrigió")


def test_dos_personas_atienden_a_la_vez_y_gana_una(motor):
    id_ = _una_alerta(motor, "Cargo")

    def atender() -> str:
        try:
            return _cambiar(motor, id_, ATENDER).estado
        except HTTPException as error:
            assert error.status_code == 409
            return error.detail["code"]  # type: ignore[index]

    assert sorted(_en_paralelo(atender)) == ["ALERTA_DESACTUALIZADA", "Atendida"]
    assert _contar(motor, "Notificaciones.AlertaNegocioHistorial") == 1
    assert _contar(motor, "Auditoria.EventoPendiente") == 1


def test_el_historial_no_se_modifica_ni_se_borra(motor):
    id_ = _una_alerta(motor)
    with entidad.en_entidad(entidad.Entidad(1)), en_traza("traza-atiende"):
        _cambiar(motor, id_, ATENDER)
    for sentencia in (
        "UPDATE Notificaciones.AlertaNegocioHistorial SET Comentario = 'Otro'",
        "DELETE Notificaciones.AlertaNegocioHistorial",
    ):
        with pytest.raises(DBAPIError, match="no se modifica"):
            _sql(motor, sentencia)
    assert _filas(
        motor,
        "SELECT Accion, IdUsuario, Comentario, TraceId "
        "FROM Notificaciones.AlertaNegocioHistorial",
    ) == [("Atendida", RESPONSABLE, "Se corrigió", "traza-atiende")]


@pytest.mark.parametrize(
    "columnas,valores",
    [
        ("Accion", "'Atendida'"),
        ("Accion, Comentario", "'Atendida', ''"),
        ("Accion", "'Otra'"),
        ("Accion", "'Reasignada'"),
        ("Accion, IdUsuarioAnterior", "'Reasignada', 7"),
        ("Accion, IdUsuarioNuevo", "'Tomada', 7"),
    ],
)
def test_la_base_rechaza_un_historial_incoherente(motor, columnas, valores):
    id_ = _una_alerta(motor)
    with pytest.raises(DBAPIError, match="CHECK"):
        _sql(
            motor,
            f"INSERT Notificaciones.AlertaNegocioHistorial(IdAlerta, IdUsuario, TraceId, "
            f"{columnas}) VALUES ({id_}, 7, 't', {valores})",
        )


def test_otra_entidad_no_ve_ni_toca_la_alerta_ni_su_historial(motor):
    id_ = _una_alerta(motor)
    with entidad.en_entidad(entidad.Entidad(1)):
        _cambiar(motor, id_, atencion.Cambio("tomar", 1))
    assert _filas(motor, "SELECT * FROM Notificaciones.AlertaNegocioHistorial", 2) == []
    with (
        entidad.en_entidad(entidad.Entidad(2)),
        pytest.raises(HTTPException, match="ALERTA_NO_ENCONTRADA"),
    ):
        _cambiar(motor, id_, atencion.Cambio("atender", 2, "Hecho"))
    for numero, propietaria in ((1, 2), (2, 1)):
        with pytest.raises(DBAPIError):
            _sql(
                motor,
                "INSERT Notificaciones.AlertaNegocioHistorial(IdEntidad, IdAlerta, "
                f"IdUsuario, Accion, TraceId) VALUES ({propietaria}, {id_}, 7, 'Tomada', 't')",
                numero,
            )
    # Ni por la clave foránea se engancha a la de otra entidad
    with pytest.raises(DBAPIError, match="FOREIGN KEY"):
        _sql(
            motor,
            "INSERT Notificaciones.AlertaNegocioHistorial(IdAlerta, IdUsuario, Accion, "
            f"TraceId) VALUES ({id_}, 7, 'Tomada', 't')",
            2,
        )
    assert _contar(motor, "Notificaciones.AlertaNegocioHistorial") == 1


def test_reasignar_ida_y_vuelta_avisa_y_se_entrega(motor):
    id_ = _una_alerta(motor)
    antes = _filas(motor, "SELECT MAX(IdEnvio) FROM Notificaciones.Envio")[0][0]
    for version, destino in enumerate((OTRA, RESPONSABLE), start=1):
        _reasignar(motor, id_, version, idUsuarioResponsable=destino)
    ultima = _reasignar(motor, id_, 3, idUsuarioResponsable=OTRA)
    assert ultima.nombre_responsable == "Tres Prueba"
    assert ultima.descripcion == "Cuenta terminada en 5678"
    assert [h.responsable_nuevo for h in ultima.historial] == [
        "Tres Prueba",
        "Uno Prueba",
        "Tres Prueba",
    ]
    with entidad.en_entidad(entidad.Entidad(1)):
        service._despachar()
    # Con una vía basta: sale en el acto, sin aplazarse
    assert _filas(
        motor,
        "SELECT IdUsuario, Estado FROM Notificaciones.Envio "
        f"WHERE IdEnvio > {antes} ORDER BY IdEnvio",
    ) == [(OTRA, "Entregado"), (RESPONSABLE, "Entregado"), (OTRA, "Entregado")]


def test_la_alerta_y_sus_avisos_se_guardan_juntos_o_ninguno(motor, monkeypatch):
    _activar(motor, "SALDO_NEGATIVO", responsable="Cargo")
    _sql(
        motor,
        "INSERT Cuentas.Cuenta(IdCuenta, Saldo) "
        "SELECT value, -10 FROM GENERATE_SERIES(1, 40)",
    )
    antes = _contar(motor, "Notificaciones.Envio")
    original = service.encolar_nuevo

    def falla_el_segundo(conn, aviso, firma):
        if aviso.id_usuario == OTRA:
            raise RuntimeError("sin aviso")
        return original(conn, aviso, firma)

    with monkeypatch.context() as m:
        m.setattr(service, "encolar_nuevo", falla_el_segundo)
        assert _evaluar().errores == 1
    assert _alertas(motor) == []
    assert _contar(motor, "Notificaciones.Envio") == antes
    assert _evaluar().modificados == 40
    assert _contar(motor, "Notificaciones.Envio") == antes + 2


def test_si_el_aviso_falla_la_reasignacion_se_revierte(motor, monkeypatch):
    id_ = _una_alerta(motor)

    def caido(*_a):
        raise RuntimeError("sin aviso")

    monkeypatch.setattr(service, "encolar_nuevo", caido)
    with pytest.raises(RuntimeError, match="sin aviso"):
        _reasignar(motor, id_, 1, idUsuarioResponsable=OTRA)
    assert _filas(
        motor, "SELECT IdUsuarioResponsable, Version FROM Notificaciones.AlertaNegocio"
    ) == [(RESPONSABLE, 1)]
    assert _contar(motor, "Notificaciones.AlertaNegocioHistorial") == 0
    assert _contar(motor, "Auditoria.EventoPendiente") == 0


def test_la_regla_del_calendario_nace_apagada_y_avisa_a_60_dias(motor):
    regla = "SELECT Umbral, Activa FROM Notificaciones.ReglaNegocio WHERE Codigo = 'CALENDARIO_POR_VENCER'"
    assert _filas(motor, regla) == _filas(motor, regla, 2) == [(60, False)]
    assert _filas(
        motor,
        "SELECT Modulo, Severidad, EnTransaccion, Estado FROM Auditoria.TipoEvento "
        "WHERE CodigoEvento = 'CON_CALENDARIO_GENERADO'",
    ) == [("contabilidad", "Sensible", True, "A")]
    _activar(motor, "CALENDARIO_POR_VENCER")
    hoy = datetime.now(UTC).astimezone(alertas.ZONA_ECUADOR).date()
    _sql(
        motor,
        f"INSERT Contabilidad.FechaContable (Fecha) VALUES ('{hoy + timedelta(days=90)}')",
    )
    assert _evaluar().modificados == 0
    _sql(
        motor,
        f"UPDATE Contabilidad.FechaContable SET Fecha = '{hoy + timedelta(days=10)}'",
    )
    assert _evaluar(2).modificados == 1
    with pytest.raises(DBAPIError, match="ya se uso"):
        _migrar(motor, _AVISO, "down")


def test_buscar_responsables_y_comodines(motor):
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:

        def buscar(q: str) -> list[tuple[str, int]]:
            filas = organigrama.buscar_responsables(conn, q, 20)
            return [(f["tipo"], f["id"]) for f in filas]

        # Ni la persona de baja ni la cuenta del sistema
        assert buscar("") == [("cargo", CARGO), ("usuario", OTRA), ("usuario", 7)]
        assert buscar("operación") == [("cargo", CARGO)]
        for comodin in ("%", "_", "[a-z]", "\\"):
            assert buscar(comodin) == []
