"""Publicación y permisos HTTP con SQL Server en una base local desechable."""

import json
import os
from contextlib import closing, nullcontext
from csv import DictReader
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.api.middleware import TraceIdMiddleware
from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad, en_entidad, instalar_contexto
from app.core.security import audit, plataforma
from app.modules.aprobaciones.registro import Objetivo
from app.modules.atm import terminales_repository as atm_repository
from app.modules.boveda import repository as boveda_repository
from app.modules.caja import repository as caja_repository
from app.modules.catalogos import (
    administracion,
    aprobacion,
    clases_documento_cliente,
    denominaciones,
    instituciones_financieras,
    motivos_operativos,
    oficiales,
    tipos_direccion,
    tipos_retencion,
    vigencia_ubicaciones,
)
from app.modules.catalogos import (
    repository as catalogos_repository,
)
from app.modules.catalogos.router import router as catalogos_router
from app.modules.clientes import documentos_identidad, relaciones
from app.modules.clientes import repository as clientes_repository
from app.modules.clientes.aprobacion_documentos import Catalogo as CatalogoDocumentos
from app.modules.clientes.schemas import ConsultaDocumentoBody
from app.modules.cuentas import estado_operativo
from app.modules.organizacion import repository as organizacion_repository
from app.modules.parametros import service as parametros
from app.modules.parametros.denominaciones_serie import billetes_activos
from app.modules.tarjetas import repository as tarjetas_repository
from scripts.generar_aislamiento import _base, politicas
from scripts.preparar_profesiones_par_i02 import FUENTE as FUENTE_CES
from scripts.preparar_profesiones_par_i02 import TOTAL_TITULACIONES, preparar
from tests.sesion import simular_sesion, usuario_con_roles
from tests.unit.test_par_i02_oficiales import CSV, FUENTE

pytestmark = pytest.mark.skipif(
    os.getenv("PAR_I02_SQL_LOCAL") != "1",
    reason="Requiere SQL Server aislado en 127.0.0.1:11435.",
)
MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612281750_par_i02_ediciones_oficiales"
)
_OPCIONES_DINAMICAS = administracion._opciones_dinamicas


def test_denominaciones_con_vigencia_preservan_aprobaciones_e_historico(
    motor_oficial, monkeypatch, app_catalogos_vigencia
):
    migracion = MIGRACION.with_name(
        "202612302030_par_i02_vigencia_denominaciones.up.sql"
    ).read_text(encoding="utf-8")
    fecha = date(2026, 12, 30)
    monkeypatch.setattr(denominaciones, "hoy", lambda: fecha)
    aprobador = aprobacion.CatalogoConAprobacion("denominaciones")
    existente = Objetivo("Denominacion", "2", None)
    with motor_oficial.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.Denominacion (
                IdDenominacion int IDENTITY PRIMARY KEY,
                TipoPieza varchar(10) NOT NULL, Valor decimal(9,2) NOT NULL,
                Descripcion nvarchar(50) NOT NULL, Estado char(1) NOT NULL DEFAULT 'A',
                UNIQUE (TipoPieza,Valor)
            );
            EXEC sys.sp_addextendedproperty N'multientidad', N'Común',
                N'SCHEMA', N'Catalogo', N'TABLE', N'Denominacion';
            INSERT Catalogo.Denominacion(TipoPieza,Valor,Descripcion)
            VALUES ('Billete',10,N'Vigente'),('Billete',5,N'Existente');
            DECLARE @base sysname=DB_NAME();
            EXEC sys.sp_set_session_context N'migration_database', @base;
        """)
        version_previa = aprobador.version(conn, existente)
        conn.exec_driver_sql(migracion)
        conn.exec_driver_sql(migracion)
        assert aprobador.version(conn, existente) == version_previa

        editar = {"accion": "editar", "cuerpo": {"vigenciaHasta": "2026-12-29"}}
        aprobador.aplicar(conn, existente, editar, "qa", 1)
        assert aprobador.version(conn, existente) != version_previa
        alta = {
            "accion": "crear",
            "cuerpo": {
                "tipoPieza": "Billete",
                "valor": "20.00",
                "descripcion": "Programado",
                "vigenciaDesde": "2026-12-31",
            },
        }
        nueva = Objetivo("Denominacion", "nuevo-Billete-20.00", None)
        voto = aprobador.preparar(conn, nueva, alta, fecha)
        assert voto.contenido["cuerpo"]["vigenciaDesde"] == "2026-12-31"
        aprobador.aplicar(conn, nueva, voto.contenido, "qa", 2)

        assert caja_repository.valores_denominaciones(
            conn, [1, 2, 3], solo_activas=True
        ) == {1: Decimal("10.00")}
        assert caja_repository.valores_denominaciones(conn, [2]) == {2: Decimal("5.00")}
        denominacion_programada = atm_repository.denominacion(conn, 3)
        assert denominacion_programada is not None
        assert denominacion_programada["estado"] == "I"
        denominacion_existente = atm_repository.denominacion(
            conn, 2, validar_vigencia=False
        )
        assert denominacion_existente is not None
        assert denominacion_existente["estado"] == "A"
        assert boveda_repository.denominaciones(conn, [2])[2]["valor"] == Decimal(
            "5.00"
        )
        assert (
            boveda_repository.denominaciones(conn, [2], validar_vigencia=False)[2][
                "estado"
            ]
            == "A"
        )
        assert billetes_activos(conn, frozenset(map(Decimal, [5, 10, 20]))) == {
            1: Decimal("10.00")
        }

    simular_sesion(app_catalogos_vigencia, usuario_con_roles("ASESOR"))
    with TestClient(app_catalogos_vigencia) as http:
        respuesta = http.get("/catalogos/denominaciones")
        assert respuesta.status_code == 200, respuesta.json()
        assert [fila["idDenominacion"] for fila in respuesta.json()] == [1]


def test_retenciones_futuras_excluidas_en_http_y_en_operaciones(
    motor_oficial, monkeypatch, app_catalogos_vigencia
):
    migracion = MIGRACION.with_name(
        "202612302010_par_i02_vigencia_tipos_retencion.up.sql"
    ).read_text(encoding="utf-8")
    monkeypatch.setattr(tipos_retencion, "hoy", lambda: date(2026, 12, 30))
    with motor_oficial.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.TipoRetencion (
                Codigo varchar(20) NOT NULL PRIMARY KEY,
                Nombre nvarchar(60) NOT NULL, Estado char(1) NOT NULL
            );
            EXEC sys.sp_addextendedproperty N'multientidad', N'Común',
                N'SCHEMA', N'Catalogo', N'TABLE', N'TipoRetencion';
            INSERT Catalogo.TipoRetencion VALUES
                ('OrdenJudicial', N'Orden judicial', 'A'),
                ('GarantiaCredito', N'Garantía de crédito', 'A'),
                ('Administrativa', N'Administrativa', 'A');
            DECLARE @base sysname=DB_NAME();
            EXEC sys.sp_set_session_context N'migration_database', @base;
        """)
        assert len(tipos_retencion.listar(conn)) == 3
        conn.exec_driver_sql(migracion)
        conn.exec_driver_sql(migracion)

    app = app_catalogos_vigencia
    ruta = "/catalogos/administracion/tipos-retencion"
    inicio = {"vigenciaDesde": "2026-12-31"}
    admin = usuario_con_roles("ADMIN")
    with TestClient(app) as cliente:
        simular_sesion(app, replace(admin, id_interno=2))
        assert cliente.patch(f"{ruta}/GarantiaCredito", json=inicio).status_code == 403

        simular_sesion(app, replace(admin, id_interno=1))
        futura = cliente.patch(f"{ruta}/GarantiaCredito", json=inicio)
        vencida = cliente.patch(
            f"{ruta}/Administrativa", json={"vigenciaHasta": "2026-12-29"}
        )
        assert futura.status_code == 200, futura.json()
        assert vencida.status_code == 200, vencida.json()
        trazas = {futura.headers["x-request-id"], vencida.headers["x-request-id"]}
        assert futura.json()["vigenciaDesde"] == "2026-12-31"
        assert vencida.json()["vigenciaHasta"] == "2026-12-29"

        simular_sesion(app, usuario_con_roles("ASESOR"))
        respuesta = cliente.get("/catalogos/tipos-retencion")
        assert respuesta.status_code == 200, respuesta.json()
        assert respuesta.json() == [
            {"codigo": "OrdenJudicial", "nombre": "Orden judicial"}
        ]

    with motor_oficial.begin() as conn:
        catalogo = administracion._catalogo("tipos-retencion", conn)
        assert "vigenciaDesde" in catalogo.editables
        assert len(administracion.listar(conn, "tipos-retencion")) == 3
        tipos_retencion.exigir_seleccionable(conn, "OrdenJudicial")
        for tipo in ("GarantiaCredito", "Administrativa"):
            with pytest.raises(HTTPException) as error:
                tipos_retencion.exigir_seleccionable(conn, tipo)
            assert error.value.status_code == 422
        eventos = conn.exec_driver_sql(
            "SELECT Contenido FROM Auditoria.EventoPendiente"
        )
        assert {
            json.loads(evento)["correlacion"] for evento in eventos.scalars()
        } == trazas


