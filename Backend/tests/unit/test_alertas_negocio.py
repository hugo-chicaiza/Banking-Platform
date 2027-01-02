"""NOT-I04 (#848, #849) · Reglas y alertas de negocio. SQLite en memoria ejecuta las consultas
reales; la atención está en test_alertas_atencion.py; bloqueos, aislamiento y migraciones van en tests/integration/test_alertas_negocio_sql.py.
"""

import logging
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.pool import StaticPool

from app.core.database.db import cooperativa, seguridad
from app.core.tareas import catalogo, ejecutor, registro
from app.core.trazabilidad import en_traza
from app.main import app
from app.modules.aprobaciones import router as cola_api
from app.modules.aprobaciones import servicio
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.caja import service as caja
from app.modules.notificaciones import alertas_atencion, alertas_router, service
from app.modules.notificaciones import alertas_negocio as alertas
from app.modules.notificaciones import reglas_negocio as reglas
from app.modules.organizacion import organigrama
from app.modules.parametros.service import hoy
from tests.sesion import simular_sesion, usuario_con_roles
from tests.unit.test_par_i06_encargos import _ESQUEMA

AHORA = datetime(2026, 12, 29, 17, 0, tzinfo=UTC)
HOY = hoy()
URL = "/api/v1/notificaciones"
ADMIN, OTRA, CAJERO, BAJA = 1, 2, 3, 4
CARGO, CARGO_VACIO, CARGO_VENCIDO = 10, 11, 12

_TABLAS = (
    """CREATE TABLE Notificaciones.ReglaNegocio (IdEntidad INT DEFAULT 1, Codigo TEXT,
    Umbral NUMERIC, FrecuenciaMinutos INT DEFAULT 60, IdUsuarioResponsable INT,
    IdCargoResponsable INT, Activa INT DEFAULT 0, UltimaEvaluacionUtc TEXT,
    Version INT DEFAULT 1, ModificadoPor TEXT, FechaModificacionUtc TEXT,
    PRIMARY KEY (IdEntidad, Codigo))""",
    """CREATE TABLE Notificaciones.AlertaNegocio (IdEntidad INT, IdAlerta INTEGER PRIMARY KEY,
    CodigoRegla TEXT, Referencia TEXT, ValorObservado NUMERIC, UmbralAplicado NUMERIC,
    IdUsuarioResponsable INT, IdCargoResponsable INT, Estado TEXT DEFAULT 'Pendiente',
    Vigente INT DEFAULT 1, Cerrada INT DEFAULT 0,
    CreadaUtc TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    TraceId TEXT, Version INT DEFAULT 1)""",
    """CREATE UNIQUE INDEX Notificaciones.UX_Abierta ON AlertaNegocio
    (IdEntidad, CodigoRegla, Referencia) WHERE Cerrada = 0""",
    """CREATE TABLE Notificaciones.AlertaNegocioHistorial (IdEntidad INT,
    IdHistorial INTEGER PRIMARY KEY, IdAlerta INT, Accion TEXT, IdUsuario INT,
    Comentario TEXT, IdUsuarioAnterior INT, IdCargoAnterior INT, IdUsuarioNuevo INT,
    IdCargoNuevo INT, FechaUtc TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    TraceId TEXT)""",
    """CREATE TABLE Notificaciones.EnvioComposicion (IdEntidad INT DEFAULT 1,
    IdEnvio INTEGER PRIMARY KEY, Monto NUMERIC, MotivoSinPlantilla TEXT, Traza TEXT)""",
    """CREATE TABLE Notificaciones.Envio (IdEntidad INT DEFAULT 1,
    IdEnvio INTEGER PRIMARY KEY, ClaveIdempotencia TEXT UNIQUE, Huella BLOB, Evento TEXT,
    Categoria TEXT, IdCliente INT, IdUsuario INT, RelacionDeuda TEXT, Remitente TEXT,
    Asunto TEXT, Texto TEXT, VersionPlantilla TEXT, ViasMinimas INT)""",
    """CREATE TABLE Cuentas.Cuenta (IdEntidad INT DEFAULT 1, IdCuenta INT, Saldo NUMERIC,
    NumeroCuenta TEXT DEFAULT '4010000012345678')""",
    """CREATE TABLE Boveda.Boveda (IdEntidad INT DEFAULT 1, IdBoveda INT, LimiteMinimo NUMERIC,
    LimiteMaximo NUMERIC, SaldoActual NUMERIC, Estado TEXT,
    CodigoBoveda TEXT DEFAULT 'BOV-1', IdAgencia TEXT DEFAULT '001')""",
    """CREATE TABLE Boveda.NovedadCajero (IdEntidad INT DEFAULT 1, IdNovedad INT,
    FechaVencimiento TEXT, FechaResolucion TEXT)""",
    """CREATE TABLE Caja.JornadasCaja (IdEntidad INT DEFAULT 1, IdJornadaCaja INT,
    IdCajaFisica INT, Estado TEXT)""",
    """CREATE TABLE Caja.CajaFisica (IdEntidad INT DEFAULT 1, IdCajaFisica INT,
    LimiteEfectivoCaja NUMERIC, CodigoCaja TEXT DEFAULT 'CAJ-1',
    IdAgencia TEXT DEFAULT '001')""",
)


