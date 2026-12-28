"""Ejecutar con python -m pytest tests/integration/seg_i04_sql_lab.py -s. Solo localhost."""

from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.core.database import entidad
from app.core.security.auth import Usuario
from app.modules.auth import acceso_personal as acceso
from scripts import verificar_aislamiento as rls
from scripts import verificar_multientidad as multi

BASE = "mssql+pyodbc://@localhost/{}?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes&Trusted_Connection=yes"


@pytest.fixture()
def lab(monkeypatch):
    nombre = "SegI04Lab_" + uuid4().hex
    master = create_engine(
        BASE.format("master"), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    motor = create_engine(BASE.format(nombre), poolclass=NullPool)
    with master.connect() as c:
        c.exec_driver_sql("CREATE DATABASE " + nombre)
    try:
        with motor.begin() as c:
            for esquema in (
                "Organizacion",
                "Seguridad",
                "Sistema",
                "Aislamiento",
                "Auditoria",
            ):
                c.exec_driver_sql("CREATE SCHEMA " + esquema)
            c.exec_driver_sql("""
                CREATE TABLE Auditoria.TipoEvento(CodigoEvento varchar(50),Modulo varchar(30),Severidad varchar(30),EnTransaccion bit);
                CREATE TABLE Organizacion.UsuarioAgencia(IdEntidad smallint NOT NULL CONSTRAINT DF_UsuarioAgencia_IdEntidad DEFAULT(1),UsuarioID int,Activo bit);
                CREATE TABLE Organizacion.Usuarios(IdEntidad smallint NOT NULL CONSTRAINT DF_Usuarios_IdEntidad DEFAULT(1),
                  UsuarioID int NOT NULL,KeyUsuario varchar(80),Email varchar(100),Estado varchar(20),
                  UltimoAcceso datetime2,FechaCreacion datetime2 DEFAULT GETDATE(), IntentosFallidos int DEFAULT 0,
                  RolesWorkOS varchar(100),Cedula varchar(20),AgenciaID int,PRIMARY KEY(IdEntidad,UsuarioID));
                CREATE TABLE Seguridad.SesionActividad(HuellaSesion binary(32) PRIMARY KEY,InicioUTC datetime2,
                  UltimaActividadUTC datetime2,MotivoVencimiento varchar(12));
                CREATE TABLE Seguridad.SesionInvalidada(HuellaSesion binary(32) PRIMARY KEY,Motivo varchar(20),ExpiraUTC datetime2);
                CREATE TABLE Seguridad.TransaccionesInterfaz(CodigoTransaccion varchar(20) PRIMARY KEY,NombreTransaccion nvarchar(128),
                  Modulo varchar(20),BaseObjetivo varchar(20),RolesEjecucion varchar(40),PermisoAprobacion varchar(128),EsSensible bit,Estado char(1));
                CREATE TABLE Sistema.Tarea(Codigo varchar(40) PRIMARY KEY,Descripcion nvarchar(120),Modulo varchar(20),Programacion varchar(60),
                  PermiteManual bit,VentanaEsperadaMin int,Estado char(1),HorarioIntervaloSeg int);
                DECLARE @d sysname=DB_NAME();
                EXEC sys.sp_set_session_context N'migration_database',@d;
                INSERT Organizacion.Usuarios(IdEntidad,UsuarioID,KeyUsuario,Estado) VALUES(1,7,'user_1','Activo'),(2,7,'user_1','Activo');
            """)
            for tabla, grupo in [
                ("Organizacion.Usuarios", "Propia"),
                ("Organizacion.UsuarioAgencia", "Propia"),
                ("Auditoria.TipoEvento", "Común"),
                ("Sistema.Tarea", "Común"),
                ("Seguridad.SesionActividad", "Técnica"),
                ("Seguridad.SesionInvalidada", "Técnica"),
                ("Seguridad.TransaccionesInterfaz", "Común"),
            ]:
                schema, t = tabla.split(".")
                c.execute(
                    text(
                        "EXEC sys.sp_addextendedproperty N'multientidad',:g,N'SCHEMA',:s,N'TABLE',:t"
                    ),
                    {"s": schema, "t": t, "g": grupo},
                )
            for fn in ("Filtro", "Bloqueo"):
                c.exec_driver_sql(
                    "CREATE FUNCTION Aislamiento.fn_"
                    + fn
                    + "(@IdEntidad smallint) RETURNS TABLE WITH SCHEMABINDING AS RETURN SELECT 1 AS Permitido WHERE @IdEntidad=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))"
                )
            c.exec_driver_sql(
                "CREATE SECURITY POLICY Aislamiento.Entidad_Seguridad ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.Usuarios, ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.Usuarios, ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.UsuarioAgencia, ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Organizacion.UsuarioAgencia WITH(STATE=ON)"
            )
            for _ in range(2):
                for p in sorted(Path("migrations/seguridad").glob("*seg_i04*.up.sql")):
                    c.exec_driver_sql(p.read_text(encoding="utf8"))
            from scripts.multientidad_fase3 import leer, revisar_claves

            assert not revisar_claves(leer(c, "seguridad"))[0]
            assert not multi.revisar(c.execute(multi._TABLAS).mappings())
            assert not rls.revisar(
                c.execute(rls.TABLAS_SQL).mappings().all(),
                c.execute(rls._PREDICADOS_SQL).mappings(),
            )
        entidad.instalar_contexto(motor)
        monkeypatch.setattr(acceso, "get_engine", lambda _: motor)
        monkeypatch.setattr(acceso, "despachar", lambda: 0)
        yield motor
    finally:
        motor.dispose()
        with master.connect() as c:
            c.exec_driver_sql(
                "ALTER DATABASE " + nombre + " SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            c.exec_driver_sql("DROP DATABASE " + nombre)


# REQ asvs 6.3.1
# REQ asvs 7.4.2
def test_cinco_fallos_y_aislamiento(lab):
    u = Usuario("user_1", "sesion", "org_1", "", "", (), ())
    with entidad.en_entidad(entidad.Entidad(1)):
        assert acceso.registrar_ingreso(u)
        with lab.begin() as c:
            for i in range(5):
                assert acceso.procesar(c, str(i), "user_1", True)
                assert not acceso.procesar(c, str(i), "user_1", True)
                assert bool(
                    c.scalar(
                        text("SELECT BloqueoPersonalHasta FROM Organizacion.Usuarios")
                    )
                ) == (i == 4)
            assert (
                c.scalar(text("SELECT COUNT(*) FROM Seguridad.SesionInvalidada")) == 1
            )
            assert (
                c.scalar(
                    text(
                        "SELECT DATEDIFF(minute,SYSUTCDATETIME(),BloqueoPersonalHasta) FROM Organizacion.Usuarios"
                    )
                )
                >= 29
            )
        assert not acceso.registrar_ingreso(u)
        with lab.begin() as c:
            c.exec_driver_sql(
                "UPDATE Organizacion.Usuarios SET BloqueoPersonalHasta=DATEADD(minute,-1,SYSUTCDATETIME())"
            )
        assert acceso.registrar_ingreso(u)
        with lab.begin() as c:
            c.exec_driver_sql(
                "UPDATE Organizacion.Usuarios SET UltimoAcceso=DATEADD(day,-90,GETDATE())"
            )
        assert acceso.ejecutar().modificados == 1
        assert not acceso.registrar_ingreso(u)
    with entidad.en_entidad(entidad.Entidad(2)), lab.connect() as c:
        assert c.scalar(text("SELECT COUNT(*) FROM Seguridad.EventoPersonal")) == 0
        assert c.scalar(text("SELECT Estado FROM Organizacion.Usuarios")) == "Activo"


# REQ asvs 6.3.1
def test_limites_de_politica_y_soporte(lab):
    import time

    from sqlalchemy.exc import IntegrityError, ProgrammingError

    u = Usuario("user_1", "sesion_soporte", "org_1", "", "", ("ASESOR",), ())
    with entidad.en_entidad(entidad.Entidad(1)):
        for sql in (
            "UPDATE Organizacion.Usuarios SET UmbralPersonal=7",
            "UPDATE Organizacion.Usuarios SET DiasSinUso=91",
            "UPDATE Organizacion.Usuarios SET MinutosBloqueo=29",
        ):
            with pytest.raises(IntegrityError), lab.begin() as c:
                c.exec_driver_sql(sql)
        with pytest.raises(ProgrammingError, match="33504"), lab.begin() as c:
            c.exec_driver_sql(
                "INSERT Seguridad.EventoPersonal(IdEntidad,UsuarioID,Evento,Tipo) VALUES(2,7,'fuga','Intento')"
            )
        with lab.begin() as c:
            c.exec_driver_sql(
                "UPDATE Organizacion.Usuarios SET RolesWorkOS='ASESOR',SoporteTemporal=1"
            )
        assert not acceso.vigente(u, int(time.time()))
        with lab.begin() as c:
            c.exec_driver_sql("""
                UPDATE Organizacion.Usuarios SET VigenteDesdeUTC=DATEADD(hour,-1,SYSUTCDATETIME()),
                    VigenteHastaUTC=DATEADD(hour,1,SYSUTCDATETIME())
            """)
        assert acceso.vigente(u, int(time.time()))
        assert acceso.registrar_ingreso(u)
        with lab.begin() as c:
            c.exec_driver_sql(
                "UPDATE Organizacion.Usuarios SET VigenteHastaUTC=SYSUTCDATETIME()"
            )
        assert not acceso.vigente(u, int(time.time()))
        assert acceso.ejecutar().modificados == 1
        assert acceso.ejecutar().modificados == 0


# REQ asvs 7.4.2
@pytest.mark.parametrize(
    ("minutos", "horas", "motivo"), [(15, 1, "Inactividad"), (1, 12, "Maximo")]
)
def test_cierre_por_actividad(lab, monkeypatch, minutos, horas, motivo):
    from app.core.security import auth
    from app.modules.auth import sesiones

    monkeypatch.setattr(sesiones, "get_engine", lambda _: lab)
    monkeypatch.setattr(sesiones, "limites_sesion", lambda: (15, 12))
    monkeypatch.setattr(auth, "get_engine", lambda _: lab)
    u = Usuario("user_1", "sesion_inactiva", "org_1", "", "", ("ADMIN",), ())
    with entidad.en_entidad(entidad.Entidad(1)):
        assert acceso.registrar_ingreso(u)
        assert sesiones.comprobar_actividad(u.id_sesion) is None
        with lab.begin() as c:
            c.execute(
                text("""
                UPDATE Seguridad.SesionActividad SET InicioUTC=DATEADD(hour,:h,SYSUTCDATETIME()),
                    UltimaActividadUTC=DATEADD(minute,:m,SYSUTCDATETIME())
            """),
                {"h": -horas, "m": -minutos},
            )
        assert sesiones.comprobar_actividad(u.id_sesion) == motivo
        assert auth.sesion_invalidada(u.id_sesion)
        acceso.ejecutar()
        acceso.ejecutar()
        with lab.connect() as c:
            assert (
                c.scalar(
                    text(
                        "SELECT COUNT(*) FROM Seguridad.EventoPersonal WHERE HuellaObjetivo IS NOT NULL AND Revocar=1"
                    )
                )
                == 1
            )


# REQ asvs 7.4.2
def test_baja_en_transaccion(lab, monkeypatch):
    import time

    from app.modules.auth import directorio

    auditoria = []
    monkeypatch.setattr(
        directorio.audit, "registrar_en_transaccion", lambda _, ev: auditoria.append(ev)
    )
    persona = Usuario("user_1", "sesion", "org_1", "", "", ("ADMIN",), ())
    baja = directorio.Movimiento.model_validate({"accion": "Baja", "usuario": 7})
    with entidad.en_entidad(entidad.Entidad(1)):
        with lab.begin() as c:
            c.exec_driver_sql("UPDATE Organizacion.Usuarios SET RolesWorkOS='ADMIN'")
        assert acceso.vigente(persona, int(time.time()))
        assert acceso.registrar_ingreso(persona)
        with lab.begin() as c:
            directorio.Directorio().aplicar(
                c, baja.objetivo(), baja.model_dump(), "user_2", 100
            )
        assert not acceso.vigente(persona, int(time.time()))
        assert not acceso.registrar_ingreso(persona)
        assert auditoria[0].cambios == {"solicitud": 100, "accion": "Baja"}
        with lab.connect() as c:
            assert (
                c.scalar(text("SELECT COUNT(*) FROM Seguridad.SesionInvalidada")) == 1
            )
            assert (
                c.scalar(
                    text(
                        "SELECT COUNT(*) FROM Seguridad.DirectorioPersonal WHERE AplicadoUTC IS NOT NULL"
                    )
                )
                == 1
            )
    with entidad.en_entidad(entidad.Entidad(2)), lab.connect() as c:
        assert c.scalar(text("SELECT COUNT(*) FROM Seguridad.DirectorioPersonal")) == 0
        assert c.scalar(text("SELECT Estado FROM Organizacion.Usuarios")) == "Activo"


def test_eventos_cursor_aislamiento_y_not(lab, monkeypatch):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256
    from types import SimpleNamespace

    from app.modules.auth import avisos_personal as notificaciones
    from app.modules.auth import eventos_workos as api

    monkeypatch.setattr(api, "get_engine", lambda _: lab)
    monkeypatch.setattr(
        api, "get_settings", lambda: SimpleNamespace(workos_client_id="client_uno")
    )
    uno, dos = entidad.Entidad(1, "org_1"), entidad.Entidad(2, "org_2")
    monkeypatch.setattr(entidad, "entidades_activas", lambda: [uno, dos])

    def evento(i, org: str | None = "org_1", tipo="authentication.password_failed"):
        return api.Evento(
            id=f"event_{i}",
            event=tipo,
            created_at=datetime.now(UTC) + timedelta(seconds=1),
            data={"user_id": "user_1", "organization_id": org, "id": "session_1"},
        )

    paginas = [
        [evento(1), evento(2, None), evento(3, "org_3")],
        [evento(4)],
        [evento(4), evento(5, tipo="session.revoked")],
    ]
    cursores = []

    def pagina(previo, desde):
        cursores.append(previo)
        return paginas.pop(0)

    monkeypatch.setattr(api, "_pagina", pagina)
    cliente = sha256(b"client_uno").digest()
    with entidad.en_entidad(uno):
        with lab.connect() as c:
            assert (
                c.scalar(
                    text(
                        "SELECT Estado FROM Sistema.Tarea WHERE Codigo='SEG_EVENTOS_WORKOS'"
                    )
                )
                == "I"
            )
        u = Usuario("user_1", "session_1", "org_1", "", "", (), ())
        assert acceso.registrar_ingreso(u)
        resultado = api.consumir()
        assert (resultado.modificados, resultado.errores) == (1, 2)
        with pytest.raises(RuntimeError, match="cursor"):
            api._guardar(cliente, "event_1", evento(9))
        original = api._aplicar

        def fallo(conn, ev):
            original(conn, ev)
            raise RuntimeError("interrupción")

        monkeypatch.setattr(api, "_aplicar", fallo)
        with pytest.raises(RuntimeError, match="interrupción"):
            api.consumir()
        monkeypatch.setattr(api, "_aplicar", original)
        assert api.consumir().modificados == 2
        assert cursores == [None, "event_3", "event_3"]
        assert (
            api._guardar(cliente, "event_5", evento(5, tipo="session.revoked"))
            == "Duplicado"
        )
        with lab.begin() as c:
            assert (
                c.scalar(text("SELECT IntentosFallidos FROM Organizacion.Usuarios"))
                == 2
            )
            assert (
                c.scalar(text("SELECT COUNT(*) FROM Seguridad.SesionInvalidada")) == 1
            )
            assert c.scalar(text("SELECT COUNT(*) FROM Seguridad.RecepcionWorkOS")) == 5
            pendientes = notificaciones.pendientes(c)
            assert len(pendientes) == 2
            assert notificaciones.confirmar_encolado(c, pendientes[0])
            assert not notificaciones.confirmar_encolado(c, pendientes[0])
            c.rollback()
        with lab.begin() as c:
            assert len(notificaciones.pendientes(c)) == 2
            assert acceso.procesar(
                c, "antiguo", "user_1", True, origen=datetime(2020, 1, 1)
            )
            assert (
                c.scalar(text("SELECT IntentosFallidos FROM Organizacion.Usuarios"))
                == 2
            )
    with entidad.en_entidad(dos), lab.begin() as c:
        assert not notificaciones.pendientes(c)
        with pytest.raises(ValueError):
            notificaciones.confirmar_encolado(c, pendientes[0])
        assert c.scalar(text("SELECT IntentosFallidos FROM Organizacion.Usuarios")) == 0


def test_dos_consumidores_compiten_por_el_mismo_cursor(lab, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import UTC, datetime
    from threading import Barrier
    from types import SimpleNamespace

    from app.modules.auth import eventos_workos as api

    uno, dos = entidad.Entidad(1, "org_1"), entidad.Entidad(2, "org_2")
    monkeypatch.setattr(entidad, "entidades_activas", lambda: [uno, dos])
    monkeypatch.setattr(api, "get_engine", lambda _: lab)
    monkeypatch.setattr(
        api, "get_settings", lambda: SimpleNamespace(workos_client_id="client_uno")
    )
    barrera = Barrier(2)

    def pagina(previo, desde):
        assert previo is None
        barrera.wait(timeout=15)
        return [
            api.Evento(
                id="event_concurrente",
                event="authentication.password_failed",
                created_at=datetime.now(UTC),
                data={"user_id": "user_1", "organization_id": "org_2"},
            )
        ]

    monkeypatch.setattr(api, "_pagina", pagina)

    def ejecutar():
        with entidad.en_entidad(uno):
            try:
                return api.consumir().modificados
            except RuntimeError as error:
                assert "cursor" in str(error)
                return 0

    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados = [pool.submit(ejecutar) for _ in range(2)]
        assert sorted(r.result(timeout=30) for r in resultados) == [0, 1]
    for actual, esperados in [(uno, 0), (dos, 1)]:
        with entidad.en_entidad(actual), lab.connect() as conn:
            assert (
                conn.scalar(text("SELECT IntentosFallidos FROM Organizacion.Usuarios"))
                == esperados
            )
            assert (
                conn.scalar(text("SELECT COUNT(*) FROM Seguridad.EventoPersonal"))
                == esperados
            )
            assert (
                conn.scalar(text("SELECT COUNT(*) FROM Seguridad.RecepcionWorkOS")) == 1
            )