def test_amortizacion_con_vigencia_excluye_futuros_y_preserva_administracion(
    motor_oficial, monkeypatch
):
    migracion = MIGRACION.with_name(
        "202612292310_par_i02_vigencia_amortizacion"
    ).with_suffix(".up.sql")
    monkeypatch.setattr(catalogos_repository, "hoy", lambda: date(2026, 12, 29))
    with motor_oficial.connect() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.SistemaAmortizacion (
                Codigo varchar(10) PRIMARY KEY, Nombre varchar(60) NOT NULL,
                Descripcion varchar(250) NOT NULL, Estado char(1) DEFAULT 'A'
            );
            EXEC sys.sp_addextendedproperty N'multientidad', N'Común',
                 N'SCHEMA', N'Catalogo', N'TABLE', N'SistemaAmortizacion';
            INSERT Catalogo.SistemaAmortizacion (Codigo, Nombre, Descripcion)
            VALUES ('FRANCES', 'Francés', 'Cuota fija'), ('ALEMAN', 'Alemán', 'Capital fijo');
            DECLARE @base sysname=DB_NAME();
            EXEC sys.sp_set_session_context N'migration_database', @base;
        """)
        conn.commit()
        for _ in range(2):
            conn.exec_driver_sql(migracion.read_text(encoding="utf-8"))
            conn.commit()
        conn.exec_driver_sql("""
           UPDATE Catalogo.SistemaAmortizacion SET VigenciaDesde='2026-12-30' WHERE Codigo='ALEMAN';
        """)
        conn.commit()

    app = FastAPI()
    app.include_router(catalogos_router)
    simular_sesion(app, usuario_con_roles("ADMIN"))

    def conexion():
        with motor_oficial.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    with TestClient(app) as cliente:
        respuesta = cliente.get("/catalogos/sistemas-amortizacion")
        assert respuesta.status_code == 200, respuesta.json()
        assert [fila["codigo"] for fila in respuesta.json()] == ["FRANCES"]

    with motor_oficial.connect() as conn, conn.begin():
        assert [
            fila["codigo"]
            for fila in catalogos_repository.listar_sistemas_amortizacion(
                conn, bloquear=True
            )
        ] == ["FRANCES"]
        catalogo = administracion._catalogo("sistemas-amortizacion", conn)
        filas = conn.execute(text(catalogo.listar)).mappings().all()
        assert {fila["codigo"] for fila in filas} == {"FRANCES", "ALEMAN"}
        assert administracion._configuracion_alta(catalogo).insertar is not None


def test_clases_documentales_con_vigencia_en_sql_server(motor_oficial, monkeypatch):
    migracion = MIGRACION.with_name(
        "202612301840_par_i02_vigencia_clase_documental.up.sql"
    ).read_text(encoding="utf-8")
    monkeypatch.setattr(clases_documento_cliente, "hoy", lambda: date(2026, 12, 30))
    with motor_oficial.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.ClaseDocumentoCliente (
                Codigo varchar(30) NOT NULL PRIMARY KEY, Nombre nvarchar(80) NOT NULL,
                ObligatorioNatural bit NOT NULL, ObligatorioJuridico bit NOT NULL,
                Estado char(1) NOT NULL
            );
            EXEC sys.sp_addextendedproperty N'multientidad', N'Común',
                 N'SCHEMA', N'Catalogo', N'TABLE', N'ClaseDocumentoCliente';
            INSERT Catalogo.ClaseDocumentoCliente VALUES
                ('ACTUAL',N'Actual',0,0,'A'),('FUTURA',N'Futura',0,0,'A'),
                ('PASAPORTE_DATOS',N'Pasaporte',0,0,'A');
        """)
        assert {r["codigo"] for r in clases_documento_cliente.listar(conn)} == {
            "ACTUAL",
            "FUTURA",
            "PASAPORTE_DATOS",
        }
    for _ in range(2):
        with motor_oficial.begin() as conn:
            conn.exec_driver_sql("""
                DECLARE @base sysname=DB_NAME();
                EXEC sys.sp_set_session_context N'migration_database', @base;
            """)
            conn.exec_driver_sql(migracion)
    with motor_oficial.begin() as conn:
        conn.exec_driver_sql("""
            UPDATE Catalogo.ClaseDocumentoCliente SET VigenciaDesde='20261231' WHERE Codigo='FUTURA';
            UPDATE Catalogo.ClaseDocumentoCliente SET VigenciaHasta='20261230' WHERE Codigo='ACTUAL';
        """)
        assert {r["codigo"] for r in clases_documento_cliente.listar(conn)} == {
            "ACTUAL",
            "PASAPORTE_DATOS",
        }
        assert (
            clases_documento_cliente.disponible(conn, "ACTUAL", bloquear=True)
            == "ACTUAL"
        )
        assert (
            clases_documento_cliente.disponible(conn, "FUTURA", bloquear=True) is None
        )
        filas = {
            f["id"]: f for f in administracion.listar(conn, "clases-documento-cliente")
        }
        assert set(filas) == {"ACTUAL", "FUTURA", "PASAPORTE_DATOS"}
        assert filas["PASAPORTE_DATOS"]["vigenciaProtegida"]
    with (
        pytest.raises(DBAPIError, match="CK_ClaseDocumentoCliente_Vigencia"),
        motor_oficial.begin() as conn,
    ):
        conn.exec_driver_sql("""
            UPDATE Catalogo.ClaseDocumentoCliente SET VigenciaHasta='20261230' WHERE Codigo='FUTURA';
        """)
    with (
        pytest.raises(DBAPIError, match="CK_ClaseDocumentoCliente_EvidenciaVigencia"),
        motor_oficial.begin() as conn,
    ):
        conn.exec_driver_sql("""
            UPDATE Catalogo.ClaseDocumentoCliente SET VigenciaDesde='20261231'
            WHERE Codigo='PASAPORTE_DATOS';
        """)