@pytest.fixture
def motor(monkeypatch) -> Iterator[Any]:
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={
            "check_same_thread": False,
            "detect_types": sqlite3.PARSE_DECLTYPES,
        },
    )
    esquemas = ("Organizacion", "Seguridad", "Auditoria", "Notificaciones")

    @event.listens_for(engine, "connect")
    def preparar(dbapi, _):
        for esquema in (*esquemas, "Cuentas", "Boveda", "Caja"):
            dbapi.execute(f"ATTACH DATABASE ':memory:' AS {esquema}")
        dbapi.create_function(
            "SYSUTCDATETIME", 0, lambda: datetime.now().isoformat(" ")
        )

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def sin_bloqueos(conn, cursor, sql, params, context, executemany):
        sql = re.sub(r"INSERT (?=(Auditoria|Seguridad)\.)", "INSERT INTO ", sql)
        if "OUTPUT inserted.IdSolicitud" in sql:
            sql = sql.replace("OUTPUT inserted.IdSolicitud", "")
            sql += " RETURNING IdSolicitud"
        return re.sub(r"WITH ?\((?:UPD|HOLD|ROW)[A-Z, ]*\)", "", sql), params

    ayer, manana = HOY - timedelta(days=1), HOY + timedelta(days=1)
    with engine.begin() as conn:
        for sentencia in (*_ESQUEMA, *_TABLAS):
            conn.exec_driver_sql(sentencia)
        for id_, estado in (
            (ADMIN, "Activo"),
            (OTRA, "Activo"),
            (CAJERO, "Activo"),
            (BAJA, "Inactivo"),
        ):
            conn.exec_driver_sql(
                "INSERT INTO Organizacion.Usuarios (UsuarioID, KeyUsuario, Nombres, "
                "Apellidos, Estado) VALUES (?, ?, 'Persona', ?, ?)",
                (id_, f"user_{id_}", str(id_), estado),
            )
        # De otra cooperativa: no se ve
        conn.exec_driver_sql(
            "INSERT INTO Organizacion.Usuarios (UsuarioID, Estado, IdEntidad) "
            "VALUES (99, 'Activo', 2)"
        )
        for cargo, hasta in ((CARGO, None), (CARGO_VACIO, None), (CARGO_VENCIDO, ayer)):
            conn.exec_driver_sql(
                "INSERT INTO Organizacion.Cargo (IdCargo, Codigo, Nombre, VigenciaDesde, "
                "VigenciaHasta) VALUES (?, ?, ?, '2020-01-01', ?)",
                (
                    cargo,
                    f"C{cargo}",
                    f"Jefatura {cargo}",
                    str(hasta) if hasta else None,
                ),
            )
        for cargo, usuario, desde, fin in (
            (CARGO, CAJERO, ayer, HOY),
            (CARGO, BAJA, ayer, None),
            (CARGO_VACIO, CAJERO, manana, None),
            (CARGO_VACIO, OTRA, date(2020, 1, 1), ayer),
            (CARGO_VENCIDO, CAJERO, date(2020, 1, 1), None),
        ):
            conn.exec_driver_sql(
                "INSERT INTO Organizacion.Ocupacion (IdCargo, UsuarioID, Desde, Hasta) "
                "VALUES (?, ?, ?, ?)",
                (cargo, usuario, str(desde), str(fin) if fin else None),
            )
        for codigo, umbral in (
            ("SALDO_NEGATIVO", 0),
            ("SALDO_BOVEDA_BAJO", 100),
            ("LIMITE_SUPERADO", 100),
            ("EXCEPCION_VENCIDA", 0),
            ("POLIZA_POR_CADUCAR", 30),
            ("CALENDARIO_POR_VENCER", 60),
        ):
            conn.exec_driver_sql(
                "INSERT INTO Notificaciones.ReglaNegocio (Codigo, Umbral) VALUES (?, ?)",
                (codigo, umbral),
            )
    for modulo in (alertas, reglas, alertas_router, alertas_atencion):
        monkeypatch.setattr(modulo, "get_engine", lambda _base: engine)
    monkeypatch.setattr(service, "remitente", lambda _c: "Cooperativa de prueba")
    # Como en la tarea real: sin esto, trace_id() dejaría una traza abierta a otras pruebas
    with en_traza():
        yield engine
    engine.dispose()


def _sql(motor, sentencia: str, *params: Any) -> None:
    with motor.begin() as conn:
        conn.exec_driver_sql(sentencia, params)


def _filas(motor, consulta: str) -> list[tuple[Any, ...]]:
    with motor.connect() as conn:
        return [tuple(f) for f in conn.exec_driver_sql(consulta)]


def _activar(motor, codigo: str, *, usuario: int | None = CAJERO, cargo=None) -> None:
    _sql(
        motor,
        "UPDATE Notificaciones.ReglaNegocio SET Activa = 1, IdUsuarioResponsable = ?, "
        "IdCargoResponsable = ? WHERE Codigo = ?",
        usuario,
        cargo,
        codigo,
    )


