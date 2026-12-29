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