@pytest.fixture
def motor_oficial():
    clave = os.environ["PAR_I02_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;DATABASE="
    )
    nombre = f"BankingPAROficial_{uuid4().hex}"
    with closing(
        pyodbc.connect(cadena + "master", autocommit=True, timeout=8)
    ) as master:
        master.execute(f"CREATE DATABASE [{nombre}]")
        motor = None
        try:
            with closing(
                pyodbc.connect(cadena + nombre, autocommit=True, timeout=8)
            ) as conn:
                _instalar(conn, nombre)
            motor = create_engine(
                "mssql+pyodbc://",
                creator=lambda: pyodbc.connect(cadena + nombre, timeout=8),
            )
            instalar_contexto(motor)
            yield motor
        finally:
            if motor is not None:
                motor.dispose()
            master.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{nombre}]")


def _instalar(conn: pyodbc.Connection, nombre: str) -> None:
    conn.execute("EXEC sys.sp_set_session_context N'migration_database',?", nombre)
    conn.execute("CREATE SCHEMA Catalogo")
    conn.execute("CREATE SCHEMA Auditoria")
    conn.execute("""
        CREATE TABLE Catalogo.Prueba(IdEntidad smallint NOT NULL);
        CREATE TABLE Auditoria.EventoPendiente (
            IdEvento uniqueidentifier PRIMARY KEY, CodigoEvento varchar(60) NOT NULL,
            Contenido nvarchar(max) NOT NULL
        );
    """)
    conn.execute(_base()["00_base.up.sql"])
    archivos = politicas(
        [
            {
                "esquema": "Catalogo",
                "tabla": "Prueba",
                "grupo": "Propia",
                "tipo": "smallint",
            }
        ]
    )
    conn.execute(archivos["10_politica_Catalogo.up.sql"])
    conn.execute(archivos["activar_Catalogo.sql"])
    up = MIGRACION.with_suffix(".up.sql").read_text(encoding="utf-8")
    down = MIGRACION.with_suffix(".down.sql").read_text(encoding="utf-8")
    conn.execute(up)
    conn.execute(up)
    conn.execute(down)
    conn.execute(down)
    conn.execute(up)


def _cliente(motor: Engine, entidad: int, actor: int) -> TestClient:
    app = FastAPI()
    app.include_router(oficiales.router)
    simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_interno=actor))

    @app.middleware("http")
    async def fijar_entidad(request: Request, call_next):
        with en_entidad(Entidad(entidad)):
            return await call_next(request)

    def conexion():
        with motor.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    return TestClient(app)