def _abiertas(motor) -> list[tuple[Any, ...]]:
    return _filas(
        motor,
        "SELECT Referencia, Estado, Vigente, Cerrada FROM Notificaciones.AlertaNegocio "
        "ORDER BY IdAlerta",
    )


# --- Evaluación --------------------------------------------------------------------


def test_un_saldo_negativo_crea_una_sola_alerta_con_responsable(motor):
    _activar(motor, "SALDO_NEGATIVO")
    _sql(
        motor, "INSERT INTO Cuentas.Cuenta (IdCuenta, Saldo) VALUES (12, -10), (13, 0)"
    )
    # Otra cooperativa: no se lee
    _sql(motor, "INSERT INTO Cuentas.Cuenta VALUES (2, 77, -10, '1')")
    with en_traza("traza-de-prueba"):
        conteo = alertas.ejecutar(AHORA)
        assert (conteo.procesados, conteo.modificados, conteo.errores) == (1, 1, 0)
        alertas.ejecutar(AHORA + timedelta(hours=2))
    assert _filas(
        motor,
        "SELECT Referencia, ValorObservado, UmbralAplicado, IdUsuarioResponsable, "
        "TraceId FROM Notificaciones.AlertaNegocio",
    ) == [("CUENTA:12", -10, 0, CAJERO, "traza-de-prueba")]


def test_sin_activar_no_se_crea_nada(motor):
    _sql(motor, "INSERT INTO Cuentas.Cuenta (IdCuenta, Saldo) VALUES (12, -10)")
    assert alertas.ejecutar(AHORA).procesados == 0
    assert _abiertas(motor) == []


def test_ciclo_de_vigencia_y_cierre(motor):
    _activar(motor, "SALDO_NEGATIVO")
    _sql(motor, "INSERT INTO Cuentas.Cuenta (IdCuenta, Saldo) VALUES (12, -10)")
    momento = AHORA

    def evaluar(saldo: int) -> list[tuple[Any, ...]]:
        nonlocal momento
        momento += timedelta(hours=1)
        _sql(motor, "UPDATE Cuentas.Cuenta SET Saldo = ?", saldo)
        alertas.ejecutar(momento)
        return _abiertas(motor)

    assert evaluar(-10) == [("CUENTA:12", "Pendiente", 1, 0)]
    # Corregida sin atender: sigue pendiente; si reaparece, es la misma
    assert evaluar(5) == [("CUENTA:12", "Pendiente", 0, 0)]
    assert evaluar(-10) == [("CUENTA:12", "Pendiente", 1, 0)]
    _sql(motor, "UPDATE Notificaciones.AlertaNegocio SET Estado = 'Atendida'")
    # Atendida pero el problema sigue: no se repite
    assert evaluar(-10) == [("CUENTA:12", "Atendida", 1, 0)]
    assert evaluar(5) == [("CUENTA:12", "Atendida", 0, 1)]
    # Volvió después de cerrarse: nace otra
    assert evaluar(-10) == [
        ("CUENTA:12", "Atendida", 0, 1),
        ("CUENTA:12", "Pendiente", 1, 0),
    ]


def test_si_reaparece_muestra_lo_que_se_observa_ahora(motor):
    _activar(motor, "SALDO_NEGATIVO")
    _sql(motor, "INSERT INTO Cuentas.Cuenta (IdCuenta, Saldo) VALUES (12, -10)")
    for horas, saldo in enumerate((-10, 5, -9000)):
        _sql(motor, "UPDATE Cuentas.Cuenta SET Saldo = ?", saldo)
        alertas.ejecutar(AHORA + timedelta(hours=horas))
    assert _filas(
        motor,
        "SELECT ValorObservado, Vigente, IdUsuarioResponsable "
        "FROM Notificaciones.AlertaNegocio",
    ) == [(-9000, 1, CAJERO)]


def test_si_no_se_sabe_a_quien_avisar_la_regla_se_reintenta(motor, monkeypatch, caplog):
    """Guardar la alerta sin su aviso la dejaría sin avisar para siempre."""
    _activar(motor, "SALDO_NEGATIVO")
    _sql(motor, "INSERT INTO Cuentas.Cuenta (IdCuenta, Saldo) VALUES (12, -10)")

    def caida(*_a):
        raise ConnectionError("detalle interno")

    monkeypatch.setattr(alertas, "destinatarios", caida)
    with caplog.at_level(logging.WARNING, logger=alertas.logger.name):
        conteo = alertas.ejecutar(AHORA)
    assert (conteo.modificados, conteo.errores) == (0, 1)
    assert "ConnectionError" in caplog.text
    assert "detalle interno" not in caplog.text
    assert _abiertas(motor) == []


def test_la_frecuencia_se_respeta(motor):
    _activar(motor, "SALDO_NEGATIVO")
    assert alertas.ejecutar(AHORA).procesados == 1
    assert alertas.ejecutar(AHORA + timedelta(minutes=58)).procesados == 0
    # La corrida llega unos segundos antes de la hora justa: cuenta
    assert alertas.ejecutar(AHORA + timedelta(minutes=59, seconds=30)).procesados == 1


