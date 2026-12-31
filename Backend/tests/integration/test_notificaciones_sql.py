"""NOT-I01 · Migraciones, aislamiento y despacho de avisos en SQL Server real.

Crea una base desechable con las tablas ajenas que usa el módulo y aplica las migraciones
202612281200, 202612281202, 202612290001, 202612292200 y 202612292201. Corre en el workflow "SQL aislado E6" (SQL Server temporal)
o en local con NOT_SQL_LOCAL=1 (instancia por defecto, autenticación de Windows).
"""

import os
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import pytest
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.core.database import entidad
from app.modules.notificaciones import canales, repository, service
from app.modules.notificaciones.modelos import Aviso
from app.modules.notificaciones.schemas import FiltrosEnvios
from scripts import generar_aislamiento as rls

_EN_CI = os.getenv("GITHUB_ACTIONS") == "true" and bool(os.getenv("E6_SQL_CI_PORT"))
pytestmark = pytest.mark.skipif(
    not _EN_CI and os.getenv("NOT_SQL_LOCAL") != "1",
    reason="Requiere SQL Server temporal del workflow E6 o NOT_SQL_LOCAL=1",
)

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_ENVIOS = "cooperativa/202612281200_notificaciones_envios"
_TAREA = "seguridad/202612281202_notificaciones_tarea"
_PLANTILLAS = "cooperativa/202612292200_notificaciones_plantillas"
_APROBACION = "seguridad/202612292201_notificaciones_plantillas"
_ANTERIOR = "cooperativa/202612290001_notificaciones_contacto_anterior"

_AJENAS = """
    CREATE TABLE Clientes.Cliente(
        IdCliente int NOT NULL, IdEntidad smallint NOT NULL,
        TipoCliente varchar(10) NOT NULL DEFAULT 'Natural', Nombres varchar(50),
        Apellidos varchar(50), RazonSocial varchar(50), Estado varchar(15),
        TelefonoCelular varchar(15), Email varchar(100), EmailVerificadoPor int,
        FechaNacimiento date NOT NULL DEFAULT '19900101',
        PRIMARY KEY(IdCliente, IdEntidad));
    INSERT Clientes.Cliente(IdCliente, IdEntidad, Nombres, Apellidos, RazonSocial,
        Estado, TelefonoCelular, Email, EmailVerificadoPor) VALUES
        (11, 1, 'Uno', 'Prueba', NULL, 'Activo', '0991234567', 'uno@example.com', 7),
        (22, 2, 'Dos', 'Prueba', NULL, 'Activo', '0997654321', 'dos@example.com', NULL);
    CREATE TABLE Clientes.ClientesHis(
        IdHistorial int IDENTITY PRIMARY KEY, IdCliente int NOT NULL,
        TipoOperacion char(1), CampoModificado varchar(100), ModificadoPor int,
        DireccionIP varchar(45), FechaModificacion datetime2, Observaciones varchar(500),
        ValorAnterior varchar(500), ValorNuevo varchar(500), IdSolicitud bigint,
        IdEntidad smallint NOT NULL
            DEFAULT (ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1)));
    CREATE TABLE Parametros.Parametro(
        IdParametro int IDENTITY PRIMARY KEY,
        Clave varchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL UNIQUE,
        Modulo varchar(30) NOT NULL, Descripcion nvarchar(250) NOT NULL,
        TipoDato varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL,
        ValorMinimo decimal(18,4), ValorMaximo decimal(18,4),
        EsSensible bit NOT NULL, AdmiteAgencia bit NOT NULL,
        Estado char(1) NOT NULL DEFAULT 'A');
    CREATE TABLE Parametros.ParametroValor(
        IdParametroValor int IDENTITY PRIMARY KEY,
        IdParametro int NOT NULL REFERENCES Parametros.Parametro(IdParametro),
        IdAgencia char(3), Valor nvarchar(500) NOT NULL, VigenciaDesde date NOT NULL,
        VigenciaHasta date, Estado char(1) NOT NULL DEFAULT 'A');
    CREATE TABLE Contabilidad.FechaContable(Fecha date PRIMARY KEY, EsDiaContable bit);
    CREATE TABLE Auditoria.TipoEvento(
        CodigoEvento varchar(50) PRIMARY KEY, Modulo varchar(30), Severidad varchar(20),
        EnTransaccion bit, Estado char(1) DEFAULT 'A');
    CREATE TABLE Auditoria.Bitacora(CodigoEvento varchar(50), NombreAccion varchar(50));
    CREATE TABLE Sistema.Tarea(
        Codigo varchar(40) PRIMARY KEY, Descripcion nvarchar(200), Modulo varchar(30),
        Programacion varchar(60), PermiteManual bit, VentanaEsperadaMin int, Estado char(1));
    CREATE TABLE Seguridad.TransaccionesInterfaz(
        CodigoTransaccion varchar(20) COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
        NombreTransaccion nvarchar(100) NOT NULL, Modulo varchar(30) NOT NULL,
        BaseObjetivo varchar(12) NOT NULL, RolesEjecucion nvarchar(300) NOT NULL,
        PermisoAprobacion varchar(100) NOT NULL, EsSensible bit NOT NULL,
        Estado char(1) NOT NULL);
    CREATE TABLE Seguridad.SolicitudAprobacion(CodigoTransaccion varchar(20));
    CREATE TABLE Sistema.TareaEjecucion(Codigo varchar(40));
    CREATE TABLE Sistema.TareaEntidad(Codigo varchar(40));
"""