def test_vigencia_ubicaciones_filtra_selecciones_y_conserva_historia(
    motor_oficial, monkeypatch
):
    migracion = MIGRACION.with_name("202612291620_par_i02_vigencia_ubicaciones")
    up = migracion.with_suffix(".up.sql").read_text(encoding="utf-8")
    down = migracion.with_suffix(".down.sql").read_text(encoding="utf-8")
    with motor_oficial.connect() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.Paises (
                CodigoPais char(3) PRIMARY KEY, CodigoNumerico char(3) NOT NULL,
                NombrePais varchar(100) NOT NULL, Estado char(1) NOT NULL DEFAULT 'A'
            );
            CREATE TABLE Catalogo.Ciudad (
                IdCiudad int IDENTITY PRIMARY KEY, CodigoPais char(3) NOT NULL REFERENCES Catalogo.Paises(CodigoPais),
                Nombre varchar(80) NOT NULL, Provincia varchar(80) NOT NULL, Estado char(1) NOT NULL DEFAULT 'A'
            );
            INSERT Catalogo.Paises VALUES ('AAA','101','País de referencia','A'),
                                          ('BBB','102','País programado','A');
            INSERT Catalogo.Ciudad (CodigoPais,Nombre,Provincia,Estado)
            VALUES ('AAA','Ciudad de referencia','Provincia','A'),
                   ('AAA','Ciudad programada','Provincia','A'),
                   ('BBB','Ciudad del país programado','Provincia','A');
            EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Común',
                @level0type=N'SCHEMA',@level0name=N'Catalogo',@level1type=N'TABLE',@level1name=N'Paises';
            EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Común',
                @level0type=N'SCHEMA',@level0name=N'Catalogo',@level1type=N'TABLE',@level1name=N'Ciudad';
            DECLARE @destino sysname=DB_NAME();
            EXEC sys.sp_set_session_context @key=N'migration_database',@value=@destino;
        """)
        conn.commit()
        for sql in (up, up, down, down, up):
            conn.exec_driver_sql(sql)
            conn.commit()

    app = FastAPI()
    app.include_router(catalogos_router)
    app.add_middleware(TraceIdMiddleware)

    def conexion():
        with motor_oficial.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    monkeypatch.setattr(plataforma, "_consultar", lambda id_: id_ == 1)
    monkeypatch.setattr(administracion, "funcion_pendiente", lambda *_: nullcontext())
    obtener_opciones = administracion._opciones_dinamicas
    monkeypatch.setattr(
        administracion,
        "_opciones_dinamicas",
        lambda conn, origen: (
            obtener_opciones(conn, origen) if origen == "paises" else []
        ),
    )
    monkeypatch.setattr(audit, "registrar", lambda *_: None)
    usuario = usuario_con_roles("ADMIN")
    cuerpo = {"vigenciaDesde": "2026-12-30", "vigenciaHasta": "2026-12-30"}
    trazas = {}
    with TestClient(app) as http:
        with en_entidad(Entidad(42)):
            simular_sesion(app, replace(usuario, id_interno=2))
            assert (
                http.patch(
                    "/catalogos/administracion/paises/BBB", json=cuerpo
                ).status_code
                == 403
            )
            assert (
                http.patch(
                    "/catalogos/administracion/ciudades/2", json=cuerpo
                ).status_code
                == 403
            )
        with en_entidad(Entidad(41)):
            simular_sesion(app, replace(usuario, id_interno=1))
            invalido = http.patch(
                "/catalogos/administracion/ciudades/2",
                json={**cuerpo, "vigenciaHasta": "2026-12-29"},
            )
            assert invalido.status_code == 422, invalido.json()
            assert invalido.json()["traceId"] == invalido.headers["X-Request-Id"]
            for camino in (
                "/catalogos/administracion/paises/BBB",
                "/catalogos/administracion/ciudades/2",
            ):
                editado = http.patch(camino, json=cuerpo)
                assert editado.status_code == 200, editado.json()
                assert editado.json()["vigenciaHasta"] == cuerpo["vigenciaHasta"]
                trazas[camino.rsplit("/", 1)[1]] = editado.headers["X-Request-Id"]

        simular_sesion(app, replace(usuario, id_interno=2))
        for dia in (29, 30, 31):
            monkeypatch.setattr(
                vigencia_ubicaciones, "hoy", lambda d=dia: date(2026, 12, d)
            )
            diario = dia == 30
            for entidad in (41, 42):
                with en_entidad(Entidad(entidad)):
                    paises = http.get("/catalogos/paises")
                    assert paises.status_code == 200, paises.json()
                    assert {f["codigoPais"] for f in paises.json()} == (
                        {"AAA", "BBB"} if diario else {"AAA"}
                    )
                    descriptor = http.get("/catalogos/administracion")
                    assert descriptor.status_code == 200, descriptor.json()
                    [ciudad] = [
                        c for c in descriptor.json() if c["clave"] == "ciudades"
                    ]
                    [pais] = [
                        c for c in ciudad["camposAlta"] if c["nombre"] == "codigoPais"
                    ]
                    assert pais["opciones"] == (["AAA", "BBB"] if diario else ["AAA"])
                    ciudades = http.get("/catalogos/paises/AAA/ciudades?q=CIUDAD")
                    assert ciudades.status_code == 200, ciudades.json()
                    assert {f["idCiudad"] for f in ciudades.json()} == (
                        {1, 2} if diario else {1}
                    )
                    assert http.get("/catalogos/paises/BBB/ciudades").status_code == (
                        200 if diario else 404
                    )
                with motor_oficial.connect() as conn:
                    assert clientes_repository.existe_pais(conn, "BBB") == diario
                    assert clientes_repository.existe_ciudad(conn, 2, "AAA") == diario
                    assert organizacion_repository.existe_ciudad(conn, 2) == diario
                    assert tarjetas_repository.existe_ciudad(conn, 3) == diario
        historico = http.get("/catalogos/administracion/ciudades")
        assert historico.status_code == 200, historico.json()
        assert {f["id"] for f in historico.json()} == {"1", "2", "3"}

        simular_sesion(app, replace(usuario, id_interno=1))
        alta_pais = http.post(
            "/catalogos/administracion/paises",
            json={
                "codigoPais": "CCC",
                "codigoNumerico": "103",
                "nombrePais": "País nuevo",
                **cuerpo,
            },
        )
        assert alta_pais.status_code == 201, alta_pais.json()
        assert alta_pais.json()["vigenciaDesde"] == cuerpo["vigenciaDesde"]
        no_vigente = http.post(
            "/catalogos/administracion/ciudades",
            json={"codigoPais": "CCC", "provincia": "Provincia", "nombre": "Inválida"},
        )
        assert (no_vigente.status_code, no_vigente.json()["code"]) == (
            422,
            "REFERENCIA_INVALIDA",
        )
        alta_ciudad = http.post(
            "/catalogos/administracion/ciudades",
            json={
                "codigoPais": "AAA",
                "provincia": "Provincia",
                "nombre": "Ciudad nueva",
                **cuerpo,
            },
        )
        assert alta_ciudad.status_code == 201, alta_ciudad.json()
        assert alta_ciudad.json()["vigenciaHasta"] == cuerpo["vigenciaHasta"]
        assert "CCC" not in {
            f["codigoPais"] for f in http.get("/catalogos/paises").json()
        }
        assert 4 not in {
            f["idCiudad"] for f in http.get("/catalogos/paises/AAA/ciudades").json()
        }

    with motor_oficial.connect() as conn:
        with pytest.raises(
            DBAPIError, match="Existen vigencias de países configuradas"
        ):
            conn.exec_driver_sql(down)
        conn.rollback()
        eventos = conn.execute(
            text("SELECT Contenido FROM Auditoria.EventoPendiente")
        ).scalars()
        auditados = [json.loads(e) for e in eventos]
        assert {e["idObjetivo"] for e in auditados} == {"2", "4", "BBB", "CCC"}
        assert all(e["resultado"] == "Exitoso" for e in auditados)
        assert {
            e["idObjetivo"]: e["correlacion"]
            for e in auditados
            if e["idObjetivo"] in trazas
        } == trazas


@pytest.fixture
def app_catalogos_vigencia(motor_oficial, monkeypatch):
    app = FastAPI()
    app.include_router(catalogos_router)
    app.add_middleware(TraceIdMiddleware)

    def conexion():
        with motor_oficial.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    monkeypatch.setattr(plataforma, "_consultar", lambda id_: id_ == 1)
    monkeypatch.setattr(audit, "registrar", lambda *_: None)
    return app


def test_seccion_ciiu_vigente_en_selector_y_alta(
    motor_oficial, monkeypatch, app_catalogos_vigencia
):
    with motor_oficial.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.ActividadEconomica (
                IdActividadEconomica int IDENTITY PRIMARY KEY, CodigoCIIU varchar(2),
                Nivel tinyint, Estado char(1), VersionCIIU varchar(8),
                Descripcion nvarchar(200), AreaActividad nvarchar(100),
                IdActividadPadre int NULL, FechaRegistro datetime2 NULL,
                VigenciaDesde date NOT NULL DEFAULT '00010101', VigenciaHasta date NULL
            );
            INSERT Catalogo.ActividadEconomica
                (CodigoCIIU,Nivel,Estado,VersionCIIU,Descripcion,VigenciaDesde,VigenciaHasta)
            VALUES ('A',1,'A','4.0',N'Vigente','20260101',NULL),
                   ('B',1,'A','4.0',N'Futura','20261230',NULL),
                   ('C',1,'A','4.0',N'Vencida','20260101','20261228'),
                   ('D',1,'I','4.0',N'Inactiva','20260101',NULL);
        """)
    monkeypatch.setattr(administracion, "hoy", lambda: date(2026, 12, 29))
    monkeypatch.setattr(
        administracion,
        "_opciones_dinamicas",
        lambda conn, origen: (
            _OPCIONES_DINAMICAS(conn, origen) if origen == "secciones-ciiu" else []
        ),
    )
    usuario = replace(usuario_con_roles("ADMIN"), id_interno=1)
    simular_sesion(app_catalogos_vigencia, usuario)
    with en_entidad(Entidad(41)), TestClient(app_catalogos_vigencia) as http:
        catalogos = http.get("/catalogos/administracion")
        assert catalogos.status_code == 200, catalogos.json()
        [ciiu] = [c for c in catalogos.json() if c["clave"] == "actividades-economicas"]
        [seccion] = [f for f in ciiu["camposAlta"] if f["nombre"] == "seccion"]
        assert seccion["opciones"] == ["A"]
        ruta = "/catalogos/administracion/actividades-economicas"
        alta = {"codigoCiiu": "01", "descripcion": "División sintética"}
        for codigo in ("B", "C", "D"):
            rechazo = http.post(ruta, json={**alta, "seccion": codigo})
            assert (rechazo.status_code, rechazo.json()["code"]) == (
                422,
                "REFERENCIA_INVALIDA",
            )
        creada = http.post(ruta, json={**alta, "seccion": "A"})
        assert creada.status_code == 201, creada.json()
        assert creada.json()["codigoCiiu"] == "01"
        assert len(http.get(ruta).json()) == 5


