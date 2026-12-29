"""Cola y tarjetas en LocalDB descartable. WorkOS, custodia y sobre son ficticios."""

import json
import os
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema
from app.core.config.logs import trace_id_actual
from app.modules.aprobaciones import router
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.servicio import Servicio
from app.modules.tarjetas import aprobacion, ciclo, service, tareas
from scripts.recuperar_solicitudes_tarjetas_e610 import recuperar
from tests.sesion import USUARIO, simular_sesion
from tests.tarjetas_hsm import instalar

pytestmark = pytest.mark.skipif(
    os.getenv("E610_LOCALDB") != "1", reason="Requiere SQL Server LocalDB"
)
_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_DSN = r"DRIVER={ODBC Driver 18 for SQL Server};SERVER=(localdb)\MSSQLLocalDB;Trusted_Connection=yes;Encrypt=no;"


def _migrar(cur, base, archivo):
    cur.execute("EXEC sys.sp_set_session_context N'migration_database', ?", base)
    cur.execute((_MIGRACIONES / archivo).read_text(encoding="utf-8"))
    while cur.nextset():
        pass


@pytest.fixture
def bases():
    sufijo = uuid4().hex
    coop, seg = f"LabTarjetaCoop_{sufijo}", f"LabTarjetaSeg_{sufijo}"
    motores = []
    creadas = []
    with pyodbc.connect(_DSN + "DATABASE=master;", autocommit=True, timeout=5) as conn:
        cur = conn.cursor()
        try:
            for base in (coop, seg):
                cur.execute(f"CREATE DATABASE [{base}]")
                creadas.append(base)
                motores.append(
                    create_engine(
                        URL.create(
                            "mssql+pyodbc",
                            query={"odbc_connect": _DSN + f"DATABASE={base};"},
                        ),
                        hide_parameters=True,
                    )
                )
            cur.execute(f"USE [{coop}]")
            for esquema in ("Tarjeta", "Canal"):
                cur.execute(f"CREATE SCHEMA {esquema}")
            cur.execute("""
                CREATE TABLE Tarjeta.Tarjeta (
                    IdTarjeta int PRIMARY KEY, TokenTarjeta varchar(64), NumeroEnmascarado varchar(19),
                    TipoTarjeta varchar(10), NombreTarjeta nvarchar(26), IdCliente int, IdCuenta int, IdProducto int,
                    Estado varchar(20), EsExtension bit, IdTarjetaTitular int NULL, PinAsignado bit,
                    FechaSolicitud date, FechaResolucion datetime2 NULL, FechaEmision date, FechaExpiracion date,
                    IdAgencia char(3), CreadoPor int, MotivoEstado varchar(30) NULL,
                    EntregaVerificadaEn datetime2 NULL, SobreDescargadoEn datetime2 NULL,
                    IdTarjetaReemplazada int NULL
                );
                CREATE TABLE Tarjeta.EnviosTarjeta (IdTarjeta int, RequiereEnvio bit, CodigoSeguimiento varchar(64), DespachadoEn datetime2);
                CREATE TABLE Tarjeta.TransicionEstado (EstadoOrigen varchar(20), EstadoDestino varchar(20));
                CREATE TABLE Tarjeta.TarjetaHis (
                    IdHistorial int IDENTITY PRIMARY KEY, IdTarjeta int, TipoEvento varchar(20),
                    EstadoAnterior varchar(20), EstadoActual varchar(20), Descripcion nvarchar(500),
                    IdCanal int, RealizadoPor int NOT NULL, DireccionIP varchar(45)
                );
                CREATE TABLE Canal.Canal (IdCanal int, CodigoCanal varchar(10));
                INSERT Canal.Canal VALUES (1,'VENT');
                INSERT Tarjeta.TransicionEstado VALUES ('Solicitada','Aprobada'),('Aprobada','Generada'),('Solicitada','Anulada');
                INSERT Tarjeta.Tarjeta
                SELECT Id,'tok_qa','5000 00** **** 1234','Debito',N'CLIENTE QA',2,Id,4,'Solicitada',0,NULL,0,
                       '2026-11-25',NULL,'2026-11-25','2031-11-25','001',11,NULL,NULL,NULL,NULL
                FROM (VALUES (321),(322),(323)) AS f(Id);
            """)
            _migrar(cur, coop, "cooperativa/202611180802_aprobaciones_entrega.up.sql")
            cur.execute("CREATE SCHEMA Organizacion")
            cur.execute(
                "CREATE TABLE Organizacion.Agencia (IdAgencia char(3) PRIMARY KEY)"
            )
            _migrar(cur, coop, "cooperativa/202611172000_parametros_estructura.up.sql")
            for _ in range(2):
                _migrar(cur, coop, "cooperativa/202611271600_tarjetas_ciclo.up.sql")
            for sufijo_sql in ("up", "down", "up", "up"):
                _migrar(
                    cur,
                    coop,
                    f"cooperativa/202611261600_tarjetas_aprobaciones.{sufijo_sql}.sql",
                )
            cur.execute(f"USE [{seg}]")
            cur.execute("CREATE SCHEMA Organizacion")
            cur.execute(
                "CREATE TABLE Organizacion.Usuarios (UsuarioID int PRIMARY KEY, KeyUsuario varchar(64), Estado varchar(12))"
            )
            cur.execute(
                "INSERT Organizacion.Usuarios VALUES (11, 'user_solicitante_qa', 'Activo')"
            )
            for archivo in (
                "seguridad/202611180800_aprobaciones_catalogo.up.sql",
                "seguridad/202611180801_aprobaciones_solicitudes.up.sql",
                "seguridad/202611180804_aprobaciones_tareas.up.sql",
                "cooperativa/202611180802_aprobaciones_entrega.up.sql",
                "seguridad/202611261600_tarjetas_aprobaciones.up.sql",
                "seguridad/202611261600_tarjetas_aprobaciones.down.sql",
                "seguridad/202611261600_tarjetas_aprobaciones.up.sql",
                "seguridad/202611261600_tarjetas_aprobaciones.up.sql",
            ):
                _migrar(cur, seg, archivo)
            cur.execute("ALTER TABLE Sistema.Tarea ADD VentanaEsperadaMin int NULL")
            for sentido in ("up", "down", "up"):
                _migrar(
                    cur, seg, f"seguridad/202611271600_tarjetas_ciclo.{sentido}.sql"
                )
            yield tuple(motores)
        finally:
            for motor in motores:
                motor.dispose()
            cur.execute("USE master")
            for base in reversed(creadas):
                cur.execute(
                    f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
                )
                cur.execute(f"DROP DATABASE [{base}]")