def _motor(base: str):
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
def _admin():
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


def _migrar(motor, ruta: str, paso: str) -> None:
    sql = (_MIGRACIONES / f"{ruta}.{paso}.sql").read_text(encoding="utf-8")
    with motor.connect() as conn:
        conn.exec_driver_sql(
            "DECLARE @db sysname = DB_NAME(); "
            "EXEC sys.sp_set_session_context N'migration_database', @db;"
        )
        try:
            conn.exec_driver_sql(sql)
            conn.commit()
        finally:
            # ODBC reutiliza la conexión: con NOCOUNT activo, rowcount sería -1 en otra prueba
            conn.rollback()
            conn.exec_driver_sql("SET NOCOUNT OFF; SET XACT_ABORT OFF;")


@pytest.fixture(scope="module")
def motor():
    base = "LabNOT_" + uuid4().hex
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
                    "Seguridad",
                ):
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql(_AJENAS)
                conn.exec_driver_sql(
                    "CREATE VIEW Auditoria.vw_Bitacora AS "
                    "SELECT CodigoEvento, NombreAccion FROM Auditoria.Bitacora"
                )
                conn.exec_driver_sql(
                    "DECLARE @db sysname = DB_NAME(); "
                    "EXEC sys.sp_set_session_context N'migration_database', @db;"
                )
                conn.exec_driver_sql(rls._base()["00_base.up.sql"])
            # Repetible, y la reversa deja la base como estaba
            for paso in ("up", "up", "down", "down", "up"):
                orden = (_ENVIOS, _TAREA, _ANTERIOR, _PLANTILLAS, _APROBACION)
                for ruta in reversed(orden) if paso == "down" else orden:
                    _migrar(motor, ruta, paso)
            yield motor
        finally:
            admin.exec_driver_sql(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{base}]"
            )


@pytest.fixture(autouse=True)
def _servicio(motor, monkeypatch):
    ajustes = type("A", (), {"app_env": "development"})()
    monkeypatch.setattr(canales, "get_settings", lambda: ajustes)
    monkeypatch.setattr(service, "get_engine", lambda _db: motor)
    monkeypatch.setattr(service, "remitente", lambda _c: "Cooperativa de prueba")
    monkeypatch.setattr(
        service.plantillas_service.organizacion,
        "obtener_entidad",
        lambda _c: {"telefono": "022345678"},
    )


def _aviso(**cambios) -> Aviso:
    datos = {
        "clave": f"RETIRO:{uuid4().hex}",
        "evento": "RETIRO",
        "categoria": "INFORMATIVO",
        "asunto": "Retiro realizado",
        "texto": "Se realizó un retiro de su cuenta.",
        "id_cliente": 11,
    }
    return Aviso(**(datos | cambios))