def test_tipos_documento_programados_conservan_consulta_historica(
    motor_oficial, monkeypatch, app_catalogos_vigencia
):
    migracion = MIGRACION.with_name(
        "202612302110_par_i02_vigencia_tipos_documento.up.sql"
    ).read_text(encoding="utf-8")
    ddl = (MIGRACION.parents[2] / "linea_base/cooperativa.sql").read_text(
        encoding="utf-8"
    )
    inicio = ddl.index("CREATE TABLE [Catalogo].[TipoDocumentoIdentidad]")
    fecha = date(2026, 12, 30)
    monkeypatch.setattr(parametros, "hoy", lambda: fecha)
    catalogo = CatalogoDocumentos()
    objetivo = Objetivo("TipoDocumentoIdentidad", "SINT", None)
    cambio = {
        "nombre": "Identificación sintética",
        "algoritmo": "NINGUNO",
        "patronCaracteres": "ALFANUMERICO",
        "longitudMinima": 3,
        "longitudMaxima": 10,
        "aplicaNatural": True,
        "aplicaJuridico": False,
        "requierePais": False,
        "requiereVencimiento": False,
        "permitePrincipal": True,
        "accionAlVencer": "Avisar",
        "activo": True,
        "motivo": "Validación del catálogo común",
    }
    with motor_oficial.begin() as conn:
        conn.exec_driver_sql(ddl[inicio : ddl.index("\nGO", inicio)])
        conn.exec_driver_sql("""
            EXEC sys.sp_addextendedproperty N'multientidad', N'Común',
                N'SCHEMA', N'Catalogo', N'TABLE', N'TipoDocumentoIdentidad';
        """)
        catalogo.aplicar(conn, objetivo, cambio, "solicitante-qa", 1)
        [legado] = documentos_identidad.listar_tipos(conn)
        assert legado.activo and not legado.admite_vigencia
    for _ in range(2):
        with motor_oficial.begin() as conn:
            conn.exec_driver_sql("""
                DECLARE @base sysname=DB_NAME();
                EXEC sys.sp_set_session_context N'migration_database', @base;
            """)
            conn.exec_driver_sql(migracion)
    with motor_oficial.begin() as conn:
        actualizar = {
            **cambio,
            "version": catalogo.version(conn, objetivo),
            "vigenciaDesde": "2026-12-31",
            "vigenciaHasta": "2027-01-02",
        }
        with pytest.raises(HTTPException) as error:
            catalogo.preparar(
                conn, objetivo, {**actualizar, "vigenciaHasta": "2026-12-30"}, fecha
            )
        assert error.value.status_code == 422
        plan = catalogo.preparar(conn, objetivo, actualizar, fecha)
        assert plan.antes["vigencia_desde"] is None
        assert plan.despues["vigencia_desde"] == "2026-12-31"
        catalogo.aplicar(conn, objetivo, actualizar, "solicitante-qa", 2)
        assert not documentos_identidad.tipo_vigente(conn, "SINT", fecha)
        assert documentos_identidad.tipo_vigente(conn, "SINT", date(2026, 12, 31))
        assert documentos_identidad.tipo_vigente(conn, "SINT", date(2027, 1, 2))
        assert not documentos_identidad.tipo_vigente(conn, "SINT", date(2027, 1, 3))
        assert documentos_identidad.validar(
            conn, ConsultaDocumentoBody(tipo_documento="SINT", numero="ABC")
        )["Activo"]
        # Una edición legacy solo cambia los campos que conoce.
        catalogo.aplicar(
            conn,
            objetivo,
            {**cambio, "version": catalogo.version(conn, objetivo)},
            "solicitante-qa",
            3,
        )
        assert not documentos_identidad.tipo_vigente(conn, "SINT", fecha)

    simular_sesion(app_catalogos_vigencia, usuario_con_roles("ADMIN"))
    with TestClient(app_catalogos_vigencia) as http:
        for id_entidad in (41, 42):
            with en_entidad(Entidad(id_entidad)):
                ruta = "/catalogos/tipos-documento"
                seleccion = http.get(ruta)
                assert seleccion.status_code == 200 and seleccion.json() == []
                resultado = http.get(ruta, params={"incluirNoVigentes": "true"})
                assert resultado.status_code == 200, resultado.json()
                [fila] = resultado.json()
                assert fila["activo"] and fila["admiteVigencia"] and not fila["vigente"]
                assert fila["vigenciaHasta"] == "2027-01-02"

    with (
        pytest.raises(DBAPIError, match="CK_TipoDocumentoIdentidad_Vigencia"),
        motor_oficial.begin() as conn,
    ):
        conn.exec_driver_sql("""
            UPDATE Catalogo.TipoDocumentoIdentidad SET VigenciaHasta='20261230'
            WHERE Codigo='SINT';
        """)


def test_vigencia_tipos_relacion_filtra_altas_y_conserva_catalogo(
    motor_oficial, monkeypatch, app_catalogos_vigencia
):
    from app.modules.catalogos import router as api

    monkeypatch.setattr(api, "hoy", lambda: date(2026, 12, 30))
    migracion = MIGRACION.with_name(
        "202612302120_par_i02_vigencia_tipos_relacion.up.sql"
    ).read_text(encoding="utf-8")
    verificador = (
        MIGRACION.parents[2]
        / "scripts/sql/multientidad/verificar_par_i02_tipo_relacion.sql"
    ).read_text(encoding="utf-8")
    with motor_oficial.begin() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.TipoRelacionCliente (
                Codigo varchar(20) NOT NULL PRIMARY KEY,
                Nombre nvarchar(60) NOT NULL, Estado char(1) NOT NULL
            );
            EXEC sys.sp_addextendedproperty N'multientidad', N'Común',
                N'SCHEMA', N'Catalogo', N'TABLE', N'TipoRelacionCliente';
            INSERT Catalogo.TipoRelacionCliente VALUES
                ('Tutor', N'Tutor', 'A'), ('Firmante', N'Firmante', 'A'),
                ('Referencia', N'Referencia', 'I');
        """)
        assert relaciones.tipos_para_alta(conn, date(2026, 12, 30)) == [
            "Firmante",
            "Tutor",
        ]
    for _ in range(2):
        with motor_oficial.begin() as conn:
            conn.exec_driver_sql("""
                DECLARE @base sysname=DB_NAME();
                EXEC sys.sp_set_session_context N'migration_database', @base;
            """)
            conn.exec_driver_sql(migracion)
    ruta = "/catalogos/administracion/tipos-relacion-cliente"
    simular_sesion(
        app_catalogos_vigencia, replace(usuario_con_roles("ADMIN"), id_interno=2)
    )
    with TestClient(app_catalogos_vigencia) as http:
        cambio = {"vigenciaDesde": "2026-12-31", "vigenciaHasta": "2026-12-31"}
        with en_entidad(Entidad(41)):
            respuesta = http.patch(f"{ruta}/Firmante", json=cambio)
            assert respuesta.status_code == 403
        simular_sesion(
            app_catalogos_vigencia, replace(usuario_con_roles("ADMIN"), id_interno=1)
        )
        with en_entidad(Entidad(41)):
            respuesta = http.patch(f"{ruta}/Firmante", json=cambio)
            assert respuesta.status_code == 200, respuesta.json()
        with en_entidad(Entidad(42)):
            assert http.get("/catalogos/tipos-relacion-cliente").json() == ["Tutor"]
            historico = {fila["id"]: fila for fila in http.get(ruta).json()}
            assert historico["Firmante"]["vigenciaDesde"] == "2026-12-31"
    with motor_oficial.begin() as conn:
        assert (
            len(
                conn.exec_driver_sql(
                    verificador.replace("N'CooperativaDB'", "DB_NAME()")
                ).all()
            )
            == 2
        )
        with pytest.raises(HTTPException, match="TIPO_RELACION_NO_VIGENTE"):
            relaciones.exigir_tipo_para_alta(conn, "Firmante", date(2026, 12, 30))
        relaciones.exigir_tipo_para_alta(conn, "Firmante", date(2026, 12, 31))
        with pytest.raises(HTTPException, match="TIPO_RELACION_NO_VIGENTE"):
            relaciones.exigir_tipo_para_alta(conn, "Firmante", date(2027, 1, 1))


def test_motivos_vigentes_en_dos_entidades_y_solo_editables_por_plataforma(
    motor_oficial, monkeypatch, app_catalogos_vigencia
):
    archivos = MIGRACION.with_name("202612292020_par_i02_vigencia_motivos")
    up = archivos.with_suffix(".up.sql").read_text(encoding="utf-8")
    down = archivos.with_suffix(".down.sql").read_text(encoding="utf-8")
    with motor_oficial.connect() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.MotivoBloqueoCuenta (
                Codigo varchar(30) NOT NULL PRIMARY KEY, Nombre nvarchar(100) NOT NULL,
                Estado varchar(1) NOT NULL
            );
            CREATE TABLE Catalogo.InterbancariaMotivoRechazo (
                Codigo varchar(30) NOT NULL PRIMARY KEY, Descripcion nvarchar(150) NOT NULL,
                Activo bit NOT NULL
            );
            EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
                @level0type=N'SCHEMA', @level0name=N'Catalogo',
                @level1type=N'TABLE', @level1name=N'MotivoBloqueoCuenta';
            EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
                @level0type=N'SCHEMA', @level0name=N'Catalogo',
                @level1type=N'TABLE', @level1name=N'InterbancariaMotivoRechazo';
            INSERT Catalogo.MotivoBloqueoCuenta VALUES ('BASE',N'Motivo inicial','A'),
                ('QA',N'Motivo programado','A'),('INACTIVO',N'Motivo inactivo','I');
            INSERT Catalogo.InterbancariaMotivoRechazo VALUES ('BASE',N'Motivo inicial',1),
                ('QA',N'Motivo programado',1),('INACTIVO',N'Motivo inactivo',0);
        """)
        assert motivos_operativos.etiqueta_vigente(conn, "bloqueo_cuenta", "QA")
        assert motivos_operativos.etiqueta_vigente(conn, "rechazo_interbancario", "QA")
        conn.exec_driver_sql(
            "DECLARE @base sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_database', @base"
        )
        conn.exec_driver_sql(up)
        conn.exec_driver_sql(down)
        conn.exec_driver_sql(down)
        conn.exec_driver_sql(up)
        conn.exec_driver_sql(up)
        conn.commit()

    fechas = {"vigenciaDesde": "2026-12-30", "vigenciaHasta": "2026-12-30"}
    admin = usuario_con_roles("ADMIN")
    trazas = set()
    with TestClient(app_catalogos_vigencia) as http:
        for catalogo in ("motivos-bloqueo-cuenta", "motivos-rechazo-interbancario"):
            ruta = f"/catalogos/administracion/{catalogo}"
            simular_sesion(app_catalogos_vigencia, replace(admin, id_interno=2))
            assert http.patch(f"{ruta}/QA", json=fechas).status_code == 403
            simular_sesion(app_catalogos_vigencia, replace(admin, id_interno=1))
            assert (
                http.patch(
                    f"{ruta}/QA", json={**fechas, "vigenciaHasta": "2026-12-29"}
                ).status_code
                == 422
            )
            respuesta = http.patch(f"{ruta}/QA", json=fechas)
            assert respuesta.status_code == 200, respuesta.text
            assert respuesta.json()["vigenciaHasta"] == fechas["vigenciaHasta"]
            trazas.add(respuesta.headers["x-request-id"])
            assert {fila["id"] for fila in http.get(ruta).json()} == {
                "BASE",
                "INACTIVO",
                "QA",
            }

    for dia in (29, 30, 31):
        monkeypatch.setattr(motivos_operativos, "hoy", lambda d=dia: date(2026, 12, d))
        esperados = {"BASE", "QA"} if dia == 30 else {"BASE"}
        for entidad in (41, 42):
            with en_entidad(Entidad(entidad)), motor_oficial.connect() as conn:
                bloqueos = estado_operativo.motivos_bloqueo(conn)
                rechazos = motivos_operativos.seleccionables(
                    conn, "rechazo_interbancario"
                )
                assert {fila["codigo"] for fila in bloqueos} == esperados
                assert {fila["codigo"] for fila in rechazos} == esperados
                assert bool(
                    motivos_operativos.etiqueta_vigente(conn, "bloqueo_cuenta", "QA")
                ) == (dia == 30)
                assert bool(
                    motivos_operativos.etiqueta_vigente(
                        conn, "rechazo_interbancario", "QA"
                    )
                ) == (dia == 30)
    with motor_oficial.connect() as conn:
        with pytest.raises(DBAPIError, match="eliminaría vigencias configuradas"):
            conn.exec_driver_sql(down)
        conn.rollback()
        eventos = conn.exec_driver_sql(
            "SELECT Contenido FROM Auditoria.EventoPendiente"
        ).scalars()
        assert {json.loads(evento)["correlacion"] for evento in eventos} == trazas