def test_bovedas_solo_activas_y_segun_el_porcentaje(motor):
    _activar(motor, "SALDO_BOVEDA_BAJO")
    _activar(motor, "LIMITE_SUPERADO")
    _sql(
        motor,
        "INSERT INTO Boveda.Boveda (IdBoveda, LimiteMinimo, LimiteMaximo, SaldoActual, "
        "Estado) VALUES (1, 100, 1000, 99, 'A'), (2, 100, 1000, 0, 'I'), "
        "(3, 100, 1000, 1001, 'A'), (4, 100, 1000, 100, 'A'), (5, 100, 1000, 1000, 'A')",
    )
    alertas.ejecutar(AHORA)
    assert sorted(
        _filas(
            motor,
            "SELECT CodigoRegla, Referencia, UmbralAplicado FROM Notificaciones.AlertaNegocio",
        )
    ) == [
        ("LIMITE_SUPERADO", "BOVEDA:3", 1000),
        ("SALDO_BOVEDA_BAJO", "BOVEDA:1", 100),
    ]


def test_una_caja_abierta_usa_el_saldo_esperado_del_cuadre(motor, monkeypatch):
    _activar(motor, "LIMITE_SUPERADO")
    _sql(
        motor,
        "INSERT INTO Caja.CajaFisica (IdCajaFisica, LimiteEfectivoCaja) "
        "VALUES (5, 500), (6, 500), (7, NULL), (8, 500)",
    )
    _sql(
        motor,
        "INSERT INTO Caja.JornadasCaja (IdJornadaCaja, IdCajaFisica, Estado) VALUES "
        "(50, 5, 'ABIERTA'), (60, 6, 'CERRADA'), (70, 7, 'ABIERTA'), (80, 8, 'ABIERTA')",
    )
    base = dict.fromkeys(
        ("TotalDotaciones", "TotalPagos", "TotalRetiros", "TotalDevolucionesBoveda"), 0
    )
    totales = {
        50: base | {"SaldoInicial": 300, "TotalDepositos": 201},
        80: base | {"SaldoInicial": 300, "TotalDepositos": 200},
    }
    monkeypatch.setattr(caja, "totales_cuadre_jornada", lambda _c, i: totales[i])
    alertas.ejecutar(AHORA)
    assert [f[0] for f in _abiertas(motor)] == ["CAJA:5"]


def test_una_novedad_vence_en_hora_de_ecuador(motor):
    _activar(motor, "EXCEPCION_VENCIDA")
    # AHORA son las 12:00 en Ecuador
    _sql(
        motor,
        "INSERT INTO Boveda.NovedadCajero (IdNovedad, FechaVencimiento, FechaResolucion) "
        "VALUES (9, '2026-12-27 11:00:00.000000', NULL), "
        "(10, '2026-12-29 13:00:00.000000', NULL), "
        "(11, '2026-12-27 11:00:00.000000', '2026-12-28 09:00:00.000000')",
    )
    alertas.ejecutar(AHORA)
    assert _filas(
        motor, "SELECT Referencia, ValorObservado FROM Notificaciones.AlertaNegocio"
    ) == [("NOVEDAD:9", 2)]


def test_avisa_que_falta_el_calendario_del_anio_siguiente(motor, monkeypatch):
    _activar(motor, "CALENDARIO_POR_VENCER")
    ultima: date | None = date(2027, 2, 28)
    monkeypatch.setattr(alertas, "ultima_fecha", lambda _c: ultima)

    def evaluar(dias: int) -> list[tuple]:
        alertas.ejecutar(AHORA + timedelta(days=dias))
        return _filas(
            motor,
            "SELECT Referencia, ValorObservado, Vigente FROM Notificaciones.AlertaNegocio",
        )

    # El 29 de diciembre faltan 61 días; al siguiente, 60
    assert evaluar(0) == []
    assert evaluar(1) == [("CALENDARIO:2028", 60, 1)]
    with motor.connect() as conn:
        assert alertas._descripciones(conn, {"CALENDARIO:2028"}) == {
            "CALENDARIO:2028": "Falta generar el calendario contable de 2028"
        }
    # Se generó el año: la alerta deja de estar vigente
    ultima = date(2028, 12, 31)
    assert evaluar(2) == [("CALENDARIO:2028", 60, 0)]
    # Una cooperativa sin calendario todavía no avisa
    ultima = None
    assert len(evaluar(3)) == 1


def test_poliza_por_caducar_dentro_de_los_dias_de_anticipacion():
    dia = date(2026, 12, 29)
    polizas = [(1, dia + timedelta(days=n)) for n in (20, 30)]
    polizas += [(2, dia + timedelta(days=40)), (3, dia - timedelta(days=1))]
    hallazgos = alertas.polizas_por_caducar(polizas, Decimal(30), dia)
    assert [(h.referencia, h.valor) for h in hallazgos] == [
        ("POLIZA:1", 20),
        ("POLIZA:1", 30),
    ]
    assert not reglas.CATALOGO["POLIZA_POR_CADUCAR"].con_fuente


