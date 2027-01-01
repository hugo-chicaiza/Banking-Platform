"""Ejecutar con python -m pytest tests/integration/seg_i04_sql_lab.py -s. Solo localhost."""

from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.core.database import entidad
from app.core.security.audit import _persistir as persistir_auditoria
from app.core.security.auth import Usuario
from app.modules.auth import acceso_personal as acceso
from scripts import verificar_aislamiento as rls
from scripts import verificar_multientidad as multi

BASE = "mssql+pyodbc://@localhost/{}?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes&Trusted_Connection=yes"


# El laboratorio sustituye el envío a WorkOS; esta prueba usa el real con un doble.
_DESPACHAR = acceso.despachar


@pytest.fixture()
def lab(monkeypatch, request):
    nombre = "SeguridadDB_SegI04Lab_" + uuid4().hex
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
            from app.core.migraciones.archivos import lotes

            actividad = next(Path("migrations/seguridad").glob("202612281200_*.up.sql"))
            for lote in lotes(actividad.read_text(encoding="utf8")):
                c.exec_driver_sql(lote)
            for _ in range(2):
                for p in sorted(Path("migrations/seguridad").glob("*seg_i04*.up.sql")):
                    if p.name.startswith("20261228"):
                        c.exec_driver_sql(p.read_text(encoding="utf8"))
            from scripts.multientidad_fase3 import leer, revisar_claves

            assert not revisar_claves(leer(c, "seguridad"))[0]
            assert not multi.revisar(c.execute(multi._TABLAS).mappings())
            assert not rls.revisar(
                c.execute(rls.TABLAS_SQL).mappings().all(),
                c.execute(rls._PREDICADOS_SQL).mappings(),
            )
            # E0-09 mínimo en el laboratorio, con valores filtrados por entidad.
            c.exec_driver_sql("CREATE SCHEMA Parametros")
            c.exec_driver_sql("""
            CREATE TABLE Parametros.Parametro(
              IdParametro int IDENTITY PRIMARY KEY,Clave varchar(60) COLLATE Latin1_General_100_BIN2 UNIQUE,
              Modulo varchar(30),Descripcion nvarchar(250),TipoDato varchar(10),Unidad varchar(30),
              ValorMinimo decimal(18,2),ValorMaximo decimal(18,2),EsSensible bit,AdmiteAgencia bit DEFAULT 0,
              Estado char(1) DEFAULT 'A');
            CREATE TABLE Parametros.ParametroValor(
              IdEntidad smallint DEFAULT(CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))),
              IdParametroValor int IDENTITY PRIMARY KEY,IdParametro int,IdAgencia char(3),
              Valor nvarchar(500),VigenciaDesde date,VigenciaHasta date,Estado char(1) DEFAULT 'A',
              CreadoPor varchar(80),IdSolicitud bigint,IdValorAnterior int,VigenciaHastaAnterior date);
            INSERT Parametros.Parametro(Clave,TipoDato,EsSensible,ValorMinimo,ValorMaximo)
              VALUES ('SES_INACTIVIDAD_MIN','Entero',1,5,60);
            INSERT Parametros.ParametroValor(IdEntidad,IdParametro,Valor,VigenciaDesde)
              VALUES(1,1,'15','20200101'),(2,1,'15','20200101');
            """)
            c.exec_driver_sql("""
            ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
              ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.ParametroValor,
              ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Parametros.ParametroValor;
            """)
            for _ in range(2):
                c.exec_driver_sql(
                    Path(
                        "migrations/cooperativa/202612282100_seg_i04_politicas.up.sql"
                    ).read_text(encoding="utf8")
                )
            if getattr(request, "param", False):
                for e in (1, 2):
                    c.execute(
                        text("EXEC sys.sp_set_session_context N'IdEntidad',:e"),
                        {"e": e},
                    )
                    c.exec_driver_sql("""
                        DECLARE @p int=(SELECT IdParametro FROM Parametros.Parametro WHERE Clave='SEG_INTENTOS_MAX');
                        INSERT Parametros.ParametroValor(IdParametro,Valor,VigenciaDesde,VigenciaHasta)
                        VALUES(@p,'5','20000101','20001231'),(@p,'6','20010101','20991231'),(@p,'4','21000101',NULL);
                        IF CONVERT(int,SESSION_CONTEXT(N'IdEntidad'))=2
                        BEGIN
                          UPDATE Parametros.ParametroValor SET Valor='2' WHERE IdParametro=@p AND Valor='6';
                          UPDATE Organizacion.Usuarios SET UmbralPersonal=2;
                        END
                    """)
            for _ in range(2):
                for e in (1, 2):
                    c.execute(
                        text("EXEC sys.sp_set_session_context N'IdEntidad',:e"),
                        {"e": e},
                    )
                    for base in ("cooperativa", "seguridad"):
                        p = next(
                            Path("migrations", base).glob(
                                "20261229180*_seg_i04_intentos.up.sql"
                            )
                        )
                        c.exec_driver_sql(p.read_text(encoding="utf8"))
                c.exec_driver_sql(
                    Path(
                        "migrations/seguridad/202612291803_seg_i04_tope.up.sql"
                    ).read_text(encoding="utf8")
                )
        entidad.instalar_contexto(motor)
        from app.modules.auth import control_personal

        monkeypatch.setattr(control_personal, "get_engine", lambda _: motor)
        monkeypatch.setattr("app.core.database.db.get_engine", lambda _: motor)
        monkeypatch.setattr(acceso, "get_engine", lambda _: motor)
        monkeypatch.setattr(acceso, "despachar", lambda: 0)
        from app.modules.auth import avisos_personal

        # El laboratorio no tiene proveedores externos ni una cola NOT de producción.
        monkeypatch.setattr(avisos_personal, "get_engine", lambda _: motor)
        monkeypatch.setattr(
            avisos_personal.eventos, "acceso_personal", lambda *_datos: None
        )
        yield motor
    finally:
        motor.dispose()
        with master.connect() as c:
            c.exec_driver_sql(
                "ALTER DATABASE " + nombre + " SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            c.exec_driver_sql("DROP DATABASE " + nombre)


@pytest.mark.parametrize(
    "cambio",
    [
        "BajaPersonalUTC=SYSUTCDATETIME()",
        "Estado='Inactivo'",
        "RolesWorkOS='ADMIN'",
        "RolesWorkOS=NULL",
        "CortePersonalUTC=DATEADD(second,5,SYSUTCDATETIME())",
        "VigenteHastaUTC=DATEADD(day,-1,SYSUTCDATETIME())",
        "VigenteDesdeUTC=DATEADD(day,1,SYSUTCDATETIME())",
        "SoporteTemporal=1",
        "UltimoAcceso=DATEADD(day,-91,GETDATE())",
        "BloqueoPersonalHasta=DATEADD(second,-1,SYSUTCDATETIME())",
    ],
)
def test_bloqueo_temporal_solo_si_es_la_unica_causa(lab, cambio):
    import time
    from datetime import UTC, datetime, timedelta

    from app.modules.auth import control_personal as control

    def persona(clave="user_1"):
        return Usuario(clave, "sesion", "org_1", "", "", ("CAJERO",), ())

    u = persona()
    with entidad.en_entidad(entidad.Entidad(1)):
        with lab.begin() as c:
            c.exec_driver_sql("UPDATE Organizacion.Usuarios SET RolesWorkOS='CAJERO'")
        assert acceso.bloqueo_temporal(u, int(time.time())) is None
        with lab.begin() as c:
            for i in range(3):
                assert acceso.procesar(c, str(i), "user_1", True)
            # El ingreso comprobado es posterior al corte que dejó el bloqueo.
            c.exec_driver_sql(
                "UPDATE Organizacion.Usuarios SET CortePersonalUTC=DATEADD(minute,-1,SYSUTCDATETIME())"
            )
        inicio = int(time.time())
        assert not acceso.vigente(u, inicio)
        hasta = acceso.bloqueo_temporal(u, inicio)
        assert hasta is not None and hasta.tzinfo is UTC
        restante = hasta - datetime.now(UTC)
        assert timedelta(minutes=29) < restante <= timedelta(minutes=30, seconds=5)
        with control.bloqueo_del_callback() as aviso:
            control.anotar_bloqueo(u, inicio)
        assert aviso.hasta == hasta
        # Consultar el aviso no levanta ni modifica el bloqueo.
        assert not acceso.registrar_ingreso(u)
        assert acceso.bloqueo_temporal(u, inicio) == hasta
        assert acceso.bloqueo_temporal(persona("user_2"), inicio) is None
    with entidad.en_entidad(entidad.Entidad(2)):
        with lab.begin() as c:
            c.exec_driver_sql("UPDATE Organizacion.Usuarios SET RolesWorkOS='CAJERO'")
        assert acceso.bloqueo_temporal(u, inicio) is None
        assert acceso.vigente(u, inicio)
    with entidad.en_entidad(entidad.Entidad(1)):
        with lab.begin() as c:
            c.exec_driver_sql("UPDATE Organizacion.Usuarios SET " + cambio)
        assert acceso.bloqueo_temporal(u, inicio) is None


# REQ asvs 6.3.1
# REQ asvs 7.4.2
def test_tres_fallos_y_aislamiento(lab):
    u = Usuario("user_1", "sesion", "org_1", "", "", (), ())
    with entidad.en_entidad(entidad.Entidad(1)):
        assert acceso.registrar_ingreso(u)
        with lab.begin() as c:
            for i in range(3):
                assert acceso.procesar(c, str(i), "user_1", True)
                assert not acceso.procesar(c, str(i), "user_1", True)
                assert bool(
                    c.scalar(
                        text("SELECT BloqueoPersonalHasta FROM Organizacion.Usuarios")
                    )
                ) == (i == 2)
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
            "UPDATE Organizacion.Usuarios SET UmbralPersonal=4",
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


@pytest.fixture
def salida(lab, monkeypatch):
    """Logout real contra el laboratorio. WorkOS es un doble con dos sesiones abiertas."""
    from types import SimpleNamespace

    import httpx

    from app.core.security import auth
    from app.modules.auth import service

    monkeypatch.setattr(auth, "get_engine", lambda _: lab)
    monkeypatch.setattr(service, "get_engine", lambda _: lab)
    monkeypatch.setattr(acceso, "despachar", _DESPACHAR)
    monkeypatch.setattr(acceso, "revocar_sesion_local", lambda _: None)
    estado = SimpleNamespace(caido=False, revocadas=[], directas=[])

    def sesiones(user_id):
        if estado.caido or user_id != "user_1":
            raise httpx.ConnectError("sin red")
        return [
            SimpleNamespace(id=sid, organization_id="org_1", status="active")
            for sid in ("sesion_cerrada", "sesion_nueva")
        ]

    gestion = SimpleNamespace(
        list_sessions=sesiones,
        revoke_session=lambda session_id: estado.revocadas.append(session_id),
    )
    monkeypatch.setattr(
        acceso, "get_workos", lambda: SimpleNamespace(user_management=gestion)
    )
    monkeypatch.setattr(service, "_descartar", estado.directas.append)
    monkeypatch.setattr(
        entidad,
        "entidades_activas",
        lambda: [SimpleNamespace(id=n, organizacion=f"org_{n}") for n in (1, 2)],
    )
    with entidad.en_entidad(entidad.Entidad(1)):
        assert acceso.registrar_ingreso(
            Usuario("user_1", "sesion_cerrada", "org_1", "", "", ("ADMIN",), ())
        )
    return estado


def _pasar_tiempo(c, segundos=31):
    c.execute(
        text("""
        UPDATE Seguridad.EventoPersonal SET CreadoUTC=DATEADD(second,-:s,CreadoUTC)
        WHERE Tipo='Logout'
    """),
        {"s": segundos},
    )


def test_logout_se_revoca_en_workos_si_el_navegador_no_llega(lab, salida):
    """El cierre local es inmediato. La revocación espera lo que haga falta: una caída
    de WorkOS o más de un día sin tarea, cuando ya se purgó la invalidación."""
    from app.core.security import auth
    from app.modules.auth import service

    with entidad.en_entidad(entidad.Entidad(1)):
        service._invalidar_y_encolar("sesion_cerrada")
        service._invalidar_y_encolar("sesion_cerrada")
        assert auth.sesion_invalidada("sesion_cerrada")
        # El navegador todavía puede estar pasando por el logout de AuthKit
        assert acceso.despachar() == 0 and salida.revocadas == []
        with lab.begin() as c:
            _pasar_tiempo(c, 2 * 24 * 60 * 60)
            c.exec_driver_sql("DELETE Seguridad.SesionInvalidada")
        salida.caido = True
        assert acceso.despachar() == 1 and acceso.despachar() == 1
        salida.caido = False
    with entidad.en_entidad(entidad.Entidad(2)):
        assert acceso.despachar() == 0
    assert salida.revocadas == []
    with entidad.en_entidad(entidad.Entidad(1)):
        assert acceso.despachar() == 0 and acceso.despachar() == 0
    # Solo esa sesión, una vez, sin tocar el ingreso posterior
    assert salida.revocadas == ["sesion_cerrada"] and salida.directas == []


def test_logout_guarda_las_dos_cosas_o_ninguna(lab, salida, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    from app.core.security import auth
    from app.modules.auth import service

    def falla(*_):
        raise SQLAlchemyError("caída")

    with entidad.en_entidad(entidad.Entidad(1)):
        with monkeypatch.context() as m:
            m.setattr(service.repository, "invalidar_sesion", falla)
            with pytest.raises(SQLAlchemyError):
                service._invalidar_y_encolar("sesion_cerrada")
        with lab.connect() as c:
            assert not c.scalar(text("SELECT COUNT(*) FROM Seguridad.EventoPersonal"))
        assert not auth.sesion_invalidada("sesion_cerrada")
        # Sin registro en la entidad no se puede encolar: se revoca en el momento
        service._invalidar_y_encolar("sesion_sin_registro")
        assert auth.sesion_invalidada("sesion_sin_registro")
    assert salida.directas == ["sesion_sin_registro"]


def test_revocaciones_que_siempre_fallan_no_dejan_sin_turno_a_las_demas(lab, salida):
    from app.modules.auth import service

    with entidad.en_entidad(entidad.Entidad(1)):
        with lab.begin() as c:
            c.exec_driver_sql("""
                INSERT Organizacion.Usuarios(IdEntidad,UsuarioID,KeyUsuario,Estado)
                    VALUES(1,50,'user_borrado','Activo');
                INSERT Seguridad.EventoPersonal(UsuarioID,Evento,Tipo,Revocar,Avisado,CreadoUTC,HuellaObjetivo)
                SELECT TOP(120) 50,CONCAT('vieja-',ROW_NUMBER() OVER(ORDER BY object_id)),'Inactividad',1,1,
                    DATEADD(day,-9,SYSUTCDATETIME()),0x01 FROM sys.all_objects;
            """)
        service._invalidar_y_encolar("sesion_cerrada")
        with lab.begin() as c:
            _pasar_tiempo(c)
        for _ in range(40):
            acceso.despachar()
            if salida.revocadas:
                break
    assert salida.revocadas == ["sesion_cerrada"]


def test_logout_no_espera_a_un_cambio_del_usuario(lab, salida):
    """Con la fila de Usuarios retenida (bloqueo en curso, #2428), el logout termina:
    si esperara con la huella tomada, ese cambio y el logout no acabarían nunca."""
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import copy_context

    from app.core.security import auth
    from app.modules.auth import service

    with (
        entidad.en_entidad(entidad.Entidad(1)),
        ThreadPoolExecutor(1) as hilo,
        lab.connect() as c,
    ):
        cambio = c.begin()
        c.exec_driver_sql("UPDATE Organizacion.Usuarios SET Estado='Bloqueado'")
        cierre = hilo.submit(
            copy_context().run, service._invalidar_y_encolar, "sesion_cerrada"
        )
        try:
            cierre.result(timeout=10)
        finally:
            cambio.rollback()
        assert auth.sesion_invalidada("sesion_cerrada")


def test_expiracion_retroactiva_por_entidad(lab, monkeypatch):
    import time
    from datetime import UTC, datetime, timedelta

    from fastapi import HTTPException

    from app.core.security import auth
    from app.core.trazabilidad import en_traza
    from app.modules.auth import directorio

    monkeypatch.setattr(
        "app.core.security.identidad_auditoria.codigo_matriz", lambda: "001"
    )
    _auditoria(lab)
    monkeypatch.setattr(auth, "get_engine", lambda _: lab)
    monkeypatch.setattr(auth, "_revocadas", {})
    monkeypatch.setattr(directorio.audit, "get_engine", lambda _: lab)
    monkeypatch.setattr(directorio.audit, "_persistir", persistir_auditoria)
    persona = Usuario("user_1", "sid-expiracion", "org_1", "", "", ("CAJERO",), ())
    ayer = datetime.now(UTC).replace(microsecond=0) - timedelta(days=1)
    autoria = directorio._Autoria(8, 9, "sys")
    with entidad.en_entidad(entidad.Entidad(1, "org_1")), en_traza("expirar-1071"):
        with lab.begin() as c:
            c.exec_driver_sql("UPDATE Organizacion.Usuarios SET RolesWorkOS='CAJERO'")
            c.exec_driver_sql(
                "INSERT Seguridad.DirectorioPersonal(IdEntidad,IdSolicitud,UsuarioID) VALUES(1,20,7)"
            )
        assert acceso.vigente(persona, int(time.time()))
        assert acceso.registrar_ingreso(persona)
        with lab.begin() as c:
            directorio._expirar(c, 7, 20, ayer, autoria)
        assert auth.sesion_invalidada(persona.id_sesion)
        assert not acceso.vigente(persona, int(time.time()))
        assert not acceso.registrar_ingreso(persona)
        with pytest.raises(HTTPException), lab.begin() as c:
            directorio._expirar(c, 7, 21, ayer + timedelta(hours=1), autoria)
        directorio._fallo("VIGENCIA_AGOTADA", 21)
        with lab.connect() as c:
            assert c.exec_driver_sql(
                "SELECT RolesWorkOS,VigenteHastaUTC FROM Organizacion.Usuarios"
            ).one() == ("CAJERO", ayer.replace(tzinfo=None))
            assert set(
                c.exec_driver_sql("""
                SELECT Resultado,JSON_VALUE(Cambios,'$.solicitud') FROM Auditoria.vw_Bitacora
                WHERE CodigoEvento='SEG_DIRECTORIO' AND IdCorrelacion='expirar-1071' AND Hash IS NOT NULL
            """)
            ) == {("Exitoso", "20"), ("Fallido", "21")}
    with entidad.en_entidad(entidad.Entidad(2, "org_2")), lab.connect() as c:
        assert (
            c.exec_driver_sql(
                "SELECT VigenteHastaUTC FROM Organizacion.Usuarios"
            ).scalar_one()
            is None
        )
        assert (
            c.exec_driver_sql(
                "SELECT COUNT(*) FROM Seguridad.EventoPersonal"
            ).scalar_one()
            == 0
        )


def test_rechazo_definitivo_no_se_reintenta(lab, monkeypatch):
    from app.core.api.errors import problema
    from app.core.trazabilidad import en_traza
    from app.modules.auth import directorio

    monkeypatch.setattr(
        "app.core.security.identidad_auditoria.codigo_matriz", lambda: "001"
    )
    _auditoria(lab)
    monkeypatch.setattr(directorio, "get_engine", lambda _: lab)
    monkeypatch.setattr(directorio.audit, "get_engine", lambda _: lab)
    monkeypatch.setattr(directorio.audit, "_persistir", persistir_auditoria)
    monkeypatch.setattr(directorio.acceso_personal, "despachar", lambda: 0)
    codigos = {30: "VIGENCIA_AGOTADA", 31: "PRINCIPAL_NO_ASIGNADA"}
    intentos = []

    def rechazar(solicitud, ejecutor):
        assert ejecutor == "sys"
        intentos.append((entidad.id_actual(), solicitud))
        raise problema(409, codigos[solicitud], "privado")

    monkeypatch.setattr(directorio, "_sincronizar", rechazar)
    for numero in (1, 2):
        with entidad.en_entidad(entidad.Entidad(numero)), lab.begin() as c:
            c.exec_driver_sql(
                "INSERT Seguridad.DirectorioPersonal(IdSolicitud,UsuarioID) VALUES(30,7),(31,7)"
            )
            c.exec_driver_sql(
                f"INSERT Organizacion.Usuarios(IdEntidad,UsuarioID,KeyUsuario,Estado) VALUES({numero},{90 + numero},'sys','Activo')"
            )
    with entidad.en_entidad(entidad.Entidad(1)), en_traza("rechazo-1070"):
        assert directorio.sincronizar().errores == 2
        assert directorio._pendientes() == [31]
        assert directorio.sincronizar().errores == 1
    # La misma referencia en otra entidad no queda descartada.
    with entidad.en_entidad(entidad.Entidad(2)):
        assert directorio._pendientes() == [30, 31]
    assert intentos == [(1, 30), (1, 31), (1, 31)]
    with entidad.en_entidad(entidad.Entidad(1)), lab.connect() as c:
        assert (
            c.scalar(
                text(
                    "SELECT COUNT(*) FROM Seguridad.DirectorioPersonal WHERE AplicadoUTC IS NULL"
                )
            )
            == 2
        )
        assert [
            tuple(f)
            for f in c.exec_driver_sql("""
            SELECT IdObjetivo,Descripcion,UsuarioID FROM Auditoria.vw_Bitacora
            WHERE IdCorrelacion='rechazo-1070' AND Hash IS NOT NULL ORDER BY AuditoriaID
        """)
        ] == [
            ("30", "VIGENCIA_AGOTADA", 91),
            ("31", "PRINCIPAL_NO_ASIGNADA", 91),
            ("31", "PRINCIPAL_NO_ASIGNADA", 91),
        ]


# REQ asvs 7.4.2
def test_baja_en_transaccion(lab, monkeypatch):
    import time

    from app.core.security import auth
    from app.modules.auth import directorio

    monkeypatch.setattr(auth, "get_engine", lambda _: lab)
    monkeypatch.setattr(directorio, "get_engine", lambda _: lab)
    monkeypatch.setattr(auth, "_revocadas", {})
    monkeypatch.setattr(
        "app.core.security.identidad_auditoria.codigo_matriz", lambda: "001"
    )
    _auditoria(lab)
    persona = Usuario("user_1", "sesion", "org_1", "", "", ("ADMIN",), ())
    baja = directorio.Movimiento.model_validate({"accion": "Baja", "usuario": 7})
    with entidad.en_entidad(entidad.Entidad(1)):
        with lab.begin() as c:
            c.exec_driver_sql("UPDATE Organizacion.Usuarios SET RolesWorkOS='ADMIN'")
            c.exec_driver_sql("""
                CREATE TABLE Seguridad.SolicitudAprobacion(
                    IdEntidad smallint NOT NULL, IdSolicitud bigint NOT NULL,
                    IdInternoSolicitante int, IdInternoResolutor int,
                    PRIMARY KEY(IdEntidad,IdSolicitud));
                INSERT Seguridad.SolicitudAprobacion VALUES (1,100,8,9),(2,100,18,19);
            """)
        assert acceso.vigente(persona, int(time.time()))
        assert acceso.registrar_ingreso(persona)
        from app.core.config.logs import trace_id_actual

        token = trace_id_actual.set("directorio-baja-1070")
        try:
            with lab.begin() as c:
                directorio.Directorio().aplicar(
                    c, baja.objetivo(), baja.model_dump(), "user_2", 100
                )
        finally:
            trace_id_actual.reset(token)
        assert directorio.sincronizar().errores == 0
        assert auth.sesion_invalidada(persona.id_sesion)
        from fastapi import HTTPException, Request, Response

        # La cookie representa una sesión ya autenticada antes de la baja.
        monkeypatch.setattr(
            auth,
            "validar_sesion",
            lambda _: auth._no_revocada(auth.SesionValida(persona, None)),
        )
        monkeypatch.setattr(auth, "motivo_rechazo", lambda _: "SESION_REVOCADA")
        monkeypatch.setattr(auth, "sid_de_cookie", lambda _: None)
        with pytest.raises(HTTPException) as rechazo:
            auth.usuario_actual(
                Request({"type": "http", "method": "GET", "headers": []}),
                Response(),
                "cookie",
            )
        assert rechazo.value.status_code == 401
        assert not acceso.vigente(persona, int(time.time()))
        assert not acceso.registrar_ingreso(persona)
        # Aun si un proceso administrativo repone el estado y los roles,
        # la marca laboral por sí sola impide un ingreso nuevo.
        with lab.begin() as c:
            c.exec_driver_sql("""UPDATE Organizacion.Usuarios
                SET Estado='Activo', RolesWorkOS='ADMIN', VigenteHastaUTC=NULL,
                    CortePersonalUTC=NULL WHERE IdEntidad=1 AND UsuarioID=7""")
        assert not acceso.vigente(persona, int(time.time()))
        assert not acceso.registrar_ingreso(persona)
        with lab.connect() as c:
            assert c.execute(
                text("""
                SELECT IDRegistro, JSON_VALUE(Cambios,'$.solicitud'), JSON_VALUE(Cambios,'$.accion'), IdCorrelacion,
                  UsuarioID, JSON_VALUE(Cambios,'$.solicitante'), JSON_VALUE(Cambios,'$.aprobador')
                FROM Auditoria.vw_Bitacora WHERE CodigoEvento='SEG_DIRECTORIO'
                  AND Resultado='Exitoso' AND Hash IS NOT NULL
            """)
            ).one() == (
                "7",
                "100",
                "Baja",
                "directorio-baja-1070",
                9,
                "8",
                "9",
            )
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


def test_cierre_programado_aislado(lab, monkeypatch):
    from app.modules.auth import sesiones_tarea

    monkeypatch.setattr(sesiones_tarea, "get_engine", lambda _: lab)
    monkeypatch.setattr(sesiones_tarea, "limites_sesion", lambda: (15, 12))
    for numero in (1, 2):
        with entidad.en_entidad(entidad.Entidad(numero)), lab.begin() as c:
            c.execute(
                text("""
                INSERT Seguridad.SesionActividad(HuellaSesion, InicioUTC, UltimaActividadUTC)
                VALUES (CONVERT(binary(32),:n),DATEADD(hour,-1,SYSUTCDATETIME()),
                        DATEADD(minute,-16,SYSUTCDATETIME()))
            """),
                {"n": numero},
            )
    for numero in (2, 1):
        with entidad.en_entidad(entidad.Entidad(numero)):
            assert sesiones_tarea.ejecutar().modificados == 1
            assert sesiones_tarea.ejecutar().modificados == 0


# REQ asvs 6.3.1
def test_politicas_aprobadas_y_aisladas(lab):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from fastapi import HTTPException

    from app.modules.aprobaciones.manejadores import Parametro
    from app.modules.aprobaciones.registro import Objetivo
    from app.modules.auth import control_personal as control
    from app.modules.parametros import general

    hoy = datetime.now(ZoneInfo("America/Guayaquil")).date()
    with entidad.en_entidad(entidad.Entidad(1)):
        with lab.begin() as c:
            with pytest.raises(HTTPException) as e:
                general.programar(c, "SEG_INTENTOS_MAX", "2", hoy, actor="user_admin")
            assert e.value.status_code == 403
            for n, (clave, valor) in enumerate(
                [
                    ("SEG_INTENTOS_MAX", "2"),
                    ("SEG_BLOQUEO_MIN", "40"),
                    ("SES_INACTIVIDAD_MIN", "8"),
                    ("SEG_DESUSO_DIAS", "10"),
                ],
                1,
            ):
                obj = Objetivo("Parametro", clave, None)
                propuesta = {"valor": valor, "vigenciaDesde": hoy.isoformat()}
                Parametro().preparar(c, obj, propuesta, hoy)
                Parametro().aplicar(c, obj, propuesta, "user_admin", n)
        assert control.limites().intentos == 2
        assert control.limites().minutos_inactividad == 8
        with lab.begin() as c:
            assert acceso.procesar(c, "1", "user_1", True)
            assert (
                c.scalar(text("SELECT BloqueoPersonalHasta FROM Organizacion.Usuarios"))
                is None
            )
            assert acceso.procesar(c, "2", "user_1", True)
            assert (
                c.scalar(
                    text(
                        "SELECT DATEDIFF(minute,SYSUTCDATETIME(),BloqueoPersonalHasta) FROM Organizacion.Usuarios"
                    )
                )
                >= 39
            )
        with lab.connect() as c:
            estado = control.consultar(c, 7)
            assert estado.bloqueo_temporal and estado.intentos_fallidos == 2
        with lab.begin() as c:
            c.exec_driver_sql(
                "UPDATE Organizacion.Usuarios SET UltimoAcceso=DATEADD(day,-11,GETDATE())"
            )
        assert acceso.ejecutar().modificados == 1
    with entidad.en_entidad(entidad.Entidad(2)):
        assert control.limites().intentos == 3
        assert control.limites().dias_sin_uso == 90
        with lab.connect() as c:
            assert not control.consultar(c, 7).bloqueo_temporal


def _auditoria(lab):
    with lab.begin() as c:
        nombre = c.scalar(text("SELECT DB_NAME()"))
        assert nombre.startswith("SeguridadDB_SegI04Lab_")
        c.exec_driver_sql("""
        DECLARE @db sysname = DB_NAME();
        EXEC sys.sp_set_session_context N'migration_database', @db;
        CREATE TABLE Seguridad.LogTransacciones(Id int PRIMARY KEY);
        CREATE TABLE Seguridad.ContextoAgenciaSesion(
            IdSesionHash binary(32) PRIMARY KEY, UsuarioID int, IdAgencia char(3), ExpiraUTC datetime2);
        CREATE TABLE Auditoria.Auditoria(
            AuditoriaID int IDENTITY PRIMARY KEY, UsuarioID int NULL, NombreAccion varchar(100),
            TablaAfectada varchar(100), IDRegistro varchar(100), FechaHora datetime,
            DireccionIP varchar(45), Descripcion varchar(500), Resultado varchar(15),
            RolesWorkOS varchar(200), IdEvento uniqueidentifier, CodigoEvento varchar(100),
            FechaHoraUTC datetime2, IdAgencia char(3), IdSesion varchar(64), Canal varchar(10),
            IdCorrelacion varchar(64), TipoObjetivo varchar(100), IdObjetivo varchar(100),
            Cambios nvarchar(max), FormatoAnterior bit NOT NULL DEFAULT 0
        );
        CREATE TABLE Auditoria.EventoDetalle(
            IdEvento uniqueidentifier PRIMARY KEY, AuditoriaID int UNIQUE, CodigoEvento varchar(40),
            Contenido nvarchar(max), FechaHoraUTC datetime2(7)
        );
        """)
        # E8-02 exige el nombre literal de la base. Mantener la guarda para el laboratorio.
        ddl = Path(
            "migrations/seguridad/202611271100_auditoria_integridad.up.sql"
        ).read_text(encoding="utf8")
        c.exec_driver_sql(
            ddl.replace("IF DB_NAME()<>N'SeguridadDB'", f"IF DB_NAME()<>N'{nombre}'")
        )


def test_desbloqueo_auditado(lab, monkeypatch):
    import time

    from fastapi import HTTPException

    from app.modules.aprobaciones.identidad import Actor
    from app.modules.auth import control_personal as control

    _auditoria(lab)
    admin = Actor(
        "user_admin", "org_1", None, 8, ("ADMIN",), frozenset([control.PERMISO]), ()
    )
    datos = control.DesbloqueoPersonal(referencia="CASO-123")
    monkeypatch.setattr(control.audit, "completar", lambda *a, **kw: (8, None))
    with entidad.en_entidad(entidad.Entidad(1)):
        with lab.begin() as c:
            for i in range(3):
                assert acceso.procesar(c, str(i), "user_1", True)
            c.exec_driver_sql(
                "UPDATE Organizacion.Usuarios SET CortePersonalUTC=DATEADD(second,-10,SYSUTCDATETIME()) WHERE IdEntidad=1"
            )
            assert control.consultar(c, 7).bloqueo_temporal
        u = Usuario("user_1", "sesion", "org_1", "", "", (), ())
        control.acreditar(u, int(time.time()) - 60)
        with pytest.raises(HTTPException) as error:
            control.desbloquear(admin, 7, datos, None)
        assert error.value.status_code == 409
        control.acreditar(u, int(time.time()) - 1)
        with monkeypatch.context() as m:

            def falla(*args):
                raise RuntimeError("auditoria")

            m.setattr(control.audit, "registrar_en_transaccion", falla)
            with pytest.raises(RuntimeError, match="auditoria"):
                control.desbloquear(admin, 7, datos, None)
        with lab.connect() as c:
            assert control.consultar(c, 7).identidad_verificada
        control.desbloquear(admin, 7, datos, None)
        with lab.connect() as c:
            assert not control.consultar(c, 7).bloqueo_temporal
            assert (
                c.scalar(
                    text(
                        "SELECT COUNT(*) FROM Auditoria.Auditoria WHERE NombreAccion='SEG_DESBLOQUEO'"
                    )
                )
                == 1
            )
        with pytest.raises(HTTPException):
            control.desbloquear(admin, 7, datos, None)


# REQ asvs 6.3.1
def test_tres_aprobados_eventos_y_ficha(lab, monkeypatch):
    import time
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from app.modules.aprobaciones.manejadores import Parametro
    from app.modules.aprobaciones.registro import Objetivo
    from app.modules.auth import control_personal as control
    from app.modules.auth import fallos_personal as fallos

    monkeypatch.setattr(
        fallos, "get_settings", lambda: SimpleNamespace(workos_client_id="client_a")
    )
    hoy = datetime.now(ZoneInfo("America/Guayaquil")).date()
    u = Usuario("user_1", "sesion", "org_1", "", "", ("ADMIN",), ())
    with entidad.en_entidad(entidad.Entidad(1, "org_1")):
        with lab.begin() as c:
            c.exec_driver_sql("UPDATE Organizacion.Usuarios SET RolesWorkOS='ADMIN'")
            obj = Objetivo("Parametro", "SEG_INTENTOS_MAX", None)
            datos = {"valor": "3", "vigenciaDesde": hoy.isoformat()}
            Parametro().preparar(c, obj, datos, hoy)
            Parametro().aplicar(c, obj, datos, "user_admin", 1)
        assert acceso.vigente(u, int(time.time()))
        ev = None
        for n in range(1, 4):
            ev = fallos.EventoProveedor(
                id=f"event_{n}",
                created_at=datetime.now(UTC),
                event="authentication.password_failed",
                context={"client_id": "client_a"},
                data={"user_id": "user_1", "organization_id": "org_1"},
            )
            with lab.begin() as c:
                assert not fallos.contabilizar(
                    c,
                    ev.model_copy(
                        update={
                            "data": {"organization_id": "org_1", "user_id": "user_X"}
                        }
                    ),
                )
                assert fallos.contabilizar(c, ev)
                assert not fallos.contabilizar(c, ev)
                estado = control.consultar(c, 7)
                assert estado.intentos_fallidos == n and estado.bloqueo_temporal == (
                    n == 3
                )
            assert acceso.vigente(u, int(time.time())) == (n < 3)
    with entidad.en_entidad(entidad.Entidad(2, "org_2")), lab.begin() as c:
        assert ev is not None and not fallos.contabilizar(c, ev)
        assert control.consultar(c, 7).intentos_fallidos == 0
        c.exec_driver_sql(
            "UPDATE Organizacion.Usuarios SET RolesWorkOS='ADMIN',VigenteHastaUTC=DATEADD(day,-1,SYSUTCDATETIME())"
        )
        assert control.consultar(c, 7).fuera_de_vigencia
    with entidad.en_entidad(entidad.Entidad(2, "org_2")):
        assert not acceso.registrar_ingreso(
            Usuario("user_1", "sesion2", "org_2", "", "", ("ADMIN",), ())
        )


@pytest.mark.parametrize("lab", [True], indirect=True)
def test_migracion_intentos_por_entidad(lab):
    for e, limite in ((1, 3), (2, 2)):
        with entidad.en_entidad(entidad.Entidad(e)), lab.begin() as c:
            assert (
                c.scalar(text("SELECT UmbralPersonal FROM Organizacion.Usuarios"))
                == limite
            )
            assert c.scalars(
                text("""
                SELECT v.Valor FROM Parametros.ParametroValor v JOIN Parametros.Parametro p
                ON p.IdParametro=v.IdParametro WHERE p.Clave='SEG_INTENTOS_MAX' AND p.ValorMaximo=3
                ORDER BY v.VigenciaDesde
            """)
            ).all() == ["5", str(limite), "3"]
            c.execute(
                text(
                    "INSERT Organizacion.Usuarios(IdEntidad,UsuarioID,Estado) VALUES(:e,8,'Activo')"
                ),
                {"e": e},
            )
            assert (
                c.scalar(
                    text(
                        "SELECT UmbralPersonal FROM Organizacion.Usuarios WHERE UsuarioID=8"
                    )
                )
                == 3
            )


def test_directorio_comprobante_binario_por_entidad(lab, monkeypatch):
    from app.modules.auth import directorio

    monkeypatch.setattr(directorio, "get_organizacion_id", lambda: "org_A")
    with entidad.en_entidad(entidad.Entidad(1)), lab.begin() as c:
        # E0-08: 202611180801 y 202611180802 en SQL_Latin1_General_CP1_CI_AS.
        c.exec_driver_sql("""
            CREATE TABLE Seguridad.SolicitudAprobacion(
                IdEntidad smallint NOT NULL, IdSolicitud bigint NOT NULL,
                IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
                CodigoTransaccion varchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL,
                HashContenido binary(32), Estado varchar(20), Contenido nvarchar(max),
                SolicitadoPor varchar(64), ResueltoPor varchar(64), IdObjetivo varchar(60),
                IdInternoSolicitante int, IdInternoResolutor int, IdEncargo bigint,
                PRIMARY KEY(IdEntidad,IdSolicitud));
            CREATE TABLE Seguridad.AprobacionAplicada(
                IdEntidad smallint NOT NULL, IdSolicitud bigint NOT NULL,
                IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
                CodigoTransaccion varchar(20) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
                HashContenido binary(32), PRIMARY KEY(IdEntidad,IdSolicitud));
        """)
        c.exec_driver_sql("""
            ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
              ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.SolicitudAprobacion,
              ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.SolicitudAprobacion,
              ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.AprobacionAplicada,
              ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.AprobacionAplicada;
        """)
        c.exec_driver_sql("""
            INSERT Seguridad.DirectorioPersonal(IdEntidad,IdSolicitud) VALUES (1,10),(1,11),(1,12),(1,13),(1,14);
            INSERT Seguridad.SolicitudAprobacion
                (IdEntidad,IdSolicitud,IdOrganizacion,CodigoTransaccion,HashContenido,Estado,Contenido)
            SELECT IdEntidad,IdSolicitud,'org_A','SEG-DIRECTORIO',0x01,'Ejecutada',N'prueba'
            FROM Seguridad.DirectorioPersonal;
            INSERT Seguridad.AprobacionAplicada VALUES
                (1,10,'org_A','SEG-DIRECTORIO',0x01),
                (1,11,'org_A','seg-directorio',0x01),
                (1,12,'org_a','SEG-DIRECTORIO',0x01),
                (1,13,'org_A','SEG-DIRECTORIO',0x02);
        """)
    with entidad.en_entidad(entidad.Entidad(2)), lab.begin() as c:
        c.exec_driver_sql("""
            INSERT Seguridad.AprobacionAplicada VALUES (2,14,'org_A','SEG-DIRECTORIO',0x01);
        """)
    with entidad.en_entidad(entidad.Entidad(1)), lab.begin() as c:
        fila = directorio._solicitud_ejecutada(c, 10)
        assert fila is not None and fila.Contenido == "prueba"
        for solicitud in (11, 12, 13, 14):
            assert directorio._solicitud_ejecutada(c, solicitud) is None
        assert (
            c.scalar(
                text(
                    "SELECT COUNT(*) FROM Seguridad.DirectorioPersonal WHERE AplicadoUTC IS NULL"
                )
            )
            == 5
        )


def test_excepcion_mfa_comprobante_binario_por_entidad(lab, monkeypatch):
    import time

    from fastapi import HTTPException

    from app.modules.auth import excepcion_mfa
    from app.modules.auth import mfa_personal as mfa
    from app.modules.auth.personal import DecisionMfa

    monkeypatch.setattr(mfa, "get_engine", lambda _: lab)
    monkeypatch.setattr(mfa, "admite_excepcion", lambda *_: True)
    with lab.begin() as c:
        # E0-08: 202611180801 fija la intercalación binaria y 202611180802 hereda la de la base.
        c.exec_driver_sql("""
            CREATE TABLE Seguridad.SolicitudAprobacion(
                IdEntidad smallint NOT NULL, IdSolicitud bigint NOT NULL,
                IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
                CodigoTransaccion varchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL,
                HashContenido binary(32), Estado varchar(12), IdObjetivo varchar(60),
                SolicitadoPor varchar(64) COLLATE Latin1_General_100_BIN2,
                ResueltoPor varchar(64) COLLATE Latin1_General_100_BIN2,
                IdInternoSolicitante int, IdInternoResolutor int, IdEncargo bigint,
                PRIMARY KEY(IdEntidad,IdSolicitud));
            CREATE TABLE Seguridad.AprobacionAplicada(
                IdEntidad smallint NOT NULL, IdSolicitud bigint NOT NULL,
                IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
                CodigoTransaccion varchar(20) COLLATE SQL_Latin1_General_CP1_CI_AS NOT NULL,
                HashContenido binary(32), PRIMARY KEY(IdEntidad,IdSolicitud));
        """)
        c.exec_driver_sql("""
            ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
              ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.SolicitudAprobacion,
              ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.SolicitudAprobacion,
              ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.AprobacionAplicada,
              ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.AprobacionAplicada;
        """)
        c.exec_driver_sql(
            "DECLARE @d sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_database',@d"
        )
        c.exec_driver_sql(
            Path("migrations/seguridad/202612301904_seg_i04_mfa.up.sql").read_text(
                encoding="utf8"
            )
        )
    u = Usuario("user_1", "sesion", "org_A", "", "", ("CAJERO",), ())
    inicio = int(time.time())
    with entidad.en_entidad(entidad.Entidad(1)), lab.begin() as c:
        c.exec_driver_sql("""
            INSERT Seguridad.SolicitudAprobacion
                (IdEntidad,IdSolicitud,IdOrganizacion,CodigoTransaccion,HashContenido,Estado,
                 IdObjetivo,SolicitadoPor,ResueltoPor,IdInternoSolicitante,IdInternoResolutor)
            SELECT 1,n,'org_A','SEG-MFA-EXCEPCION',0x01,'Ejecutada','7','user_8','user_9',8,9
            FROM (VALUES(10),(11),(12),(13),(14)) v(n);
            INSERT Seguridad.AprobacionAplicada VALUES
                (1,10,'org_A','SEG-MFA-EXCEPCION',0x01),
                (1,11,'org_A','seg-mfa-excepcion',0x01),
                (1,12,'org_a','SEG-MFA-EXCEPCION',0x01),
                (1,13,'org_A','SEG-MFA-EXCEPCION',0x02);
        """)
    with entidad.en_entidad(entidad.Entidad(2)), lab.begin() as c:
        c.exec_driver_sql(
            "INSERT Seguridad.AprobacionAplicada VALUES (2,14,'org_A','SEG-MFA-EXCEPCION',0x01)"
        )

    def asignar(solicitud):
        with lab.begin() as c:
            c.execute(
                text("""
                UPDATE Organizacion.Usuarios SET SolicitudMfa=:s,ControlesMfa=REPLICATE('x',20),
                  ExcepcionMfaDesdeUTC=DATEADD(minute,-1,SYSUTCDATETIME()),
                  ExcepcionMfaHasta=DATEADD(hour,1,SYSUTCDATETIME()) WHERE UsuarioID=7
            """),
                {"s": solicitud},
            )

    with entidad.en_entidad(entidad.Entidad(1)):
        asignar(10)
        decision = DecisionMfa()
        assert mfa.excepcion_authkit_vigente(u, inicio, True, decision=decision)
        assert decision.solicitud == 10
        # Una sesión ya abierta exige además su propio vínculo con la solicitud.
        assert not mfa.excepcion_authkit_vigente(u, inicio, False)
        with lab.begin() as c:
            estado = excepcion_mfa.consultar(c, 7, "org_A")
            assert estado.id_solicitud == 10 and estado.dentro_de_plazo
        for solicitud in (11, 12, 13, 14):
            asignar(solicitud)
            assert not mfa.excepcion_authkit_vigente(u, inicio, True)
            with lab.begin() as c, pytest.raises(HTTPException) as error:
                excepcion_mfa.consultar(c, 7, "org_A")
            assert error.value.status_code == 404
    with entidad.en_entidad(entidad.Entidad(2)):
        assert not mfa.excepcion_authkit_vigente(u, inicio, True)


@pytest.mark.parametrize("fallos", [2, 3])
def test_ingreso_con_fallos_sin_procesar(lab, monkeypatch, fallos):
    """El acierto llega antes que la tarea. Con la API de eventos simulada."""
    import time
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    import httpx
    from pydantic import SecretStr

    from app.core.security import auth
    from app.core.trazabilidad import en_traza
    from app.modules.auth import control_personal as control
    from app.modules.auth import fallos_personal, personal

    _auditoria(lab)
    cfg = SimpleNamespace(
        workos_eventos_personal=True,
        workos_client_id="cliente",
        workos_api_key=SecretStr("prueba"),
        personal_mfa_obligatorio=False,
    )
    ahora = datetime.now(UTC)
    datos = [
        {
            "id": f"event_{i}",
            "event": "authentication.password_failed",
            "created_at": (ahora - timedelta(seconds=30 - i)).isoformat(),
            "context": {"client_id": "cliente"},
            "data": {"organization_id": "org_1", "user_id": "user_1"},
        }
        for i in range(fallos)
    ]
    cliente = httpx.Client
    monkeypatch.setattr(
        fallos_personal.httpx,
        "Client",
        lambda **kw: cliente(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, json={"data": datos, "list_metadata": {"after": None}}
                )
            ),
            **kw,
        ),
    )
    uno = entidad.Entidad(1, "org_1")
    monkeypatch.setattr(entidad, "resolver", lambda _: uno)
    monkeypatch.setattr(fallos_personal, "get_settings", lambda: cfg)
    monkeypatch.setattr(fallos_personal, "get_organizacion_id", lambda: "org_1")
    monkeypatch.setattr(fallos_personal, "get_engine", lambda _: lab)
    monkeypatch.setattr(personal, "get_settings", lambda: cfg)
    monkeypatch.setattr(auth, "get_engine", lambda _: lab)
    monkeypatch.setattr(auth, "_revocadas", {})
    u = Usuario("user_1", "sid-nueva", "org_1", "", "", ("CAJERO",), ())
    anterior = Usuario("user_1", "sid-anterior", "org_1", "", "", ("CAJERO",), ())
    inicio = int(time.time())
    monkeypatch.setattr(
        personal,
        "_token",
        lambda _: {
            "sub": "user_1",
            "sid": "sid-nueva",
            "org_id": "org_1",
            "client_id": "cliente",
            "auth_time": inicio,
        },
    )
    for numero in (1, 2):
        with entidad.en_entidad(entidad.Entidad(numero)), lab.begin() as c:
            c.exec_driver_sql("UPDATE Organizacion.Usuarios SET RolesWorkOS='CAJERO'")
    with entidad.en_entidad(uno), en_traza("ingreso-1069"):
        assert acceso.registrar_ingreso(anterior)
        with lab.begin() as c:
            c.exec_driver_sql(
                "UPDATE Organizacion.Usuarios SET IngresoPersonalUTC=DATEADD(hour,-1,SYSUTCDATETIME())"
            )
        with control.bloqueo_del_callback() as aviso:
            assert personal.verificar(u, "sellada") is (fallos == 2)
        with lab.connect() as c:
            auditados = [
                tuple(f)
                for f in c.exec_driver_sql("""
                SELECT IDRegistro,JSON_VALUE(Cambios,'$.bloqueo') FROM Auditoria.vw_Bitacora
                WHERE IdCorrelacion='ingreso-1069' AND Hash IS NOT NULL ORDER BY AuditoriaID
            """)
            ]
        if fallos == 2:
            assert aviso.hasta is None
            assert auditados == [("7", "false")] * 2
            assert acceso.registrar_ingreso(u)
            return
        assert aviso.hasta is not None and aviso.hasta > ahora + timedelta(minutes=29)
        assert auditados == [("7", "false"), ("7", "false"), ("7", "true")]
        assert not acceso.registrar_ingreso(u)
        assert not acceso.vigente(anterior, inicio)
        # La sesión abierta antes también queda cerrada, con su motivo.
        auth._recordar_cierre(anterior.id_sesion)
        assert auth.motivo_revocacion(anterior.id_sesion) == "SESION_REVOCADA"
        auth._recordar_cierre("sid-ajena")
        assert auth.motivo_revocacion("sid-ajena") is None
    with entidad.en_entidad(entidad.Entidad(2)):
        assert acceso.vigente(u, inicio)