def test_vigencia_de_instituciones_en_ordenes_nuevas(
    motor_oficial, monkeypatch, app_catalogos_vigencia
):
    archivos = MIGRACION.with_name("202612292010_par_i02_vigencia_instituciones")
    up = archivos.with_suffix(".up.sql").read_text(encoding="utf-8")
    down = archivos.with_suffix(".down.sql").read_text(encoding="utf-8")
    with motor_oficial.connect() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.InstitucionFinanciera (
                IdInstitucion int NOT NULL PRIMARY KEY, Codigo varchar(20) NOT NULL UNIQUE,
                Nombre nvarchar(150) NOT NULL, Activa bit NOT NULL DEFAULT 1
            );
            EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
                @level0type=N'SCHEMA', @level0name=N'Catalogo',
                @level1type=N'TABLE', @level1name=N'InstitucionFinanciera';
            INSERT Catalogo.InstitucionFinanciera VALUES
                (1,'QA-1',N'Institución QA',1),(2,'QA-2',N'Institución QA futura',1),
                (3,'QA-3',N'Institución QA inactiva',0);
        """)
        assert instituciones_financieras.disponible(conn, 2)
        conn.exec_driver_sql(
            "DECLARE @base sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_database', @base"
        )
        conn.exec_driver_sql(up)
        conn.exec_driver_sql(down)
        conn.exec_driver_sql(up)
        conn.exec_driver_sql(up)
        conn.commit()

    usuario = usuario_con_roles("ADMIN")
    fechas = {"vigenciaDesde": "2026-12-30", "vigenciaHasta": "2026-12-30"}
    ruta = "/catalogos/administracion/instituciones-financieras"
    with TestClient(app_catalogos_vigencia) as http:
        simular_sesion(app_catalogos_vigencia, replace(usuario, id_interno=2))
        assert http.patch(f"{ruta}/2", json=fechas).status_code == 403
        simular_sesion(app_catalogos_vigencia, replace(usuario, id_interno=1))
        invalida = http.patch(
            f"{ruta}/2", json={**fechas, "vigenciaHasta": "2026-12-29"}
        )
        assert invalida.status_code == 422
        editada = http.patch(f"{ruta}/2", json=fechas)
        assert editada.status_code == 200, editada.text
        assert editada.json()["vigenciaHasta"] == "2026-12-30"
        assert {i["id"] for i in http.get(ruta).json()} == {"1", "2", "3"}

    for dia in (29, 30, 31):
        monkeypatch.setattr(
            instituciones_financieras, "hoy", lambda d=dia: date(2026, 12, d)
        )
        for entidad in (41, 42):
            with en_entidad(Entidad(entidad)), motor_oficial.connect() as conn:
                visibles = {
                    i["id_institucion"]
                    for i in instituciones_financieras.seleccionables(conn)
                }
                assert visibles == ({1, 2} if dia == 30 else {1})
                assert instituciones_financieras.disponible(conn, 2) == (dia == 30)
                assert not instituciones_financieras.disponible(conn, 3)
    with motor_oficial.connect() as conn:
        with pytest.raises(DBAPIError, match="eliminaría vigencias configuradas"):
            conn.exec_driver_sql(down)
        conn.rollback()
        compania = conn.exec_driver_sql(
            "SELECT Codigo,Nombre FROM Catalogo.InstitucionFinanciera WHERE IdInstitucion=2"
        ).one()
        assert tuple(compania) == ("QA-2", "Institución QA futura")
        evento = json.loads(
            conn.exec_driver_sql(
                "SELECT Contenido FROM Auditoria.EventoPendiente"
            ).scalar_one()
        )
        assert evento["correlacion"] == editada.headers["x-request-id"]


def test_vigencia_tipos_antecedente_controla_altas_y_preserva_referencias(
    motor_oficial, monkeypatch
):
    migracion = MIGRACION.with_name("202612291650_par_i02_vigencia_tipo_antecedente")
    up = migracion.with_suffix(".up.sql").read_text(encoding="utf-8")
    down = migracion.with_suffix(".down.sql").read_text(encoding="utf-8")
    app = FastAPI()
    app.include_router(catalogos_router)
    app.add_middleware(TraceIdMiddleware)

    def conexion():
        with motor_oficial.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    monkeypatch.setattr(plataforma, "_consultar", lambda id_: id_ == 1)
    monkeypatch.setattr(audit, "registrar", lambda *_: None)
    with motor_oficial.connect() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE Catalogo.TipoAntecedente (
              IdTipoAntecedente int IDENTITY PRIMARY KEY, Nombre varchar(150) NOT NULL,
              Categoria varchar(20) NOT NULL, PuedeImpedirVinculacion bit NOT NULL,
              Estado varchar(12) NOT NULL DEFAULT 'Activo', GrupoCOIP varchar(200) NULL
            );
            INSERT Catalogo.TipoAntecedente (Nombre,Categoria,PuedeImpedirVinculacion)
            VALUES ('Referencia del laboratorio','Critico',1);
            EXEC sys.sp_addextendedproperty N'multientidad',N'Común',
                N'SCHEMA',N'Catalogo',N'TABLE',N'TipoAntecedente';
            DECLARE @base sysname=DB_NAME();
            EXEC sys.sp_set_session_context N'migration_database',@base;
        """)
        conn.commit()
        for sql in (up, up, down, down, up):
            conn.exec_driver_sql(sql)
            conn.commit()

    ruta = "/catalogos/administracion/tipos-antecedente"
    selector = "/catalogos/tipos-antecedente"
    nuevo = {
        "nombre": "Caso temporal",
        "categoria": "Alto",
        "vigenciaDesde": "2026-12-30",
        "vigenciaHasta": "2026-12-30",
    }
    with TestClient(app) as http, en_entidad(Entidad(41)):
        simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_interno=2))
        assert http.post(ruta, json=nuevo).status_code == 403
        simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_interno=1))
        alta = http.post(ruta, json=nuevo)
        assert alta.status_code == 201, alta.json()
        assert alta.json()["categoria"] == "Alto"
        for dia in (29, 30, 31):
            fecha = date(2026, 12, dia)
            monkeypatch.setattr(catalogos_repository, "hoy", lambda f=fecha: f)
            monkeypatch.setattr(clientes_repository, "hoy", lambda f=fecha: f)
            seleccion = http.get(selector)
            assert seleccion.status_code == 200, seleccion.json()
            visibles = {1, 2} if dia == 30 else {1}
            assert {r["idTipoAntecedente"] for r in seleccion.json()} == visibles
            historicos = http.get(selector, params={"incluirHistoricos": True})
            assert historicos.status_code == 200, historicos.json()
            assert {r["idTipoAntecedente"] for r in historicos.json()} == (
                {1} if dia == 29 else {1, 2}
            )
            with motor_oficial.connect() as conn:
                assert (
                    clientes_repository.tipo_antecedente_activo(conn, 2) is not None
                ) == (dia == 30)
                assert {
                    r["id_tipo_antecedente"]
                    for r in clientes_repository.tipos_antecedente_activos(conn, [1, 2])
                } == visibles
                assert (
                    clientes_repository.nombres_antecedentes(conn, [1, 2])[2]
                    == "Caso temporal"
                )
        with motor_oficial.connect() as conn:
            evento = json.loads(
                conn.scalar(text("SELECT Contenido FROM Auditoria.EventoPendiente"))
            )
            assert evento["correlacion"] == alta.headers["X-Request-Id"]
            with pytest.raises(DBAPIError, match="Existen vigencias configuradas"):
                conn.exec_driver_sql(down)