def test_el_fallo_de_una_regla_no_impide_las_demas(motor, monkeypatch, caplog):
    _activar(motor, "SALDO_NEGATIVO")
    _activar(motor, "SALDO_BOVEDA_BAJO")
    _sql(motor, "INSERT INTO Cuentas.Cuenta (IdCuenta, Saldo) VALUES (12, -10)")

    def falla(*_a):
        raise RuntimeError("dato privado")

    monkeypatch.setitem(alertas._CONDICIONES, "SALDO_BOVEDA_BAJO", falla)
    trazas: list[str] = []
    monkeypatch.setattr(
        alertas.logger, "warning", lambda *_a: trazas.append(alertas.trace_id())
    )
    with en_traza("traza-del-fallo"):
        conteo = alertas.ejecutar(AHORA)
    # `errores` deja la ejecución como Parcial en el ejecutor común
    assert (conteo.procesados, conteo.modificados, conteo.errores) == (1, 1, 1)
    assert [f[0] for f in _abiertas(motor)] == ["CUENTA:12"]
    assert trazas == ["traza-del-fallo"]
    # La fallida no avanza: se reintenta en la próxima corrida
    assert _filas(
        motor,
        "SELECT Codigo FROM Notificaciones.ReglaNegocio "
        "WHERE Activa = 1 AND UltimaEvaluacionUtc IS NULL",
    ) == [("SALDO_BOVEDA_BAJO",)]


@pytest.mark.parametrize(
    "usuario,cargo", [(BAJA, None), (None, CARGO_VACIO), (None, CARGO_VENCIDO)]
)
def test_responsable_inactivo_no_impide_la_alerta_y_queda_en_el_log(
    motor, caplog, usuario, cargo
):
    _activar(motor, "SALDO_NEGATIVO", usuario=usuario, cargo=cargo)
    _sql(motor, "INSERT INTO Cuentas.Cuenta (IdCuenta, Saldo) VALUES (12, -10)")
    with caplog.at_level(logging.WARNING, logger=alertas.logger.name):
        assert alertas.ejecutar(AHORA).errores == 0
    assert len(_abiertas(motor)) == 1
    assert [r.getMessage() for r in caplog.records] == [
        "regla de negocio SALDO_NEGATIVO: su responsable ya no está activo"
    ]


# --- Cambio de una regla: dos personas ---------------------------------------------


def _actor(id_: int, *roles: str, permisos: tuple[str, ...] = ()) -> Actor:
    sujeto = f"user_{id_}"
    return Actor(sujeto, "org_1", sujeto, id_, roles, frozenset(permisos), ("001",))


SOLICITANTE = _actor(ADMIN, "ADMIN", permisos=("parametros:aprobar",))
APROBADOR = _actor(OTRA, "SUPERVISOR", permisos=("parametros:aprobar",))
CAMBIO = {
    "umbral": "-5.00",
    "frecuenciaMinutos": 30,
    "idUsuarioResponsable": CAJERO,
    "activa": True,
}


@pytest.fixture
def cola(motor, monkeypatch):
    actores = {a.sujeto: a for a in (SOLICITANTE, APROBADOR)}
    c = servicio.Servicio(motor, motor, registro_inicial(), lambda s, _o: actores[s])
    monkeypatch.setattr(c, "_catalogo", lambda *_a: None)
    monkeypatch.setattr(c, "_bloquear", lambda *_a: None)
    c.eventos = []  # type: ignore[attr-defined]
    monkeypatch.setattr(
        servicio,
        "encolar",
        lambda _conn, codigo, *_a, **_k: c.eventos.append(codigo),  # type: ignore[attr-defined]
    )
    monkeypatch.setattr(servicio.repo, "evento", lambda *_a: None)
    return c


def _solicitar(cola, codigo="SALDO_NEGATIVO", **cambios) -> int:
    return cola.solicitar(
        SOLICITANTE,
        reglas.CODIGO_OPERACION,
        Objetivo(reglas.TIPO_OBJETIVO, codigo, None),
        CAMBIO | cambios,
        HOY,
        ContextoAuditoria(),
    )


def _regla(motor, codigo="SALDO_NEGATIVO") -> tuple[Any, ...]:
    return _filas(
        motor,
        "SELECT Umbral, FrecuenciaMinutos, IdUsuarioResponsable, Activa, Version, "
        f"ModificadoPor FROM Notificaciones.ReglaNegocio WHERE Codigo = '{codigo}'",
    )[0]


def test_rige_cuando_otra_persona_lo_aprueba(motor, cola):
    id_ = _solicitar(cola)
    assert _regla(motor) == (0, 60, None, 0, 1, None)
    cola.aprobar(APROBADOR, id_, None, ContextoAuditoria())
    assert _regla(motor) == (-5, 30, CAJERO, 1, 2, "user_1")
    assert "NOT_REGLA_NEGOCIO_ACTUALIZADA" in cola.eventos


def test_un_responsable_dado_de_baja_antes_de_aprobar_impide_el_cambio(motor, cola):
    id_ = _solicitar(cola)
    _sql(
        motor,
        "UPDATE Organizacion.Usuarios SET Estado = 'Inactivo' WHERE UsuarioID = ?",
        CAJERO,
    )
    with pytest.raises(HTTPException, match="USUARIO_NO_DISPONIBLE"):
        cola.aprobar(APROBADOR, id_, None, ContextoAuditoria())
    assert _regla(motor) == (0, 60, None, 0, 1, None)