def _encolar(motor, aviso: Aviso, numero: int = 1) -> int:
    with entidad.en_entidad(entidad.Entidad(numero)), motor.begin() as conn:
        return service.encolar(conn, aviso)


@contextmanager
def _canal_apagado(motor, canal: str):
    params = {"clave": f"NOT_SIMULADOR_{canal}_DISPONIBLE"}
    with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as conn:
        conn.execute(
            text(
                "INSERT Parametros.ParametroValor(IdParametro, Valor, VigenciaDesde) "
                "SELECT IdParametro, 'false', '2020-01-01' "
                "FROM Parametros.Parametro WHERE Clave = :clave"
            ),
            params,
        )
    try:
        yield
    finally:
        with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as conn:
            conn.exec_driver_sql("DELETE Parametros.ParametroValor")


def _detalle(motor, id_envio: int):
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        return service.obtener(conn, id_envio)


def test_sms_apagado_sale_por_correo_y_la_operacion_sigue_aplicada(motor):
    with _canal_apagado(motor, "SMS"):
        with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as conn:
            # La operación de origen y el aviso, en la misma transacción
            conn.exec_driver_sql(
                "UPDATE Clientes.Cliente SET Nombres = 'Operado' WHERE IdCliente = 11"
            )
            id_envio = service.encolar(conn, _aviso())
        service.despachar(entidad.Entidad(1), id_envio)
    envio = _detalle(motor, id_envio)
    assert envio.estado == "Entregado"
    assert [(i.canal, i.resultado) for i in envio.intentos] == [
        *[("SMS", "Fallido")] * 4,
        ("CORREO", "Entregado"),
    ]
    assert all(i.fin_utc and i.fin_utc >= i.inicio_utc for i in envio.intentos)
    assert "uno@example.com" not in envio.model_dump_json()
    assert envio.cliente == "Operado Prueba"


def test_si_la_operacion_se_revierte_no_hay_aviso(motor):
    aviso = _aviso()
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        service.encolar(conn, aviso)
        conn.rollback()
        assert repository.previo(conn, aviso.clave) is None


def test_la_clave_es_unica_por_entidad(motor):
    aviso = _aviso()
    primero = _encolar(motor, aviso)
    assert _encolar(motor, aviso) == primero
    otra = _aviso(clave=aviso.clave, id_cliente=22)
    assert _encolar(motor, otra, 2) != primero


def test_una_entidad_no_ve_ni_despacha_los_avisos_de_otra(motor):
    ajeno = _encolar(motor, _aviso(id_cliente=22), 2)
    hoy = date.today()
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        assert repository.detalle(conn, ajeno) is None
        assert repository.tomar(conn, str(uuid4()), 60, ajeno) is None
        filtros = FiltrosEnvios(hoy - timedelta(days=30), hoy + timedelta(days=1))
        vistos = service.listar(conn, filtros, 1, 100).items
        assert ajeno not in {e.id_envio for e in vistos}
    # Sin entidad en la sesión no se puede escribir
    with (
        entidad.en_entidad(entidad.Entidad(1)),
        motor.connect() as conn,
        pytest.raises(DBAPIError),
    ):
        conn.exec_driver_sql(
            "INSERT Notificaciones.OrdenCanal(IdEntidad, Canal, Prioridad) "
            "VALUES (2, 'SMS', 1)"
        )


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE Notificaciones.Envio SET Texto = UPPER(Texto) WHERE IdEnvio = {id}",
        "UPDATE Notificaciones.Envio SET Estado = 'Pendiente', FinUtc = NULL WHERE IdEnvio = {id}",
        "DELETE Notificaciones.Envio WHERE IdEnvio = {id}",
        "UPDATE Notificaciones.Intento SET Resultado = 'Fallido' WHERE IdEnvio = {id}",
        "DELETE Notificaciones.Intento WHERE IdEnvio = {id}",
    ],
)
def test_la_evidencia_no_se_altera(motor, sql):
    id_envio = _encolar(motor, _aviso())
    service.despachar(entidad.Entidad(1), id_envio)
    assert _detalle(motor, id_envio).estado == "Entregado"
    with (
        entidad.en_entidad(entidad.Entidad(1)),
        motor.connect() as conn,
        pytest.raises(DBAPIError),
    ):
        conn.exec_driver_sql(sql.format(id=id_envio))