def test_tipos_direccion_programados_conservan_historia_y_controles(
    motor_oficial, monkeypatch
):
    migracion = MIGRACION.with_name("202612291610_par_i02_vigencia_tipo_direccion")
    up = migracion.with_suffix(".up.sql").read_text(encoding="utf-8")
    down = migracion.with_suffix(".down.sql").read_text(encoding="utf-8")
    with motor_oficial.connect() as conn:
        conn.execute(
            text("""
            CREATE TABLE Catalogo.TipoDireccion (
                Codigo varchar(15) PRIMARY KEY, Nombre nvarchar(60) NOT NULL, Estado char(1) NOT NULL
            );
            INSERT Catalogo.TipoDireccion VALUES ('Domicilio',N'Domicilio previo','A'),('Temporal',N'Temporal','A');
            EXEC sys.sp_addextendedproperty @name=N'multientidad',@value=N'Común',
                @level0type=N'SCHEMA',@level0name=N'Catalogo',@level1type=N'TABLE',@level1name=N'TipoDireccion';
            DECLARE @destino sysname=DB_NAME();
            EXEC sys.sp_set_session_context @key=N'migration_database',@value=@destino;
        """)
        )
        conn.commit()
        assert not tipos_direccion.tiene_vigencia(conn)
        assert {t.estado for t in tipos_direccion.listar(conn)} == {"A"}
        for sql in (up, up, down, down, up):
            conn.exec_driver_sql(sql)
            conn.commit()
        assert tipos_direccion.tiene_vigencia(conn)

    # Este laboratorio sustituye la cookie y usa la API de administración real.
    app = FastAPI()
    app.include_router(catalogos_router)

    @app.middleware("http")
    async def fijar_entidad(request: Request, call_next):
        with en_entidad(Entidad(41)):
            return await call_next(request)

    def conexion():
        with motor_oficial.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    monkeypatch.setattr(plataforma, "_consultar", lambda id_: id_ == 1)
    monkeypatch.setattr(administracion, "funcion_pendiente", lambda *_: nullcontext())
    monkeypatch.setattr(administracion, "_opciones_dinamicas", lambda *_: [])
    monkeypatch.setattr(audit, "registrar", lambda *_: None)
    monkeypatch.setattr(tipos_direccion, "hoy", lambda: date(2026, 12, 29))
    simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_interno=2))
    with TestClient(app) as http:
        ruta = "/catalogos/administracion/tipos-direccion/Temporal"
        limites = {"vigenciaDesde": "2026-12-30", "vigenciaHasta": "2026-12-30"}
        # REQ cruce K-ACC-47
        assert http.patch(ruta, json=limites).status_code == 403
        simular_sesion(app, replace(usuario_con_roles("ADMIN"), id_interno=1))
        # REQ cruce K-DES-10
        assert http.patch(ruta, json={**limites, "codigo": "Ajeno"}).status_code == 400
        assert (
            http.patch(
                ruta, json={**limites, "vigenciaHasta": "2026-12-29"}
            ).status_code
            == 422
        )
        resultado = http.patch(ruta, json=limites)
        assert resultado.status_code == 200, resultado.json()
        assert resultado.json()["vigenciaDesde"] == limites["vigenciaDesde"]
        descriptor = http.get("/catalogos/administracion")
        assert descriptor.status_code == 200, descriptor.json()
        administracion_tipo = next(
            c for c in descriptor.json() if c["clave"] == "tipos-direccion"
        )
        assert all(
            c["tipo"] == "fecha" and c["editable"]
            for c in administracion_tipo["campos"][-2:]
        )
        for fecha, estado in ((29, "I"), (30, "A"), (31, "I")):
            monkeypatch.setattr(
                tipos_direccion, "hoy", lambda dia=fecha: date(2026, 12, dia)
            )
            consultados = {
                t["codigo"]: t for t in http.get("/catalogos/tipos-direccion").json()
            }
            assert consultados["Temporal"]["estado"] == estado
            assert consultados["Temporal"]["nombre"] == "Temporal"
            assert consultados["Domicilio"]["estado"] == "A"
            with motor_oficial.connect() as conn:
                if estado == "A":
                    tipos_direccion.validar_activo(conn, "Temporal")
                else:
                    with pytest.raises(HTTPException, match="TIPO_DIRECCION_INVALIDO"):
                        tipos_direccion.validar_activo(conn, "Temporal")
    with motor_oficial.connect() as conn:
        with pytest.raises(DBAPIError, match="Existen vigencias configuradas"):
            conn.exec_driver_sql(down)
        conn.rollback()
        assert conn.scalar(text("SELECT COUNT(*) FROM Catalogo.TipoDireccion")) == 2
        evento = json.loads(
            conn.execute(
                text("SELECT Contenido FROM Auditoria.EventoPendiente")
            ).scalar_one()
        )
        assert evento["idObjetivo"] == "Temporal"
        assert evento["resultado"] == "Exitoso"
        assert evento["cambios"] == {
            "antes": dict.fromkeys(limites),
            "despues": limites,
        }
        verificador = (
            MIGRACION.parents[2]
            / "scripts/sql/multientidad/verificar_par_i02_tipo_direccion.sql"
        )
        assert {
            fila.Codigo
            for fila in conn.exec_driver_sql(verificador.read_text(encoding="utf-8"))
        } == {"Domicilio", "Temporal"}