def test_un_cambio_aprobado_se_evalua_en_la_proxima_corrida(motor, cola):
    _activar(motor, "SALDO_NEGATIVO")
    alertas.ejecutar(AHORA)
    cola.aprobar(APROBADOR, _solicitar(cola), None, ContextoAuditoria())
    assert alertas.ejecutar(AHORA + timedelta(minutes=5)).procesados == 1


def test_apagar_una_regla_no_congela_sus_alertas(motor, cola):
    _activar(motor, "SALDO_NEGATIVO")
    _sql(
        motor, "INSERT INTO Cuentas.Cuenta (IdCuenta, Saldo) VALUES (12, -10), (13, -9)"
    )
    alertas.ejecutar(AHORA)
    _sql(
        motor,
        "UPDATE Notificaciones.AlertaNegocio SET Estado = 'Atendida' "
        "WHERE Referencia = 'CUENTA:12'",
    )
    id_ = _solicitar(cola, activa=False)
    cola.aprobar(APROBADOR, id_, None, ContextoAuditoria())
    assert _abiertas(motor) == [
        ("CUENTA:12", "Atendida", 0, 1),
        ("CUENTA:13", "Pendiente", 0, 0),
    ]


def test_nadie_aprueba_su_propio_cambio(motor, cola):
    id_ = _solicitar(cola)
    with pytest.raises(HTTPException, match="APROBADOR_ES_SOLICITANTE"):
        cola.aprobar(SOLICITANTE, id_, None, ContextoAuditoria())
    assert _regla(motor)[4] == 1


def test_si_la_regla_cambio_entre_tanto_responde_409(motor, cola):
    id_ = _solicitar(cola)
    _sql(motor, "UPDATE Notificaciones.ReglaNegocio SET Version = 2")
    with pytest.raises(HTTPException, match="SOLICITUD_DESACTUALIZADA") as error:
        cola.aprobar(APROBADOR, id_, None, ContextoAuditoria())
    assert error.value.status_code == 409
    assert _regla(motor)[0] == 0


def test_solo_un_admin_solicita(cola):
    with pytest.raises(HTTPException, match="SIN_PERMISO"):
        cola.solicitar(
            APROBADOR,
            reglas.CODIGO_OPERACION,
            Objetivo(reglas.TIPO_OBJETIVO, "SALDO_NEGATIVO", None),
            CAMBIO,
            HOY,
            ContextoAuditoria(),
        )


@pytest.mark.parametrize(
    "codigo,cambios,estado,error",
    [
        ("POLIZA_POR_CADUCAR", {"umbral": "30"}, 409, "REGLA_SIN_FUENTE"),
        ("SALDO_NEGATIVO", {"umbral": "0.01"}, 422, "UMBRAL_FUERA_DE_RANGO"),
        ("EXCEPCION_VENCIDA", {"umbral": "1.5"}, 422, "UMBRAL_NO_ENTERO"),
        ("SALDO_NEGATIVO", {"idCargoResponsable": 10}, 422, "CONTENIDO_INVALIDO"),
        ("SALDO_NEGATIVO", {"idUsuarioResponsable": None}, 422, "CONTENIDO_INVALIDO"),
        ("SALDO_NEGATIVO", {"version": 9}, 422, "CONTENIDO_INVALIDO"),
        ("SALDO_NEGATIVO", {"idUsuarioResponsable": 4}, 422, "USUARIO_NO_DISPONIBLE"),
        # De otra cooperativa: igual que si no existiera
        ("SALDO_NEGATIVO", {"idUsuarioResponsable": 99}, 422, "USUARIO_NO_DISPONIBLE"),
        *(
            (
                "SALDO_NEGATIVO",
                {"idUsuarioResponsable": None, "idCargoResponsable": c},
                422,
                "CARGO_SIN_OCUPANTE",
            )
            for c in (CARGO_VACIO, CARGO_VENCIDO, 500)
        ),
    ],
)
def test_rechaza_un_cambio_incoherente(motor, cola, codigo, cambios, estado, error):
    with pytest.raises(HTTPException, match=error) as rechazo:
        _solicitar(cola, codigo, **cambios)
    assert rechazo.value.status_code == estado


def test_acepta_un_cargo_ocupado_hoy(cola):
    assert _solicitar(cola, idUsuarioResponsable=None, idCargoResponsable=CARGO)


def test_la_poliza_se_configura_sin_activarla(cola):
    assert _solicitar(cola, "POLIZA_POR_CADUCAR", umbral="15", activa=False)


def test_quien_ocupa_un_cargo_y_que_cargos_ocupa(motor):
    with motor.connect() as conn:
        assert organigrama.ocupantes_de(conn, CARGO) == {CAJERO}
        assert organigrama.ocupantes_de(conn, CARGO_VACIO) == set()
        assert organigrama.ocupantes_de(conn, CARGO_VENCIDO) == set()
        assert organigrama.cargos_de(conn, CAJERO) == {CARGO}
        manana = HOY + timedelta(days=1)
        assert organigrama.cargos_de(conn, CAJERO, manana) == {CARGO_VACIO}
        assert organigrama.cargos_de(conn, BAJA) == set()


# --- API ---------------------------------------------------------------------------