def test_recupera_aprueba_y_rechaza_las_tarjetas_ficticias(bases, monkeypatch):
    coop, seg = bases
    org = "org_tarjetas_qa"
    titular = Actor(
        "user_solicitante_qa",
        org,
        "Solicitante QA",
        11,
        ("ASESOR",),
        frozenset(),
        ("001",),
    )
    supervisor = Actor(
        "user_supervisor_qa",
        org,
        "Supervisor QA",
        12,
        ("SUPERVISOR",),
        frozenset(),
        ("001", "002"),
    )
    personas = {a.sujeto: a for a in (titular, supervisor)}
    cola = Servicio(seg, coop, registro_inicial(), lambda sujeto, _: personas[sujeto])
    memoria = instalar(monkeypatch)
    memoria.custodiar(321)
    sobres = []

    def preparar_sobre(id_tarjeta, _pin, origen):
        sobres.append((id_tarjeta, origen))
        return "qa"

    monkeypatch.setattr(
        service.sobre_pin,
        "obtener_servicio",
        lambda: SimpleNamespace(preparar=preparar_sobre),
    )
    monkeypatch.setattr(aprobacion, "get_engine", lambda _: seg)
    monkeypatch.setattr(
        "app.modules.aprobaciones.lecturas.general.valor", lambda *a: 30
    )
    app = FastAPI()
    app.include_router(router.router, prefix="/api/v1")
    app.dependency_overrides[router.servicio] = lambda: cola

    def iniciar(actor, agencia="001"):
        app.dependency_overrides[router.actual] = lambda: actor
        simular_sesion(
            app,
            replace(
                USUARIO,
                id_usuario=actor.sujeto,
                id_organizacion=org,
                id_interno=actor.id_interno,
                id_agencia=agencia,
                roles=actor.roles,
                permisos=tuple(actor.permisos),
            ),
        )

    primera, segunda = [recuperar(cola, tarjeta, org) for tarjeta in (321, 322)]
    assert [recuperar(cola, tarjeta, org) for tarjeta in (321, 322)] == [
        primera,
        segunda,
    ]
    ruta = "/api/v1/aprobaciones"
    iniciar(titular)
    with TestClient(app) as client:
        propias = client.get(ruta, params={"bandeja": "mias"}).json()["items"]
        assert {f["idObjetivo"] for f in propias} == {"321", "322"}
        assert all(
            f["idAgencia"] == "001"
            and f["solicitante"]["idInterno"] == 11
            and not f["puedeCancelar"]
            for f in propias
        )
        assert (
            client.post(f"{ruta}/{primera}/aprobar", json={}).json()["code"]
            == "APROBADOR_ES_SOLICITANTE"
        )

        iniciar(
            replace(
                supervisor,
                roles=("ADMIN",),
                permisos=frozenset({"tar-solicitar:aprobar"}),
            )
        )
        assert client.get(ruta).json()["total"] == 0
        assert client.get(f"{ruta}/{primera}").status_code == 404
        assert client.post(f"{ruta}/{primera}/aprobar", json={}).status_code == 404
        assert (
            client.post(
                f"{ruta}/{segunda}/rechazar", json={"comentario": "Sin función"}
            ).status_code
            == 404
        )

        iniciar(supervisor, agencia="002")
        assert client.get(ruta).json()["total"] == 0
        assert client.post(f"{ruta}/{primera}/aprobar", json={}).status_code == 404
        iniciar(supervisor)
        pendientes = client.get(ruta).json()["items"]
        assert {f["idObjetivo"] for f in pendientes} == {"321", "322"}
        assert all(f["puedeAprobar"] and f["puedeRechazar"] for f in pendientes)
        aceptada = client.post(f"{ruta}/{primera}/aprobar", json={})
        assert (aceptada.status_code, aceptada.json()) == (
            200,
            {"idSolicitud": primera, "estado": "Ejecutada"},
        )
        rechazada = client.post(
            f"{ruta}/{segunda}/rechazar", json={"comentario": "Rechazo ficticio"}
        )
        assert (rechazada.status_code, rechazada.json()) == (
            200,
            {"idSolicitud": segunda, "estado": "Rechazada"},
        )
        assert client.get(ruta).json()["total"] == 0
        resueltas = client.get(ruta, params={"bandeja": "resueltas"}).json()["items"]
        assert {(f["idObjetivo"], f["estado"]) for f in resueltas} == {
            ("321", "Ejecutada"),
            ("322", "Rechazada"),
        }

        # La caída de una base deja trabajo durable y el reintento aplica el rechazo una sola vez.
        with coop.begin() as conn:
            conn.execute(
                text("UPDATE Tarjeta.Tarjeta SET IdAgencia='002' WHERE IdTarjeta=323")
            )
            aprobacion.programar(conn, 323, titular, "001")
        with monkeypatch.context() as falla:

            def cola_indisponible(*_):
                raise problema(503, "LAB_COLA_INDISPONIBLE", "Fallo simulado.")

            falla.setattr(cola, "solicitar", cola_indisponible)
            assert (
                aprobacion.publicar_al_solicitar(cola, 323, ContextoAuditoria()) is None
            )
        assert aprobacion.reconciliar(cola, org) == (1, 1, 0)
        tercera = recuperar(cola, 323, org)
        assert client.get(f"{ruta}/{tercera}").json()["idAgencia"] == "001"
        with monkeypatch.context() as falla:

            def indisponible(*_):
                raise problema(503, "LAB_INDISPONIBLE", "Fallo simulado.")

            falla.setattr(service, "descartar_solicitud_en_cola", indisponible)
            pendiente = client.post(
                f"{ruta}/{tercera}/rechazar", json={"comentario": "Rechazo recuperable"}
            )
            assert pendiente.json()["code"] == "RECHAZO_PENDIENTE_RECUPERACION"
        assert aprobacion.reconciliar(cola, org) == (1, 1, 0)
        assert aprobacion.reconciliar(cola, org) == (0, 0, 0)

    with coop.connect() as conn:
        assert conn.execute(
            text(
                "SELECT IdTarjeta, Estado, PinAsignado FROM Tarjeta.Tarjeta ORDER BY IdTarjeta"
            )
        ).all() == [
            (321, "Generada", True),
            (322, "Anulada", False),
            (323, "Anulada", False),
        ]
        assert conn.execute(
            text(
                "SELECT IdTarjeta, RealizadoPor, Descripcion FROM Tarjeta.TarjetaHis WHERE TipoEvento='Anulacion' ORDER BY IdTarjeta"
            )
        ).all() == [
            (322, 12, "Rechazo ficticio"),
            (323, 12, "Rechazo recuperable"),
        ]
        assert (
            conn.execute(
                text(
                    "SELECT COUNT(*) FROM Seguridad.AprobacionAplicada WHERE CodigoTransaccion='TAR-SOLICITAR'"
                )
            ).scalar_one()
            == 1
        )
    assert sobres == [(321, "Aprobacion")]
    assert memoria.pines[321]["requiere_cambio"] and 322 not in memoria.pines

    for motor, carpeta in ((coop, "cooperativa"), (seg, "seguridad")):
        sql = (
            _MIGRACIONES / carpeta / "202611261600_tarjetas_aprobaciones.down.sql"
        ).read_text(encoding="utf-8")
        with pytest.raises(DBAPIError, match="57721"), motor.begin() as conn:
            conn.exec_driver_sql(
                "DECLARE @base sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_database', @base;"
            )
            conn.exec_driver_sql(sql)