def test_reintentos_y_concurrencia_no_duplican_fallos(lab):
    """La tarea y el ingreso pueden contar a la vez el mismo evento."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    salida = Barrier(4)

    def contar(evento, *, revertir=False, esperar=False):
        with entidad.en_entidad(entidad.Entidad(1)), lab.connect() as c:
            if esperar:
                salida.wait(timeout=30)
            with c.begin() as tx:
                contado = acceso.procesar(c, evento, "user_1", True)
                if revertir:
                    tx.rollback()
            return contado

    def estado():
        with entidad.en_entidad(entidad.Entidad(1)), lab.connect() as c:
            return tuple(
                c.exec_driver_sql("""
                SELECT ISNULL(IntentosFallidos,0),
                    CASE WHEN BloqueoPersonalHasta IS NULL THEN 0 ELSE 1 END,
                    (SELECT COUNT(*) FROM Seguridad.EventoPersonal)
                FROM Organizacion.Usuarios
            """).one()
            )

    # Una transacción revertida no cuenta y su reintento cuenta una vez.
    assert contar("event_a", revertir=True)
    assert estado() == (0, 0, 0)
    assert contar("event_a")
    assert not contar("event_a")
    assert estado() == (1, 0, 1)
    with ThreadPoolExecutor(4) as hilos:
        simultaneos = list(
            hilos.map(lambda _: contar("event_b", esperar=True), range(4))
        )
    assert sorted(simultaneos) == [False, False, False, True]
    assert estado() == (2, 0, 2)
    assert contar("event_c")
    assert estado() == (3, 1, 3)
    # Releer la ventana con la cuenta bloqueada tampoco suma.
    assert not any(contar(e) for e in ("event_a", "event_b", "event_c"))
    assert estado() == (3, 1, 3)


@pytest.mark.parametrize("caso", ["vinculado", "invitado", "bloqueado"])
def test_cambio_de_roles_aprobado_por_entidad(lab, monkeypatch, caso):
    """Solicitud, decisión y sincronización de un cambio que solo trae roles."""
    from datetime import date, datetime

    from fastapi import HTTPException

    from app.core.security.auth import ROLES
    from app.modules.aprobaciones.congelacion import congelar
    from app.modules.aprobaciones.identidad import Actor
    from app.modules.auth import aprobacion_roles, directorio, service
    from app.modules.auth.politica_roles import PoliticaRoles

    desde, hasta = datetime(2026, 1, 2, 3, 4, 5, 123456), datetime(2099, 1, 1)
    with lab.begin() as c:
        for e in (1, 2):
            c.execute(text("EXEC sys.sp_set_session_context N'IdEntidad',:e"), {"e": e})
            if e == 1:
                c.exec_driver_sql("""
                    ALTER TABLE Organizacion.Usuarios ADD NombreUsuario varchar(60),
                      Nombres varchar(60),Apellidos varchar(60);
                    CREATE TABLE Seguridad.SolicitudAprobacion(
                      IdEntidad smallint NOT NULL,IdSolicitud bigint NOT NULL,
                      IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
                      CodigoTransaccion varchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL,
                      TipoObjetivo varchar(40),IdObjetivo varchar(60),HashContenido binary(32),
                      Estado varchar(20),Contenido nvarchar(max),SolicitadoPor varchar(64),
                      ResueltoPor varchar(64),IdInternoSolicitante int,IdInternoResolutor int,
                      IdEncargo bigint,PRIMARY KEY(IdEntidad,IdSolicitud));
                    CREATE TABLE Seguridad.AprobacionAplicada(
                      IdEntidad smallint NOT NULL,IdSolicitud bigint NOT NULL,
                      IdOrganizacion varchar(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
                      CodigoTransaccion varchar(20),HashContenido binary(32),
                      PRIMARY KEY(IdEntidad,IdSolicitud));
                """)
                c.exec_driver_sql("""
                    ALTER SECURITY POLICY Aislamiento.Entidad_Seguridad
                      ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.SolicitudAprobacion,
                      ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.SolicitudAprobacion,
                      ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Seguridad.AprobacionAplicada,
                      ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Seguridad.AprobacionAplicada;
                """)
            c.execute(
                text("""UPDATE Organizacion.Usuarios SET RolesWorkOS='CAJERO',AgenciaID=1,
                    Email='x@example.test',VigenteDesdeUTC=:d,VigenteHastaUTC=:h,
                    Estado=:estado,KeyUsuario=:llave WHERE UsuarioID=7"""),
                {
                    "d": desde,
                    "h": hasta,
                    "estado": "Invitado" if caso == "invitado" else "Activo",
                    "llave": None if caso == "invitado" else "user_1",
                },
            )

    actores = {
        s: Actor(
            s,
            "org_A",
            None,
            n,
            ("ADMIN",),
            frozenset({directorio.PERMISO, "seg:directorio:aprobar"}),
            (),
        )
        for s, n in (("maker", 10), ("checker", 11))
    }
    aplicadas = []
    for destino, nombre, valor in (
        (directorio, "get_engine", lambda _: lab),
        (directorio, "get_organizacion_id", lambda: "org_A"),
        (service, "get_organizacion_id", lambda: "org_A"),
        (directorio.identidad, "vigente", lambda s, _: actores[s]),
        (directorio, "jornada_abierta_de_usuario", lambda *_, **__: False),
        (directorio.segregacion, "validar_asignacion", lambda *_: None),
        (directorio.agencias_repository, "asignaciones", lambda *_: ["001"]),
        (directorio.audit, "registrar_en_transaccion", lambda *_: None),
        (service, "bloquear_corte_caja", lambda _: None),
        (service, "impedir_edicion_durante_recuperacion", lambda *_, **__: None),
        (service, "_validar_ultimo_admin", lambda *_: None),
        (service, "_resolver_sin_vinculo", lambda *_: None),
        (service, "_aplicar_rol_en_workos", lambda *a: aplicadas.append(a[1:3])),
        (
            directorio.politica_roles,
            "vigente",
            lambda: PoliticaRoles(
                niveles=dict.fromkeys(ROLES, 1), privilegiados=set(), incompatibles=[]
            ),
        ),
    ):
        monkeypatch.setattr(destino, nombre, valor)
    cambio = {"accion": "Cambio", "usuario": 7, "roles": ["ASESOR"]}
    objetivo = directorio.Movimiento.model_validate(cambio).objetivo()
    manejador = directorio.Directorio()
    insertar = text("""
        INSERT Seguridad.SolicitudAprobacion VALUES(CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad')),
          :id,'org_A',:codigo,:tipo,'7',:hash,:estado,:contenido,'maker','checker',10,11,NULL)
    """)

    def leer(e):
        with entidad.en_entidad(entidad.Entidad(e)), lab.connect() as c:
            return tuple(
                c.execute(
                    text("""SELECT RolesWorkOS,VigenteDesdeUTC,VigenteHastaUTC,
                        IIF(CortePersonalUTC IS NULL,0,1) FROM Organizacion.Usuarios
                        WHERE UsuarioID=7""")
                ).one()
            )

    # Una solicitud pendiente de la entidad 2 no interfiere con la 1, y la propia sí
    with entidad.en_entidad(entidad.Entidad(2)), lab.begin() as c:
        c.execute(
            insertar,
            {
                "id": 1,
                "codigo": "SEG-ADMIN-ROL",
                "tipo": aprobacion_roles.TIPO,
                "hash": b"x",
                "estado": "Pendiente",
                "contenido": "{}",
            },
        )
        with pytest.raises(HTTPException, match="SOLICITUD_YA_PENDIENTE"):
            manejador.preparar(c, objetivo, cambio, date.today())
    with entidad.en_entidad(entidad.Entidad(1)):
        with lab.begin() as c:
            plan = manejador.preparar(c, objetivo, cambio, date.today())
            congelado = congelar(
                {
                    "cambio": plan.contenido,
                    "antes": plan.antes,
                    "despues": plan.despues,
                    "version": plan.version,
                }
            )
            datos = {
                "id": 20,
                "codigo": directorio.CODIGO,
                "tipo": "Directorio",
                "hash": congelado.huella,
                "estado": "Pendiente",
                "contenido": congelado.texto,
            }
            c.execute(insertar, datos)
        # Pendiente: la sincronización no aplica nada
        assert not directorio._sincronizar(20)
        assert leer(1) == ("CAJERO", desde, hasta, 0) and aplicadas == []
        with lab.begin() as c:
            manejador.aplicar(c, objetivo, plan.contenido, "maker", 20)
            c.exec_driver_sql(
                "UPDATE Seguridad.SolicitudAprobacion SET Estado='Ejecutada' WHERE IdSolicitud=20"
            )
            c.execute(
                text("""INSERT Seguridad.AprobacionAplicada
                    VALUES(1,20,'org_A','SEG-DIRECTORIO',:hash)"""),
                {"hash": congelado.huella},
            )
        assert leer(1) == ("CAJERO", desde, hasta, 0) and aplicadas == []
        if caso == "bloqueado":
            # El corte urgente posterior a la decisión invalida el cambio aprobado
            with lab.begin() as c:
                c.exec_driver_sql(
                    "UPDATE Organizacion.Usuarios SET Estado='Bloqueado' WHERE UsuarioID=7"
                )
            with pytest.raises(HTTPException, match="SOLICITUD_DESACTUALIZADA"):
                directorio._sincronizar(20)
            assert leer(1)[:3] == ("CAJERO", desde, hasta) and aplicadas == []
            return
        assert directorio._sincronizar(20)
        assert not directorio._sincronizar(20)
    assert aplicadas == [("user_1" if caso == "vinculado" else None, ("ASESOR",))]
    assert leer(1) == ("ASESOR", desde, hasta, 1)
    assert leer(2) == ("CAJERO", desde, hasta, 0)