@pytest.fixture
def api(motor):
    def conexion():
        with motor.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    app.dependency_overrides[seguridad] = conexion
    yield TestClient(app)
    app.dependency_overrides.clear()


def _entrar(id_: int, *roles: str) -> None:
    simular_sesion(
        app,
        replace(usuario_con_roles(*roles), id_interno=id_, id_organizacion="org_1"),
    )


@pytest.fixture
def con_alertas(motor):
    for entidad, regla, referencia, usuario, cargo, creada in (
        (1, "SALDO_NEGATIVO", "CUENTA:1", CAJERO, None, "2020-01-01 00:00:00.000000"),
        (1, "SALDO_BOVEDA_BAJO", "BOVEDA:1", None, CARGO, None),
        (1, "SALDO_BOVEDA_BAJO", "BOVEDA:2", None, CARGO_VACIO, None),
        (1, "SALDO_NEGATIVO", "CUENTA:2", OTRA, None, None),
        (2, "SALDO_NEGATIVO", "CUENTA:3", CAJERO, None, None),
    ):
        _sql(
            motor,
            "INSERT INTO Notificaciones.AlertaNegocio (IdEntidad, CodigoRegla, Referencia, "
            "ValorObservado, UmbralAplicado, IdUsuarioResponsable, IdCargoResponsable, "
            "TraceId, CreadaUtc) VALUES (?, ?, ?, -10, 0, ?, ?, 't', "
            "COALESCE(?, strftime('%Y-%m-%d %H:%M:%f000', 'now')))",
            entidad,
            regla,
            referencia,
            usuario,
            cargo,
            creada,
        )


def _referencias(respuesta) -> list[str]:
    assert respuesta.status_code == 200, respuesta.text
    return [i["referencia"] for i in respuesta.json()["items"]]


def test_cada_quien_ve_lo_suyo_y_supervision_todo(api, con_alertas):
    _entrar(CAJERO, "CAJERO")
    respuesta = api.get(f"{URL}/alertas-negocio")
    # Directa y por el cargo que ocupa hoy; no la del cargo que ocupará mañana
    assert _referencias(respuesta) == ["BOVEDA:1", "CUENTA:1"]
    assert respuesta.json()["total"] == 2
    assert respuesta.headers["Cache-Control"] == "no-store"
    for rol in ("ADMIN", "SUPERVISOR"):
        _entrar(ADMIN, rol)
        todas = _referencias(api.get(f"{URL}/alertas-negocio"))
        assert todas == ["CUENTA:2", "BOVEDA:2", "BOVEDA:1", "CUENTA:1"]


# REQ asvs 8.2.2
def test_una_alerta_ajena_responde_igual_que_una_que_no_existe(
    api, con_alertas, caplog
):
    caplog.set_level(logging.WARNING, logger="app.trazas")
    _entrar(CAJERO, "CAJERO")
    assert api.get(f"{URL}/alertas-negocio/1").json() | {"creadaUtc": None} == {
        "idAlerta": 1,
        "codigoRegla": "SALDO_NEGATIVO",
        "nombreRegla": "Cuenta con saldo negativo",
        "referencia": "CUENTA:1",
        # Ya no existe esa cuenta: se muestra sin datos
        "descripcion": "Cuenta",
        "valorObservado": -10,
        "umbralAplicado": 0,
        "unidad": "USD",
        "idUsuarioResponsable": CAJERO,
        "idCargoResponsable": None,
        "nombreResponsable": "Persona 3",
        "estado": "Pendiente",
        "vigente": True,
        "creadaUtc": None,
        "version": 1,
        "historial": [],
        "acciones": ["tomar", "atender"],
    }
    # 3 y 4 son de otras personas, 5 de otra cooperativa y 6 no existe
    for id_ in (3, 4, 5, 6):
        respuesta = api.get(
            f"{URL}/alertas-negocio/{id_}",
            headers={"X-Request-Id": f"traza-{id_}"},
        )
        assert respuesta.status_code == 404
        cuerpo = respuesta.json()
        assert cuerpo["code"] == "ALERTA_NO_ENCONTRADA"
        assert cuerpo["traceId"] == respuesta.headers["X-Request-Id"]
        # El intento queda en el log con quién y por qué
        registrado = caplog.records[-1].getMessage()
        assert "usuario=user_prueba" in registrado
        assert "motivo=ALERTA_NO_ENCONTRADA" in registrado
    _entrar(ADMIN, "ADMIN")
    assert api.get(f"{URL}/alertas-negocio/4").status_code == 200
    assert api.get(f"{URL}/alertas-negocio/5").status_code == 404


@pytest.mark.parametrize(
    "filtro,esperadas",
    [
        ({"regla": "SALDO_NEGATIVO"}, ["CUENTA:2", "CUENTA:1"]),
        ({"estado": "Atendida"}, []),
        ({"idUsuarioResponsable": OTRA}, ["CUENTA:2"]),
        ({"idCargoResponsable": CARGO}, ["BOVEDA:1"]),
        ({"antiguedadDias": 30}, ["CUENTA:1"]),
        ({"abiertas": True, "regla": "SALDO_NEGATIVO"}, ["CUENTA:2", "CUENTA:1"]),
        ({"mias": True}, []),
        ({"page": 2, "pageSize": 3}, ["CUENTA:1"]),
    ],
)
def test_filtros_y_paginas(api, con_alertas, filtro, esperadas):
    _entrar(ADMIN, "SUPERVISOR")
    assert _referencias(api.get(f"{URL}/alertas-negocio", params=filtro)) == esperadas