def test_e611_ventana_por_agencia_y_tareas_repetibles(bases, monkeypatch):
    coop, seg = bases
    fecha = date(2026, 11, 27)
    monkeypatch.setattr(ciclo, "hoy", lambda: fecha)
    with seg.connect() as conn:
        assert conn.execute(
            text(
                "SELECT Codigo FROM Sistema.Tarea WHERE Codigo LIKE 'TAR[_]%' AND Estado='A' ORDER BY Codigo"
            )
        ).scalars().all() == ["TAR_ANULAR_NO_RETIRADAS", "TAR_VENCER"]
    with coop.begin() as conn:
        conn.exec_driver_sql("""
            UPDATE Tarjeta.Tarjeta SET Estado='Activa', FechaExpiracion='2026-12-27' WHERE IdTarjeta=321;
            UPDATE Tarjeta.Tarjeta SET Estado='Bloqueada', FechaExpiracion='2026-11-26', MotivoEstado='ROBO' WHERE IdTarjeta=322;
            UPDATE Tarjeta.Tarjeta SET Estado='Generada', FechaEmision='2026-10-01' WHERE IdTarjeta=323;
            INSERT Tarjeta.EnviosTarjeta (IdTarjeta, RequiereEnvio, CodigoSeguimiento, DespachadoEn)
              VALUES (323,1,'QA',SYSUTCDATETIME());
        """)
        primera = service.listar_por_renovar(conn, "001", 1, 20)
        assert [fila.id_tarjeta for fila in primera.items] == [321]
        assert primera.total == 1
        assert service.listar_por_renovar(conn, "001", 2, 20).total == 1
        assert service.listar_por_renovar(conn, "002", 1, 20).total == 0
        assert tareas.vencer_tarjetas(conn, fecha) == [322]
        assert tareas.anular_tarjetas_no_retiradas(conn, date(2026, 10, 28)) == 0
        conn.execute(text("DELETE FROM Tarjeta.EnviosTarjeta WHERE IdTarjeta=323"))
        assert tareas.anular_tarjetas_no_retiradas(conn, date(2026, 10, 28)) == 1
        assert tareas.vencer_tarjetas(conn, fecha) == []
        assert tareas.anular_tarjetas_no_retiradas(conn, date(2026, 10, 28)) == 0
        assert conn.execute(
            text(
                "SELECT IdTarjeta, EstadoActual FROM Tarjeta.TarjetaHis ORDER BY IdTarjeta"
            )
        ).all() == [(322, "Vencida"), (323, "Anulada")]