def _cargar(
    cliente: TestClient,
    csv: bytes,
    version: str,
    desde: str,
    catalogo: str = "ciiu",
    *,
    fuente: str | None = None,
):
    respuesta = cliente.post(
        f"/oficiales/{catalogo}/importaciones",
        content=csv,
        headers={
            "Content-Type": "text/csv",
            "X-Nombre-Archivo": "catalogo.csv",
            "X-Version": version,
            "X-Fuente": fuente
            or {
                "ciiu": FUENTE,
                "profesiones": "https://gaceta.ces.gob.ec/catalogo",
                "seps-t01": "https://www.seps.gob.ec/catalogo",
            }[catalogo],
            "X-Vigencia-Desde": desde,
        },
    )
    assert respuesta.status_code == 201, respuesta.text
    revision = respuesta.json()
    assert not [f for f in revision["filas"] if f["error"]]
    return f"/oficiales/importaciones/{revision['idImportacion']}/aplicar"


# REQ asvs 8.2.2
def test_http_publicacion_vigente_historial_e_importacion_privada(
    motor_oficial, monkeypatch
):
    monkeypatch.setattr(plataforma, "_consultar", lambda id_: id_ in {1, 2})
    monkeypatch.setattr(oficiales, "hoy", lambda: date(2027, 1, 1))
    with (
        _cliente(motor_oficial, 41, 1) as a,
        _cliente(motor_oficial, 42, 1) as otra_entidad,
        _cliente(motor_oficial, 41, 2) as otro_actor,
    ):
        primera = _cargar(a, CSV, "4.1-v1", "2027-01-01")
        assert otra_entidad.post(primera).status_code == 404
        assert otro_actor.post(primera).status_code == 404
        for _ in range(2):
            assert a.post(primera).json() == {"filasAplicadas": 4}
        repetida = _cargar(otra_entidad, CSV, "4.1-v1", "2027-01-01")
        assert otra_entidad.post(repetida).json() == {"filasAplicadas": 4}
        nueva = CSV + b"A0111.1,Detalle nuevo,A0111\n"
        conflicto = _cargar(a, nueva, "4.1-v1", "2027-01-01")
        assert a.post(conflicto).status_code == 409
        futura = _cargar(a, nueva, "4.1-v2", "2027-01-02")
        assert a.post(futura).json() == {"filasAplicadas": 5}
        ruta = "/oficiales/ciiu/valores"
        assert (
            otra_entidad.get(ruta, params={"buscar": "A0111.1"}).json()["valores"] == []
        )

        assert len(a.get(ruta, params={"version": "4.1-v2"}).json()["valores"]) == 5
        assert a.get(ruta, params={"idEntidad": 42}).status_code == 400
        assert (
            a.get("/oficiales/ciiu/ediciones").json()[1]["vigenciaHasta"]
            == "2027-01-01"
        )
        monkeypatch.setattr(oficiales, "hoy", lambda: date(2027, 1, 2))
        assert len(otra_entidad.get(ruta).json()["valores"]) == 5
        for nombre in ("profesiones", "seps-t01"):
            archivo = _cargar(
                a, b"Codigo,Nombre,Padre\n01,Valor QA,\n", "1", "2027-01-01", nombre
            )
            assert a.post(archivo).json() == {"filasAplicadas": 1}
            assert (
                otra_entidad.get(f"/oficiales/{nombre}/valores").json()["valores"][0][
                    "codigo"
                ]
                == "01"
            )
    with motor_oficial.connect() as conn:
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Auditoria.EventoPendiente")
            ).scalar_one()
            == 4
        )


@pytest.mark.skipif(
    not os.getenv("PAR_I02_PDF_CES"),
    reason="Requiere el PDF oficial del CES para validar todas las titulaciones.",
)
def test_http_titulaciones_del_corte_ces(motor_oficial, monkeypatch):
    pdf = Path(os.environ["PAR_I02_PDF_CES"])
    csv_datos, manifiesto = preparar(pdf.read_bytes())
    assert manifiesto["ultima_resolucion_incorporada"] == "RPC-SO-50-No.860-2026"
    monkeypatch.setattr(plataforma, "_consultar", lambda id_: id_ == 1)
    monkeypatch.setattr(oficiales, "hoy", lambda: date(2026, 12, 29))
    esperados = {
        fila["Codigo"]: fila["Nombre"]
        for fila in DictReader(StringIO(csv_datos.decode("utf-8-sig")))
    }
    version = "ces-20261216"
    with (
        _cliente(motor_oficial, 41, 1) as operador,
        _cliente(motor_oficial, 42, 2) as lector,
    ):
        carga = _cargar(
            operador, csv_datos, version, "2026-12-16", "profesiones", fuente=FUENTE_CES
        )
        assert lector.post(carga).status_code == 403
        for _ in range(2):
            resp = operador.post(carga)
            assert resp.status_code == 200
            assert resp.json() == {"filasAplicadas": TOTAL_TITULACIONES}
        consulta = lector.get(
            "/oficiales/profesiones/valores",
            params={"version": version, "buscar": "MAE-04-2-1-CA-01"},
        )
        assert consulta.status_code == 200
        valores = consulta.json()["valores"]
        assert len(valores) == 1
        assert valores[0]["nombre"] == "Magíster en Criminología y Perfilación Criminal"

        ediciones = lector.get("/oficiales/profesiones/ediciones")
        assert ediciones.status_code == 200
        assert [edicion["version"] for edicion in ediciones.json()] == [version]

        # Recorre la selección que usa «Vigente hoy» en lugar de pedir cada código por separado.
        cursor = ""
        recorridos: dict[str, str] = {}
        for _ in range((TOTAL_TITULACIONES + 99) // 100):
            respuesta = lector.get(
                "/oficiales/profesiones/valores", params={"despues": cursor}
            )
            assert respuesta.status_code == 200
            pagina = respuesta.json()
            assert 0 < len(pagina["valores"]) <= 100
            for valor in pagina["valores"]:
                assert valor["codigo"] not in recorridos
                recorridos[valor["codigo"]] = valor["nombre"]
            cursor = pagina["siguiente"]
            if cursor is None:
                break
        assert cursor is None
        assert recorridos == esperados
    with motor_oficial.connect() as conn:
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Catalogo.EdicionOficial")
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Catalogo.ValorOficial")
            ).scalar_one()
            == TOTAL_TITULACIONES
        )
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Auditoria.EventoPendiente")
            ).scalar_one()
            == 1
        )