@pytest.mark.parametrize(
    "ruta,params",
    [
        ("alertas-negocio", {"idEntidad": 2}),
        ("alertas-negocio", {"mias": ["true", "false"]}),
        ("alertas-negocio/pendientes", {"mias": "true"}),
        ("alertas-negocio/responsables", {"q": "a", "page": 1}),
        ("reglas-negocio", {"q": "a"}),
    ],
)
def test_un_parametro_repetido_o_desconocido_se_rechaza(
    api, con_alertas, monkeypatch, ruta, params
):
    _entrar(ADMIN, "ADMIN")
    respuesta = api.get(f"{URL}/{ruta}", params=params)
    assert respuesta.status_code == 400
    assert respuesta.json()["code"] == "PARAMETRO_INVALIDO"
    # Primero se comprueba quién consulta
    simular_sesion(app, replace(usuario_con_roles("CAJERO"), id_interno=None))
    assert api.get(f"{URL}/{ruta}", params=params).status_code == 403


def test_un_filtro_no_amplia_lo_que_ve_un_cajero(api, con_alertas):
    _entrar(CAJERO, "CAJERO")
    pedido = api.get(f"{URL}/alertas-negocio", params={"idUsuarioResponsable": OTRA})
    assert _referencias(pedido) == []


def test_las_reglas_las_ven_admin_y_supervisor(api, motor):
    _entrar(CAJERO, "CAJERO")
    assert api.get(f"{URL}/reglas-negocio").status_code == 403
    _entrar(ADMIN, "SUPERVISOR")
    datos = {r["codigo"]: r for r in api.get(f"{URL}/reglas-negocio").json()}
    assert list(datos) == list(reglas.CATALOGO)
    assert datos["POLIZA_POR_CADUCAR"]["conFuente"] is False
    assert datos["SALDO_NEGATIVO"]["umbralMaximo"] == 0
    assert datos["SALDO_NEGATIVO"]["nombreResponsable"] is None
    _activar(motor, "SALDO_NEGATIVO", usuario=None, cargo=CARGO)
    con_cargo = api.get(f"{URL}/reglas-negocio").json()[0]
    assert con_cargo["nombreResponsable"] == "Jefatura 10"


def test_el_cambio_queda_como_solicitud(api, cola, monkeypatch, motor):
    monkeypatch.setattr(cola_api.identidad, "vigente", lambda *_a: SOLICITANTE)
    app.dependency_overrides[cola_api.servicio] = lambda: cola
    _entrar(ADMIN, "SUPERVISOR")
    ruta = f"{URL}/reglas-negocio/SALDO_NEGATIVO"
    assert api.put(ruta, json=CAMBIO).status_code == 403
    _entrar(ADMIN, "ADMIN")
    respuesta = api.put(ruta, json=CAMBIO)
    assert respuesta.status_code == 202, respuesta.text
    assert respuesta.json()["requiereAprobacion"] is True
    assert _regla(motor)[4] == 1
    # Un campo que no es del contrato no se acepta
    assert api.put(ruta, json=CAMBIO | {"idEntidad": 2}).status_code in (400, 422)
    # Un texto no vale por un booleano; el umbral sí se admite como texto
    for campo, valor in (
        ("activa", "true"),
        ("frecuenciaMinutos", "60"),
        ("idUsuarioResponsable", True),
    ):
        assert api.put(ruta, json=CAMBIO | {campo: valor}).status_code == 400, campo
    assert api.put(f"{URL}/reglas-negocio/OTRA", json=CAMBIO).status_code in (400, 422)


# --- Registro ----------------------------------------------------------------------


def test_la_tarea_esta_registrada_y_un_fallo_la_deja_parcial(motor, monkeypatch):
    assert "NOT_EVALUAR_REGLAS" in registro.TAREAS
    assert registro.CADENCIAS["NOT_EVALUAR_REGLAS"].segundos == 300
    assert catalogo.modulo_de("NOT_EVALUAR_REGLAS") is None
    assert registro.TAREAS["NOT_EVALUAR_REGLAS"].funcion() == ejecutor.Conteo()


def test_la_operacion_coincide_con_su_fila_en_la_base():
    operacion = reglas.OPERACION_REGLA_NEGOCIO
    sql = (
        Path(__file__).resolve().parents[2]
        / "migrations/seguridad/202612292101_not_i04_alertas_negocio.up.sql"
    ).read_text(encoding="utf-8")
    assert f"'{operacion.codigo}'" in sql and f"'{operacion.base}'" in sql
    assert f"'{operacion.permiso_aprobacion}'" in sql and "N'[\"ADMIN\"]'" in sql
    assert f"'{operacion.evento_ejecucion}', 'notificaciones', 'Seguridad', 1" in sql
    assert f"'{alertas_atencion.EVENTO}', 'notificaciones', 'Informativo', 1" in sql