def test_baja_anula_y_audita_tarjetas_pendientes_y_concilia_sus_solicitudes(bases):
    coop, seg = bases
    org = "org_tarjetas_qa"
    actor = Actor(
        "user_solicitante_qa",
        org,
        "Solicitante QA",
        11,
        ("ASESOR",),
        frozenset(),
        ("001",),
    )
    cola = Servicio(seg, coop, registro_inicial(), lambda _sujeto, _org: actor)
    with coop.begin() as conn:
        aprobacion.programar(conn, 321, actor, "001")
        aprobacion.programar(conn, 322, actor, "001")
        conn.exec_driver_sql("""
            UPDATE Tarjeta.Tarjeta SET Estado='Generada' WHERE IdTarjeta=323;
            INSERT Tarjeta.Tarjeta
                (IdTarjeta, IdCliente, TipoTarjeta, Estado, IdAgencia, EntregaVerificadaEn)
            VALUES (324,2,'Debito','Activa','001',NULL),
                   (325,3,'Debito','Solicitada','001',NULL),
                   (326,2,'Debito','Aprobada','001',NULL),
                   (327,2,'Debito','Generada','001',SYSUTCDATETIME()),
                   (328,2,'Debito','Inactiva','001',NULL);
        """)
    id_aprobacion = aprobacion.publicar(cola, 321, ContextoAuditoria())
    # Simula una publicación confirmada en SeguridadDB sin su acuse local.
    with coop.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE Tarjeta.SolicitudAprobacionPendiente SET IdSolicitud=NULL WHERE IdTarjeta=321"
        )

    with pytest.raises(RuntimeError, match="revertir baja"), coop.begin() as conn:
        service.anular_por_baja_cliente(conn, 2, 11, 99, "192.0.2.30")
        raise RuntimeError("revertir baja")
    with coop.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT Estado FROM Tarjeta.Tarjeta WHERE IdTarjeta=321"
            ).scalar_one()
            == "Solicitada"
        )
        assert (
            conn.exec_driver_sql("SELECT COUNT(*) FROM Tarjeta.TarjetaHis").scalar_one()
            == 0
        )
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Auditoria.EventoPendiente WHERE CodigoEvento='TAR_ANULADA_BAJA_CLIENTE'"
            ).scalar_one()
            == 0
        )

    token = trace_id_actual.set("traza-baja-qa")
    try:
        with coop.begin() as conn:
            service.anular_por_baja_cliente(conn, 2, 11, 99, "192.0.2.30")
            service.anular_por_baja_cliente(conn, 2, 11, 99, "192.0.2.30")
    finally:
        trace_id_actual.reset(token)

    with coop.connect() as conn:
        assert conn.exec_driver_sql(
            "SELECT IdTarjeta, Estado FROM Tarjeta.Tarjeta ORDER BY IdTarjeta"
        ).all() == [
            (321, "Anulada"),
            (322, "Anulada"),
            (323, "Anulada"),
            (324, "Activa"),
            (325, "Solicitada"),
            (326, "Anulada"),
            (327, "Generada"),
            (328, "Inactiva"),
        ]
        assert conn.exec_driver_sql("""
            SELECT IdTarjeta, EstadoAnterior, EstadoActual, Descripcion, RealizadoPor
            FROM Tarjeta.TarjetaHis ORDER BY IdTarjeta
        """).all() == [
            (321, "Solicitada", "Anulada", "BAJA_CLIENTE", 11),
            (322, "Solicitada", "Anulada", "BAJA_CLIENTE", 11),
            (323, "Generada", "Anulada", "BAJA_CLIENTE", 11),
            (326, "Aprobada", "Anulada", "BAJA_CLIENTE", 11),
        ]
        eventos = [
            json.loads(fila)
            for fila in conn.exec_driver_sql("""
                SELECT Contenido FROM Auditoria.EventoPendiente
                WHERE CodigoEvento='TAR_ANULADA_BAJA_CLIENTE'
            """).scalars()
        ]
    assert sorted(e["idObjetivo"] for e in eventos) == ["321", "322", "323", "326"]
    assert all(
        e["idSolicitud"] == 99 and e["correlacion"] == "traza-baja-qa" for e in eventos
    )

    assert aprobacion.reconciliar(cola, org) == (2, 2, 0)
    assert aprobacion.reconciliar(cola, org) == (0, 0, 0)
    with seg.connect() as conn:
        assert conn.execute(
            text(
                "SELECT IdSolicitud, Estado, CodigoError FROM Seguridad.SolicitudAprobacion"
            )
        ).all() == [(id_aprobacion, "Cancelada", "BAJA_CLIENTE")]