def test_el_texto_de_un_aviso_pendiente_tampoco_cambia(motor):
    id_envio = _encolar(motor, _aviso())
    with (
        entidad.en_entidad(entidad.Entidad(1)),
        motor.connect() as conn,
        pytest.raises(DBAPIError, match="contenido"),
    ):
        conn.exec_driver_sql(
            f"UPDATE Notificaciones.Envio SET Texto = UPPER(Texto) WHERE IdEnvio = {id_envio}"
        )


def test_dos_procesos_no_toman_el_mismo_envio(motor):
    id_envio = _encolar(motor, _aviso())
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as uno:
        assert repository.tomar(uno, str(uuid4()), 60, id_envio)
        with motor.connect() as dos:
            assert repository.tomar(dos, str(uuid4()), 60, id_envio) is None
        uno.rollback()


def test_un_aviso_recien_creado_se_puede_tomar_enseguida(motor):
    # ProximoUtc se redondea al milisegundo: no debe quedar en el futuro
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        for _ in range(100):
            id_envio = service.encolar(conn, _aviso())
            assert repository.tomar(conn, str(uuid4()), 60, id_envio)
        conn.rollback()


def test_la_cobranza_espera_fuera_del_calendario(motor):
    # Sin días cargados en el calendario contable, ninguno se da por hábil
    id_envio = _encolar(motor, _aviso(categoria="COBRANZA", relacion="DEUDOR"))
    service.despachar(entidad.Entidad(1), id_envio)
    envio = _detalle(motor, id_envio)
    assert (envio.estado, envio.motivo_no_envio) == ("Pendiente", "FUERA_DE_HORARIO")
    assert envio.intentos == [] and envio.proximo_utc is not None
    assert [(a.motivo, a.hasta_utc) for a in envio.aplazamientos] == [
        ("FUERA_DE_HORARIO", envio.proximo_utc)
    ]
    for cambio in ("UPDATE {t} SET Motivo = 'OTRO'", "DELETE {t}"):
        with (
            entidad.en_entidad(entidad.Entidad(1)),
            motor.connect() as conn,
            pytest.raises(DBAPIError, match="aplazamientos"),
        ):
            conn.exec_driver_sql(cambio.format(t="Notificaciones.Aplazamiento"))


def test_la_cobranza_entregada_conserva_por_que_espero(motor, monkeypatch):
    id_envio = _encolar(motor, _aviso(categoria="COBRANZA", relacion="DEUDOR"))
    service.despachar(entidad.Entidad(1), id_envio)
    # Llega la apertura
    monkeypatch.setattr(service, "_en_horario", lambda *_: True)
    with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE Notificaciones.Envio SET ProximoUtc = SYSUTCDATETIME() "
            f"WHERE IdEnvio = {id_envio}"
        )
    sleep(0.01)
    service.despachar(entidad.Entidad(1), id_envio)
    envio = _detalle(motor, id_envio)
    assert (envio.estado, envio.motivo_no_envio) == ("Entregado", None)
    assert [a.motivo for a in envio.aplazamientos] == ["FUERA_DE_HORARIO"]


def test_la_cobranza_del_dia_y_su_bloqueo_se_consultan(motor):
    with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as conn:
        ahora = repository.ahora(conn)
        assert repository.bloquear_cobranza(conn, 11)
        assert repository.cobranza_del_dia(conn, 1, 11, ahora, ahora) == set()


def test_con_avisos_registrados_la_reversa_se_niega(motor):
    _encolar(motor, _aviso())
    with (
        entidad.en_entidad(entidad.Entidad(1)),
        pytest.raises(DBAPIError, match="avisos registrados"),
    ):
        _migrar(motor, _ENVIOS, "down")
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        activa = conn.exec_driver_sql(
            "SELECT is_enabled FROM sys.security_policies "
            "WHERE name = 'Entidad_Notificaciones'"
        ).scalar()
    assert activa
