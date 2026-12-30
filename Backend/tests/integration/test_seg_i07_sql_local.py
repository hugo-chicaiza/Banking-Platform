"""SEG-032. SQL Server localhost con base efímera, sin credenciales externas."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from fastapi import Response
from sqlalchemy import create_engine, text

from app.core.database import entidad
from app.core.security import exportaciones as exp
from app.core.security.audit import cambios_json
from app.core.security.auth import Usuario

pytestmark = pytest.mark.skipif(
    os.getenv("SEG_I07_SQL") != "1", reason="SQL Server local"
)


@pytest.fixture
def laboratorio():
    nombre = "SegI07_" + uuid4().hex

    def conectar(base):
        return pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;Trusted_Connection=yes;TrustServerCertificate=yes;DATABASE="
            + base,
            autocommit=base == "master",
        )

    admin = conectar("master")
    admin.execute(f"CREATE DATABASE [{nombre}]")
    motor = create_engine("mssql+pyodbc://", creator=lambda: conectar(nombre))
    try:
        with motor.begin() as c:
            c.exec_driver_sql("CREATE SCHEMA Seguridad")
            c.exec_driver_sql("CREATE SCHEMA Auditoria")
            c.exec_driver_sql("""
            CREATE TABLE Auditoria.TipoEvento(CodigoEvento varchar(100) PRIMARY KEY,Modulo varchar(50),Severidad varchar(20),EnTransaccion bit);
            CREATE TABLE Auditoria.ReglaAlerta(IdEntidad smallint,Codigo varchar(50),Nombre nvarchar(150),Descripcion nvarchar(300),CodigoEvento varchar(100),FiltroResultado varchar(30),FiltroTexto varchar(50),CantidadMinima int,VentanaMinutos int,AgruparPor varchar(20),Estado char,PRIMARY KEY(IdEntidad,Codigo));
            CREATE TABLE Auditoria.Auditoria(IdEntidad smallint,UsuarioID int,CodigoEvento varchar(100),Cambios nvarchar(max),FechaHoraUTC datetime2 DEFAULT SYSUTCDATETIME());
            DECLARE @db sysname=DB_NAME();
            EXEC sys.sp_set_session_context N'migration_database',@db;
            """)
            carpeta = Path(__file__).resolve().parents[2] / "migrations/seguridad"
            for script in sorted(
                carpeta.glob("20261118080[012]_aprobaciones_*.up.sql")
            ):
                c.exec_driver_sql(script.read_text(encoding="utf8"))
            c.exec_driver_sql(
                """ALTER TABLE Seguridad.SolicitudAprobacion ADD IdEntidad smallint NOT NULL DEFAULT CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))"""
            )
            c.exec_driver_sql(
                """CREATE FUNCTION Seguridad.filtro(@e smallint) RETURNS TABLE WITH SCHEMABINDING AS RETURN SELECT 1 ok WHERE @e=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))"""
            )
            c.exec_driver_sql("""CREATE SECURITY POLICY Seguridad.aislar
            ADD FILTER PREDICATE Seguridad.filtro(IdEntidad) ON Auditoria.Auditoria,
            ADD BLOCK PREDICATE Seguridad.filtro(IdEntidad) ON Auditoria.Auditoria AFTER INSERT,
            ADD FILTER PREDICATE Seguridad.filtro(IdEntidad) ON Seguridad.SolicitudAprobacion,
            ADD FILTER PREDICATE Seguridad.filtro(IdEntidad) ON Auditoria.ReglaAlerta WITH(STATE=ON)""")
            c.exec_driver_sql("""
            ALTER TABLE Auditoria.ReglaAlerta ADD FechaActualizacionUTC datetime2 DEFAULT SYSUTCDATETIME();
            CREATE TABLE Auditoria.Alerta(IdAlerta int IDENTITY,CodigoRegla varchar(50),ValorGrupo varchar(50),InicioVentanaUTC datetime2,FinVentanaUTC datetime2,PrimerEventoId int,UltimoEventoId int,CantidadEventos int);
            CREATE TABLE Auditoria.AlertaEvento(IdAlerta int, AuditoriaID int);
            """)
            # Proyección local del relevo sobre la cola E0-08. No requiere el directorio externo.
            c.exec_driver_sql("""CREATE VIEW Auditoria.vw_Bitacora AS
            SELECT ROW_NUMBER() OVER(ORDER BY IdEvento) AuditoriaID,
              JSON_VALUE(Contenido,'$.idInterno') UsuarioID, CodigoEvento, CodigoEvento NombreAccion,
              JSON_VALUE(Contenido,'$.resultado') Resultado, '127.0.0.1' DireccionIP,
              '001' IdAgencia, '' Descripcion, FechaCreacionUTC FechaHoraUTC
            FROM Auditoria.EventoPendiente""")
            sql = (
                Path(__file__).resolve().parents[2]
                / "migrations/seguridad/202612291500_seg_i07_exportaciones.up.sql"
            ).read_text(encoding="utf8")
            reversa = (
                carpeta / "202612291500_seg_i07_exportaciones.down.sql"
            ).read_text(encoding="utf8")
            for e in (1, 2, 1):
                c.execute(
                    text("EXEC sys.sp_set_session_context N'IdEntidad',:e"), {"e": e}
                )
                c.exec_driver_sql(sql)
                assert c.scalar(text("SELECT COUNT(*) FROM Auditoria.ReglaAlerta")) == 2
            c.exec_driver_sql(reversa)
            assert (
                c.scalar(
                    text("SELECT COUNT(*) FROM Auditoria.ReglaAlerta WHERE Estado='A'")
                )
                == 0
            )
            c.exec_driver_sql(sql)
            assert (
                c.scalar(
                    text("SELECT COUNT(*) FROM Auditoria.ReglaAlerta WHERE Estado='A'")
                )
                == 2
            )
        entidad.instalar_contexto(motor)
        yield motor
    finally:
        motor.dispose()
        admin.execute(
            f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
        )
        admin.execute(f"DROP DATABASE [{nombre}]")
        admin.close()


def test_fraccionamiento_concurrencia_y_consumo(laboratorio, monkeypatch):
    # REQ cruce K-SEG-15
    # REQ asvs 2.3.5
    # REQ cruce K-DES-07
    # REQ asvs 15.4.1
    # REQ asvs 15.4.2
    motor = laboratorio
    monkeypatch.setattr(exp, "get_engine", lambda _: motor)

    def registrar(conn, evento):
        conn.execute(
            text(
                """INSERT Auditoria.Auditoria(IdEntidad,UsuarioID,CodigoEvento,Cambios) VALUES(:e,:actor,:codigo,:cambios)"""
            ),
            {
                "e": entidad.id_actual(),
                "actor": evento.usuario,
                "codigo": evento.accion,
                "cambios": cambios_json(evento.cambios),
            },
        )

    from fastapi import HTTPException

    from app.modules.aprobaciones import router
    from app.modules.aprobaciones.auditoria import ContextoAuditoria
    from app.modules.aprobaciones.identidad import Actor
    from app.modules.aprobaciones.manejadores import registro_inicial
    from app.modules.aprobaciones.servicio import Servicio

    solicitante = Actor(
        "u", "org", "Persona", 7, ("ADMIN",), frozenset({"org-exportar"}), ("001",)
    )
    supervisor = Actor(
        "v",
        "org",
        "Supervisor",
        8,
        ("SUPERVISOR",),
        frozenset({"seg-exportar-aprobar"}),
        ("001",),
    )
    cola = Servicio(
        motor,
        motor,
        registro_inicial(),
        resolver=lambda sujeto, org: solicitante if sujeto == "u" else supervisor,
    )
    monkeypatch.setattr(router, "actual", lambda _: solicitante)
    monkeypatch.setattr(router, "servicio", lambda: cola)
    monkeypatch.setattr(exp, "registrar_en_transaccion", registrar)
    contexto = ContextoAuditoria("sid", "127.0.0.1")

    def descargar(e, actor=7, filas=500):
        with entidad.en_entidad(entidad.Entidad(e)):
            u = Usuario(
                "u",
                "sid",
                "org",
                "Prueba",
                "",
                ("ADMIN",),
                ("org-exportar",),
                id_interno=actor,
            )
            return exp.controlar(u, "", "clientes", "CSV", filas, ["prueba"])

    with ThreadPoolExecutor(2) as pool:
        resultados = list(pool.map(descargar, [1, 1]))
    assert resultados.count("") == 1
    assert [r.status_code for r in resultados if isinstance(r, Response)] == [202]
    assert descargar(2) == ""
    assert descargar(1, 8) == ""
    # REQ cruce K-SEG-16
    # REQ asvs 2.4.1
    # REQ asvs 2.4.2
    with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as c:
        c.exec_driver_sql(
            "UPDATE Auditoria.Auditoria SET FechaHoraUTC=SYSUTCDATETIME() WHERE UsuarioID=8"
        )
    with pytest.raises(HTTPException) as exceso:
        descargar(1, 8, filas=1)
    assert exceso.value.status_code == 429
    with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as c:
        c.exec_driver_sql(
            "UPDATE Auditoria.Auditoria SET FechaHoraUTC=DATEADD(day,-2,SYSUTCDATETIME()) WHERE UsuarioID=8"
        )
    assert descargar(1, 8, filas=999) == ""
    with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as c:
        assert c.scalar(text("SELECT COUNT(*) FROM Auditoria.Auditoria")) == 3
    with entidad.en_entidad(entidad.Entidad(1)):
        with pytest.raises(HTTPException) as denegada:
            cola.aprobar(solicitante, 1, None, contexto)
        assert denegada.value.status_code == 403
        cola.resolver(supervisor, 1, "Rechazada", "Sin justificación", contexto)
        assert isinstance(descargar(1), Response)
        cola.aprobar(supervisor, 2, None, contexto)
        with motor.connect() as c:
            eventos = set(
                c.scalars(text("SELECT CodigoEvento FROM Auditoria.EventoPendiente"))
            )
            assert {"SEG_EXPORT_APROBADA", "SEG_EXPORT_RECHAZADA"} <= eventos
        from app.modules.auditoria.alertas import evaluar_alertas

        with motor.begin() as c:
            assert evaluar_alertas(c).modificados == 2
            assert evaluar_alertas(c).modificados == 0
    marca = descargar(1)
    assert isinstance(marca, str) and len(marca) == 32
    assert isinstance(descargar(1), Response)
    masiva = descargar(2, filas=1000)
    assert isinstance(masiva, Response) and masiva.status_code == 202
    with entidad.en_entidad(entidad.Entidad(2)):
        cola.aprobar(supervisor, 4, None, contexto)
    with ThreadPoolExecutor(2) as pool:
        carreras = list(pool.map(lambda _: descargar(2, filas=1000), range(2)))
    assert sum(isinstance(r, str) and len(r) == 32 for r in carreras) == 1
    assert [r.status_code for r in carreras if isinstance(r, Response)] == [202]


@pytest.mark.parametrize("formato", ["csv", "pdf"])
def test_corte_real_bitacora(laboratorio, monkeypatch, formato):
    """SQL Server aislado. La aprobación y las lecturas añaden filas al propio informe."""
    import json
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta
    from io import BytesIO

    from fastapi import HTTPException, Request
    from pypdf import PdfReader

    from app.core.security import audit
    from app.core.trazabilidad import en_traza
    from app.modules.aprobaciones import router
    from app.modules.aprobaciones.auditoria import ContextoAuditoria
    from app.modules.aprobaciones.identidad import Actor
    from app.modules.aprobaciones.manejadores import registro_inicial
    from app.modules.aprobaciones.servicio import Servicio
    from app.modules.auditoria import router as api
    from app.modules.auditoria import service
    from app.modules.auditoria.schemas import FiltrosExportacion

    motor = laboratorio
    with motor.begin() as c:
        c.exec_driver_sql("CREATE SCHEMA Organizacion")
        c.exec_driver_sql(
            "CREATE TABLE Organizacion.Usuarios(UsuarioID int,Nombres nvarchar(20),Apellidos nvarchar(20))"
        )
        c.exec_driver_sql(
            "ALTER TABLE Auditoria.Auditoria ADD AuditoriaID int IDENTITY, IdCorrelacion varchar(64)"
        )
        c.exec_driver_sql("""ALTER VIEW Auditoria.vw_Bitacora AS
         SELECT AuditoriaID,NULL IdEvento,CodigoEvento,CodigoEvento NombreAccion,FechaHoraUTC,
         FechaHoraUTC FechaHora,UsuarioID,'001' IdAgencia,'WEB' Canal,'127.0.0.1' DireccionIP,
         'Exitoso' Resultado,NULL TipoObjetivo,NULL TablaAfectada,NULL IdObjetivo,NULL IDRegistro,
         IdCorrelacion,CodigoEvento Descripcion,0 FormatoAnterior FROM Auditoria.Auditoria""")
        c.exec_driver_sql(
            "CREATE VIEW Auditoria.vw_EventoDetalle AS SELECT AuditoriaID, Cambios Contenido FROM Auditoria.Auditoria"
        )
    solicitante = Actor(
        "u", "org", "Persona", 7, ("ADMIN",), frozenset({"org-exportar"}), ("001",)
    )
    supervisor = Actor(
        "v",
        "org",
        "Supervisor",
        8,
        ("SUPERVISOR",),
        frozenset({"seg-exportar-aprobar"}),
        ("001",),
    )
    cola = Servicio(
        motor,
        motor,
        registro_inicial(),
        resolver=lambda sujeto, org: solicitante if sujeto == "u" else supervisor,
    )
    monkeypatch.setattr(router, "actual", lambda _: solicitante)
    monkeypatch.setattr(router, "servicio", lambda: cola)
    monkeypatch.setattr(exp, "get_engine", lambda _: motor)
    monkeypatch.setattr(service.general, "valor", lambda *_: 31)
    monkeypatch.setattr(api.pdf_tool, "institucion_actual", lambda _: "Prueba")

    def registrar(c, evento):
        from app.core.trazabilidad import trace_id

        c.execute(
            text("""INSERT Auditoria.Auditoria(IdEntidad,UsuarioID,CodigoEvento,Cambios,IdCorrelacion)
          VALUES(:e,:actor,:codigo,:datos,:traza)"""),
            {
                "e": entidad.id_actual(),
                "actor": evento.usuario,
                "codigo": evento.accion,
                "datos": cambios_json(evento.cambios),
                "traza": trace_id(),
            },
        )

    monkeypatch.setattr(exp, "registrar_en_transaccion", registrar)
    monkeypatch.setattr(audit, "registrar_en_transaccion", registrar)
    u = Usuario(
        "u",
        "sid",
        "org",
        "Prueba",
        "",
        ("ADMIN",),
        ("org-exportar",),
        id_interno=7,
        id_agencia="001",
    )
    nuevo = replace(u, id_sesion="otra")
    peticion = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 0)})
    hoy = datetime.now(UTC).date()
    filtros = FiltrosExportacion(
        desde=hoy - timedelta(days=1), hasta=hoy, formato=formato
    )
    with entidad.en_entidad(entidad.Entidad(1)), en_traza("solicitud"):
        previo = "CSV" if formato == "pdf" else "PDF"
        assert exp.controlar(u, "", "otro", previo, 500, []) == ""
        with motor.begin() as c:
            c.exec_driver_sql("""INSERT Auditoria.Auditoria(IdEntidad,UsuarioID,CodigoEvento)
               SELECT TOP(499) 1,7,'ORIGINAL' FROM sys.all_objects""")
        with motor.connect() as c:
            r = api.exportar_eventos(filtros, peticion, c, c, u)
            assert r.status_code == 202
            id_ = json.loads(bytes(r.body))["idSolicitud"]
        with motor.connect() as c:
            contenido = json.loads(
                c.scalar(text("SELECT Contenido FROM Seguridad.SolicitudAprobacion"))
            )
            assert len(contenido["cambio"]["corte"]["ids"]) == 500
            assert "corte" not in contenido["despues"]
            assert "ORIGINAL" not in str(contenido)
            assert (
                c.scalar(
                    text(
                        "SELECT JSON_VALUE(Contenido,'$.correlacion') FROM Auditoria.EventoPendiente WHERE CodigoEvento='APR_SOLICITUD_CREADA'"
                    )
                )
                == "solicitud"
            )
        cola.aprobar(supervisor, id_, None, ContextoAuditoria("otro", "", "aprobacion"))
        with motor.begin() as c:
            c.exec_driver_sql("""INSERT Auditoria.Auditoria(IdEntidad,UsuarioID,CodigoEvento)
              SELECT 1,8,CodigoEvento FROM Auditoria.EventoPendiente""")
            assert c.scalar(text("SELECT COUNT(*) FROM Auditoria.Auditoria")) > 500
        with motor.connect() as c:
            assert (
                api.estado_exportacion(id_, peticion, c, nuevo).estado == "disponible"
            )
            assert (
                api.estado_exportacion(
                    id_, peticion, c, replace(nuevo, id_agencia="002")
                ).estado
                == "incompatible"
            )
            for ajeno in (
                replace(nuevo, id_interno=8),
                replace(nuevo, id_organizacion="otra"),
                replace(nuevo, id_usuario="otro"),
            ):
                with pytest.raises(HTTPException) as exc:
                    api.estado_exportacion(id_, peticion, c, ajeno)
                assert exc.value.status_code == 404
        with motor.begin() as c:
            c.exec_driver_sql(
                "UPDATE Auditoria.Auditoria SET CodigoEvento='CAMBIO' WHERE AuditoriaID=2"
            )
        with motor.connect() as c:
            assert (
                api.estado_exportacion(id_, peticion, c, nuevo).estado
                == "contenido_no_reproducible"
            )
            with pytest.raises(HTTPException) as exc:
                api.descargar_exportacion(id_, peticion, c, nuevo)
            assert exc.value.status_code == 409
        with motor.begin() as c:
            c.exec_driver_sql(
                "UPDATE Auditoria.Auditoria SET CodigoEvento='ORIGINAL' WHERE AuditoriaID=2"
            )
        with monkeypatch.context() as m:

            def fallar(*_):
                raise RuntimeError("sin bitácora")

            m.setattr(exp, "registrar_en_transaccion", fallar)
            with (
                motor.connect() as c,
                pytest.raises(RuntimeError, match="sin bitácora"),
            ):
                api.descargar_exportacion(id_, peticion, c, nuevo)
    with (
        entidad.en_entidad(entidad.Entidad(2)),
        motor.connect() as c,
        pytest.raises(HTTPException) as exc,
    ):
        api.estado_exportacion(id_, peticion, c, nuevo)
    assert exc.value.status_code == 404

    def descargar(i):
        with (
            entidad.en_entidad(entidad.Entidad(1)),
            motor.connect() as c,
            en_traza(f"descarga-{i}"),
        ):
            try:
                return api.descargar_exportacion(id_, peticion, c, nuevo)
            except HTTPException as error:
                return error

    with ThreadPoolExecutor(2) as pool:
        resultados = list(pool.map(descargar, [1, 2]))
    assert sorted(r.status_code for r in resultados) == [200, 409]
    archivo = next(bytes(r.body) for r in resultados if isinstance(r, Response))
    texto = (
        archivo.decode()
        if formato == "csv"
        else " ".join(p.extract_text() for p in PdfReader(BytesIO(archivo)).pages)
    )
    assert (
        "SEG-" in texto
        and "ORIGINAL" in texto
        and "APR_SOLICITUD" not in texto
        and "SEG_EXPORT_APROBADA" not in texto
    )
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as c:
        assert api.estado_exportacion(id_, peticion, c, nuevo).estado == "consumida"
        assert c.scalar(text("SELECT COUNT(*) FROM Seguridad.SolicitudAprobacion")) == 1
        assert (
            c.scalar(
                text(
                    "SELECT COUNT(*) FROM Auditoria.Auditoria WHERE CodigoEvento='AUD_EXPORTACION'"
                )
            )
            == 1
        )
        assert (
            c.scalar(
                text(
                    "SELECT COUNT(*) FROM Auditoria.Auditoria WHERE JSON_VALUE(Cambios,'$.solicitud')=:s"
                ),
                {"s": str(id_)},
            )
            == 1
        )
        assert (
            c.scalar(
                text(
                    "SELECT COUNT(DISTINCT IdCorrelacion) FROM Auditoria.Auditoria WHERE IdCorrelacion LIKE 'descarga-%'"
                )
            )
            == 1
        )