def test_catalogo_de_baja_repetible_y_protege_evidencia(bases):
    _, seg = bases
    ruta = _MIGRACIONES / "seguridad" / "202612012110_tarjetas_baja_evento"
    subir = ruta.with_suffix(".up.sql").read_text(encoding="utf-8")
    bajar = ruta.with_suffix(".down.sql").read_text(encoding="utf-8")
    with seg.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Auditoria.TipoEvento (
                CodigoEvento varchar(100) NOT NULL PRIMARY KEY,
                Modulo varchar(30) NOT NULL,
                Severidad varchar(12) NOT NULL,
                EnTransaccion bit NOT NULL,
                Estado char(1) NOT NULL DEFAULT ('A')
            );
            CREATE TABLE Auditoria.Auditoria (CodigoEvento varchar(100));
            DECLARE @base sysname = DB_NAME();
            EXEC sys.sp_set_session_context N'migration_database', @base;
        """)
        conn.exec_driver_sql(subir)
        conn.exec_driver_sql(subir)
        assert conn.exec_driver_sql("""
            SELECT CodigoEvento, Modulo, Severidad, EnTransaccion
            FROM Auditoria.TipoEvento
        """).all() == [("TAR_ANULADA_BAJA_CLIENTE", "tarjetas", "Sensible", True)]
        conn.exec_driver_sql(bajar)
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Auditoria.TipoEvento"
            ).scalar_one()
            == 0
        )
        conn.exec_driver_sql(subir)
        conn.exec_driver_sql("""
            INSERT Auditoria.Auditoria (CodigoEvento) VALUES ('TAR_ANULADA_BAJA_CLIENTE')
        """)
    with pytest.raises(DBAPIError, match="57723"), seg.begin() as conn:
        conn.exec_driver_sql("""
            DECLARE @base sysname = DB_NAME();
            EXEC sys.sp_set_session_context N'migration_database', @base;
        """)
        conn.exec_driver_sql(bajar)
    with seg.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Auditoria.TipoEvento"
            ).scalar_one()
            == 1
        )
