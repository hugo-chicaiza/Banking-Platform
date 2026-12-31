"""Migración y aislamiento en una base desechable de SQL Server local."""

import json
import os
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from sqlalchemy import URL, create_engine
from sqlalchemy.pool import NullPool
from starlette.requests import Request

from app.core.api.middleware import TraceIdMiddleware
from app.core.database.entidad import Entidad, en_entidad, instalar_contexto
from app.core.security import mfa
from app.modules.catalogos import campos_canal
from app.modules.clientes import campos_cliente
from app.modules.creditos import garantes_api, garantias_campos
from app.modules.organizacion import campos_oficina
from app.modules.parametros import campos_definicion_api, personalizacion_api
from app.modules.parametros.campos_valores import CamposEntrada
from app.modules.productos import campos_adicionales_api
from scripts.generar_aislamiento import _base, politicas
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.environ.get("PAR_I07_SQL_LOCAL") != "1",
    reason="Requiere el SQL Server aislado en 127.0.0.1:11435",
)

BACKEND = Path(__file__).resolve().parents[2]
MIGRACION = BACKEND / "migrations/cooperativa/202612281310_par_i07_personalizacion"


def _sql(extension: str) -> str:
    return MIGRACION.with_suffix(f".{extension}.sql").read_text(encoding="utf-8")


@pytest.fixture
def laboratorio():
    nombre = "BankingPARI07_" + uuid4().hex
    clave = os.environ["PAR_I07_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;"
    )
    with closing(
        pyodbc.connect(cadena + "DATABASE=master", timeout=8, autocommit=True)
    ) as admin:
        era = admin.execute(
            "SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))"
        ).fetchval()
        assert era in (2, 3, 4, 9)
        admin.execute(f"CREATE DATABASE [{nombre}]")
        try:
            with closing(
                pyodbc.connect(
                    cadena + f"DATABASE={nombre}", timeout=8, autocommit=True
                )
            ) as conn:
                assert conn.execute("SELECT DB_NAME()").fetchval() == nombre
                conn.execute(
                    "EXEC sys.sp_set_session_context @key=N'migration_database',@value=?",
                    nombre,
                )
                conn.execute("CREATE SCHEMA Parametros")
                conn.execute("""
                    CREATE TABLE Parametros.Preexistente(
                      IdEntidad smallint NOT NULL, Dato int NOT NULL
                    );
                    INSERT Parametros.Preexistente VALUES (41, 670), (42, 680);
                """)
                conn.execute(_base()["00_base.up.sql"])
                archivos = politicas(
                    [
                        {
                            "esquema": "Parametros",
                            "tabla": "Preexistente",
                            "grupo": "Propia",
                            "tipo": "smallint",
                        }
                    ]
                )
                conn.execute(archivos["10_politica_Parametros.up.sql"])
                conn.execute(archivos["activar_Parametros.sql"])
                yield conn
        finally:
            assert (
                nombre.startswith("BankingPARI07_")
                and len(nombre) == len("BankingPARI07_") + 32
            )
            admin.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{nombre}]")


def _entidad(conn: pyodbc.Connection, id_entidad: int | None) -> None:
    conn.execute(
        "EXEC sys.sp_set_session_context @key=N'IdEntidad',@value=?", id_entidad
    )


def _campo(conn: pyodbc.Connection, nombre: str) -> int:
    return conn.execute(
        """
        INSERT Parametros.CampoAdicional (Ambito, Clave, Etiqueta, Tipo, EsPersonal, Finalidad)
        OUTPUT inserted.IdCampo
        VALUES ('CLIENTE', 'numero_gremial', ?, 'TEXTO', 1, N'Identificar la afiliación declarada')
        """,
        nombre,
    ).fetchval()


def test_migracion_repetible_tablas_propias_y_reversion_con_datos(laboratorio):
    conn = laboratorio
    conn.execute(_sql("up"))
    conn.execute(_sql("up"))
    verificador = BACKEND / "scripts/sql/multientidad/verificar_par_i07.sql"
    metadatos = conn.execute(verificador.read_text(encoding="utf-8")).fetchall()
    assert len(metadatos) == 6
    for fila in metadatos:
        assert (fila.Grupo, fila.TipoIdEntidad, fila.IdEntidadAnulable) == (
            "Propia",
            "smallint",
            False,
        )
        assert "session_context" in fila.IdEntidadDesde.lower()
        assert (fila.Filtros, fila.Bloqueos) == (1, 1)

    _entidad(conn, 41)
    campo_a = _campo(conn, "Número gremial A")
    assert conn.execute("SELECT COUNT(*) FROM Parametros.CampoRol").fetchval() == 0
    conn.execute(
        "INSERT Parametros.CampoValor(IdCampo, ClaveRecurso, Valor) VALUES (?, 's-1', N'A')",
        campo_a,
    )
    with pytest.raises(pyodbc.IntegrityError, match="CK_CampoAdicional_Personal"):
        conn.execute("""
            INSERT Parametros.CampoAdicional (Ambito, Clave, Etiqueta, Tipo, EsPersonal)
            VALUES ('CLIENTE', 'personal_sin_finalidad', N'Campo', 'TEXTO', 1)
        """)
    with pytest.raises(pyodbc.Error, match="33504"):
        conn.execute("""
            INSERT Parametros.Etiqueta (IdEntidad, Clave, Idioma, Texto)
            VALUES (42, 'cliente', 'es', N'No autorizada')
        """)
    conn.execute("""
        INSERT Parametros.Etiqueta (Clave, Idioma, Texto) VALUES ('cliente', 'es', N'Socio A')
    """)

    _entidad(conn, 42)
    campo_b = _campo(conn, "Número gremial B")
    assert conn.execute("SELECT Valor FROM Parametros.CampoValor").fetchone() is None
    assert conn.execute("SELECT Texto FROM Parametros.Etiqueta").fetchone() is None
    assert (
        conn.execute("SELECT IdCampo FROM Parametros.CampoAdicional").fetchval()
        == campo_b
    )
    with pytest.raises(pyodbc.IntegrityError, match="FK_CampoValor_Campo"):
        conn.execute(
            "INSERT Parametros.CampoValor(IdCampo, ClaveRecurso, Valor) VALUES (?, 's-1', N'B')",
            campo_a,
        )

    _entidad(conn, None)
    assert (
        conn.execute("SELECT COUNT(*) FROM Parametros.CampoAdicional").fetchval() == 0
    )
    with pytest.raises(pyodbc.Error, match="57952"):
        conn.execute(_sql("down"))

    _entidad(conn, 42)
    conn.execute("DELETE FROM Parametros.CampoAdicional")
    _entidad(conn, 41)
    assert conn.execute("SELECT Valor FROM Parametros.CampoValor").fetchval() == "A"
    assert conn.execute("SELECT Texto FROM Parametros.Etiqueta").fetchval() == "Socio A"
    conn.execute("""
        DELETE FROM Parametros.CampoValor;
        DELETE FROM Parametros.CampoAdicional;
        DELETE FROM Parametros.Etiqueta;
    """)
    conn.execute(_sql("down"))
    conn.execute(_sql("down"))
    assert (
        conn.execute("SELECT OBJECT_ID(N'Parametros.CampoAdicional')").fetchval()
        is None
    )
    for entidad, dato in ((41, 670), (42, 680)):
        _entidad(conn, entidad)
        assert (
            conn.execute("SELECT Dato FROM Parametros.Preexistente").fetchval() == dato
        )


@pytest.mark.parametrize(
    ("ambito", "api_campos", "entrada", "recurso", "rol_lector"),
    [
        (
            "PRODUCTO",
            campos_adicionales_api,
            campos_adicionales_api.CamposProductoEntrada,
            5,
            "ASESOR",
        ),
        ("CANAL", campos_canal, CamposEntrada, 5, "ASESOR"),
        ("OFICINA", campos_oficina, CamposEntrada, "001", "SUPERVISOR"),
        ("CLIENTE", campos_cliente, CamposEntrada, 5, "SUPERVISOR"),
        ("GARANTIA", garantias_campos, CamposEntrada, 5, "ASESOR"),
    ],
)
def test_campos_con_roles_y_persistencia_aislada(
    laboratorio, ambito, api_campos, entrada, recurso, rol_lector
):
    conn = laboratorio
    conn.execute(_sql("up"))
    conn.execute("CREATE SCHEMA ProductosFinancieros")
    conn.execute("CREATE SCHEMA Canal")
    conn.execute("CREATE SCHEMA Organizacion")
    conn.execute("CREATE SCHEMA Clientes")
    conn.execute("CREATE SCHEMA Credito")
    conn.execute("CREATE SCHEMA Auditoria")
    conn.execute("""
        CREATE TABLE ProductosFinancieros.Producto (
            IdEntidad smallint NOT NULL,
            IdProducto int NOT NULL,
            EstadoProducto varchar(12) NOT NULL,
            PRIMARY KEY(IdEntidad,IdProducto)
        );
        INSERT ProductosFinancieros.Producto VALUES (41,5,'Borrador'),(42,5,'Borrador');
        CREATE TABLE Canal.Canal (IdCanal int NOT NULL PRIMARY KEY, Estado char(1) NOT NULL);
        INSERT Canal.Canal VALUES (5,'A'),(6,'I');
        CREATE TABLE Organizacion.Agencia (
            IdEntidad smallint NOT NULL, IdAgencia char(3) NOT NULL, Estado char(1) NOT NULL,
            PRIMARY KEY (IdEntidad,IdAgencia)
        );
        INSERT Organizacion.Agencia VALUES (41,'001','A'),(42,'001','A'),(42,'002','A');
        CREATE TABLE Clientes.Cliente (
            IdEntidad smallint NOT NULL, IdCliente int NOT NULL, Estado varchar(15) NOT NULL,
            IdAgenciaRegistro char(3) NOT NULL,
            TipoCliente varchar(12) NOT NULL DEFAULT 'Natural', PRIMARY KEY (IdEntidad,IdCliente)
        );
        INSERT Clientes.Cliente (IdEntidad,IdCliente,Estado,IdAgenciaRegistro) VALUES
            (41,5,'Activo','001'),(41,6,'Bloqueado','001'),(42,5,'Activo','001'),
            (42,7,'Activo','001'),(41,8,'Activo','002');
        CREATE TABLE Credito.Garante (
            IdEntidad smallint NOT NULL, IdGarante int NOT NULL, IdCliente int NULL,
            IdAgenciaRegistro char(3) NULL, PRIMARY KEY(IdEntidad,IdGarante)
        );
        CREATE TABLE Credito.GaranteBien (
            IdEntidad smallint NOT NULL, IdGaranteBien int NOT NULL,
            IdGarante int NOT NULL, TipoBien varchar(20) NOT NULL,
            PRIMARY KEY(IdEntidad,IdGaranteBien)
        );
        INSERT Credito.Garante VALUES (41,5,5,NULL),(42,5,5,NULL),(41,8,NULL,'002');
        INSERT Credito.GaranteBien VALUES
          (41,5,5,'Vehiculo'),(42,5,5,'Otro'),(42,7,5,'Inmueble'),(41,8,8,'Otro');
        CREATE TABLE Auditoria.EventoPendiente (
            IdEvento uniqueidentifier NOT NULL PRIMARY KEY,
            CodigoEvento varchar(60) NOT NULL,
            Contenido nvarchar(max) NOT NULL
        );
        CREATE ROLE multientidad_aplicacion;
        CREATE USER prueba_campos WITHOUT LOGIN;
        ALTER ROLE multientidad_aplicacion ADD MEMBER prueba_campos;
    """)
    permisos = (
        BACKEND / "migrations/cooperativa/202612281630_par_i07_permisos_campos.up.sql"
    )
    conn.execute(permisos.read_text(encoding="utf-8"))
    conn.execute(permisos.read_text(encoding="utf-8"))
    autorizados = conn.execute("""
        EXECUTE AS USER = 'prueba_campos';
        SELECT HAS_PERMS_BY_NAME('Parametros.CampoAdicional','OBJECT','SELECT'),
               HAS_PERMS_BY_NAME('Parametros.CampoAdicional','OBJECT','UPDATE'),
               HAS_PERMS_BY_NAME('Parametros.CampoValor','OBJECT','UPDATE');
        REVERT;
    """).fetchone()
    assert tuple(autorizados) == (1, 0, 1)

    base = conn.execute("SELECT DB_NAME()").fetchval()
    clave = os.environ["PAR_I07_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"DATABASE={base};UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;"
    )
    motor = create_engine(
        URL.create("mssql+pyodbc", query={"odbc_connect": cadena}), poolclass=NullPool
    )
    instalar_contexto(motor)
    admin = usuario_con_roles("ADMIN")
    request = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 0)})
    try:
        with en_entidad(Entidad(41)):
            with motor.connect() as api:
                datos = campos_definicion_api.NuevaDefinicionCampo(
                    clave="control",
                    etiqueta="Control adicional",
                    tipo="TEXTO",
                    obligatorio=True,
                    es_personal=False,
                    roles=[
                        campos_definicion_api.AccesoCampo(
                            rol="ADMIN", puede_editar=True
                        )
                    ],
                )
                creado = campos_definicion_api.crear(ambito, datos, admin, api, request)
                assert creado.id_campo > 0
            with (
                motor.connect() as api,
                pytest.raises(HTTPException, match="CAMPO_YA_DEFINIDO"),
            ):
                campos_definicion_api.crear(ambito, datos, admin, api, request)
            with (
                motor.connect() as api,
                pytest.raises(HTTPException, match="CAMPO_ADICIONAL_REQUERIDO"),
            ):
                api_campos.guardar(recurso, entrada(valores={}), request, admin, api)
            with motor.connect() as api:
                escrito = api_campos.guardar(
                    recurso, entrada(valores={"control": "QA-A"}), request, admin, api
                )
                assert escrito.status_code == 204
            with motor.connect() as api:
                vista = api_campos.consultar(recurso, admin, api, Response())
                assert [(c.clave, c.valor) for c in vista] == [("control", "QA-A")]
                assert (
                    api_campos.consultar(
                        recurso, usuario_con_roles(rol_lector), api, Response()
                    )
                    == []
                )
            if ambito == "OFICINA":
                with (
                    motor.connect() as api,
                    pytest.raises(HTTPException, match="SIN_ACCESO_AGENCIA"),
                ):
                    api_campos.consultar(
                        "002", usuario_con_roles(rol_lector), api, Response()
                    )
                with (
                    motor.connect() as api,
                    pytest.raises(HTTPException, match="AGENCIA_NO_ENCONTRADA"),
                ):
                    api_campos.consultar("002", admin, api, Response())
            if ambito == "CLIENTE":
                migracion = BACKEND / (
                    "migrations/cooperativa/202612311310_cli_i04_campos_empresa.up.sql"
                )
                conn.execute(migracion.read_text(encoding="utf-8"))
                conn.execute(migracion.read_text(encoding="utf-8"))
                conn.execute("""
                    UPDATE Clientes.Cliente SET TipoCliente='Juridico' WHERE IdCliente=5;
                """)
                with motor.connect() as api:
                    campos_definicion_api.crear(
                        "EMPRESA",
                        datos.model_copy(update={"etiqueta": "Control empresarial"}),
                        admin,
                        api,
                        request,
                    )
                with motor.connect() as api:
                    assert (
                        api_campos.guardar(
                            5,
                            entrada(valores={"control": "Empresa A"}),
                            request,
                            admin,
                            api,
                            ambito="EMPRESA",
                        ).status_code
                        == 204
                    )
                with motor.connect() as api:
                    empresarial = api_campos.consultar(
                        5, admin, api, Response(), ambito="EMPRESA"
                    )
                    general = api_campos.consultar(5, admin, api, Response())
                    assert [(c.etiqueta, c.valor) for c in empresarial] == [
                        ("Control empresarial", "Empresa A")
                    ]
                    assert [(c.etiqueta, c.valor) for c in general] == [
                        ("Control adicional", "QA-A")
                    ]
                with (
                    motor.connect() as api,
                    pytest.raises(HTTPException, match="CLIENTE_NO_ENCONTRADO"),
                ):
                    api_campos.consultar(8, admin, api, Response(), ambito="EMPRESA")
                # REQ asvs 15.3.3
                # REQ cruce K-DES-10
                with (
                    motor.connect() as api,
                    pytest.raises(HTTPException, match="CAMPO_NO_HABILITADO"),
                ):
                    api_campos.guardar(
                        5,
                        entrada(valores={"Estado": "Eliminado"}),
                        request,
                        admin,
                        api,
                        ambito="EMPRESA",
                    )
                with en_entidad(Entidad(42)), motor.connect() as api:
                    assert (
                        api_campos.consultar(
                            5, admin, api, Response(), ambito="EMPRESA"
                        )
                        == []
                    )
                with motor.connect() as api:
                    campos_definicion_api.crear(
                        ambito,
                        datos.model_copy(
                            update={
                                "clave": "personal",
                                "es_personal": True,
                                "finalidad": "Propósito permitido para QA",
                            }
                        ),
                        admin,
                        api,
                        request,
                    )
                with (
                    motor.connect() as api,
                    pytest.raises(HTTPException, match="CAMPO_NO_HABILITADO"),
                ):
                    api_campos.guardar(
                        5, entrada(valores={"personal": "privado"}), request, admin, api
                    )
                with motor.connect() as api:
                    assert [
                        c.clave for c in api_campos.consultar(5, admin, api, Response())
                    ] == ["control"]
                with (
                    motor.connect() as api,
                    pytest.raises(HTTPException, match="CLIENTE_BLOQUEADO"),
                ):
                    api_campos.guardar(
                        6, entrada(valores={"control": "QA"}), request, admin, api
                    )
                with (
                    motor.connect() as api,
                    pytest.raises(HTTPException, match="CLIENTE_NO_ENCONTRADO"),
                ):
                    api_campos.consultar(7, admin, api, Response())
                with (
                    motor.connect() as api,
                    pytest.raises(HTTPException, match="CLIENTE_NO_ENCONTRADO"),
                ):
                    api_campos.consultar(
                        8, usuario_con_roles("SUPERVISOR"), api, Response()
                    )
                with (
                    motor.connect() as api,
                    pytest.raises(HTTPException, match="CLIENTE_NO_ENCONTRADO"),
                ):
                    api_campos.consultar(
                        8, usuario_con_roles("ADMIN", "CAJERO"), api, Response()
                    )
                with (
                    motor.connect() as api,
                    pytest.raises(HTTPException, match="SIN_PERMISO"),
                ):
                    api_campos.consultar(
                        5, usuario_con_roles("CAJERO"), api, Response()
                    )
            if ambito == "GARANTIA":
                asesor = usuario_con_roles("ASESOR")
                with motor.connect() as api:
                    bienes = api_campos.listar_bienes(5, asesor, api, Response())
                    assert [(b.id_garante_bien, b.tipo_bien) for b in bienes] == [
                        (5, "Vehiculo")
                    ]
                    assert api_campos.listar_bienes(8, asesor, api, Response()) == []
                for id_ajeno in (7, 8):
                    with (
                        motor.connect() as api,
                        pytest.raises(HTTPException, match="GARANTIA_NO_ENCONTRADA"),
                    ):
                        api_campos.guardar(
                            id_ajeno,
                            entrada(valores={"control": "QA"}),
                            request,
                            asesor,
                            api,
                        )
        with en_entidad(Entidad(42)), motor.connect() as api:
            assert api_campos.consultar(recurso, admin, api, Response()) == []
        assert conn.execute(
            "SELECT COUNT(*) FROM Auditoria.EventoPendiente"
        ).fetchval() == (5 if ambito == "CLIENTE" else 2)
    finally:
        motor.dispose()


# REQ asvs 14.2.6
# REQ cruce K-DAT-06
@pytest.mark.parametrize(
    "ambito", ["CLIENTE", "GARANTIA", "PRODUCTO", "OFICINA", "CANAL"]
)
def test_campos_personales_mfa_y_aislamiento_sql(laboratorio, monkeypatch, ambito):
    conn = laboratorio
    conn.execute(_sql("up"))
    conn.execute("CREATE SCHEMA Clientes")
    conn.execute("CREATE SCHEMA Auditoria")
    if ambito == "GARANTIA":
        conn.execute("CREATE SCHEMA Credito")
        conn.execute("""
            CREATE TABLE Credito.Garante (
                IdEntidad smallint NOT NULL, IdGarante int NOT NULL, IdCliente int NULL,
                IdAgenciaRegistro char(3) NULL, PRIMARY KEY (IdEntidad,IdGarante)
            );
            CREATE TABLE Credito.GaranteBien (
                IdEntidad smallint NOT NULL, IdGaranteBien int NOT NULL,
                IdGarante int NOT NULL, PRIMARY KEY (IdEntidad,IdGaranteBien)
            );
            INSERT Credito.Garante VALUES (41,5,5,NULL),(41,8,NULL,'002'),(42,5,5,NULL);
            INSERT Credito.GaranteBien VALUES (41,5,5),(41,7,5),(41,8,8),(42,5,5);
        """)
    if ambito == "PRODUCTO":
        conn.execute("CREATE SCHEMA ProductosFinancieros")
        conn.execute("""
            CREATE TABLE ProductosFinancieros.Producto (
                IdEntidad smallint NOT NULL, IdProducto int NOT NULL,
                EstadoProducto varchar(12) NOT NULL, PRIMARY KEY (IdEntidad,IdProducto)
            );
            INSERT ProductosFinancieros.Producto VALUES
                (41,5,'Borrador'),(41,7,'Borrador'),(42,5,'Borrador'),(42,8,'Borrador');
        """)
    if ambito == "OFICINA":
        conn.execute("CREATE SCHEMA Organizacion")
        conn.execute("""
            CREATE TABLE Organizacion.Agencia (
                IdEntidad smallint NOT NULL, IdAgencia char(3) NOT NULL, Estado char(1) NOT NULL,
                PRIMARY KEY (IdEntidad,IdAgencia)
            );
            INSERT Organizacion.Agencia VALUES
                (41,'001','A'),(41,'007','A'),(42,'001','A'),(42,'008','A');
        """)
    if ambito == "CANAL":
        conn.execute("CREATE SCHEMA Canal")
        conn.execute("""
            CREATE TABLE Canal.Canal (IdCanal int NOT NULL PRIMARY KEY, Estado char(1) NOT NULL);
            INSERT Canal.Canal VALUES (5,'A'),(7,'A'),(8,'I');
        """)
    conn.execute("""
        CREATE TABLE Clientes.Cliente (
            IdEntidad smallint NOT NULL, IdCliente int NOT NULL, Estado varchar(15) NOT NULL,
            IdAgenciaRegistro char(3) NOT NULL,
            TipoCliente varchar(12) NOT NULL DEFAULT 'Natural', PRIMARY KEY (IdEntidad,IdCliente)
        );
        INSERT Clientes.Cliente (IdEntidad,IdCliente,Estado,IdAgenciaRegistro) VALUES
            (41,5,'Activo','001'),(41,7,'Activo','001'),(41,8,'Activo','002'),
            (42,5,'Activo','001');
        CREATE TABLE Auditoria.EventoPendiente (
            IdEvento uniqueidentifier NOT NULL PRIMARY KEY,
            CodigoEvento varchar(60) NOT NULL,
            Contenido nvarchar(max) NOT NULL
        );
    """)
    rol_editor = "ASESOR" if ambito in ("CLIENTE", "GARANTIA") else "ADMIN"
    for entidad in (41, 42):
        _entidad(conn, entidad)
        id_campo = _campo(conn, "Dato sintético protegido")
        conn.execute(
            "UPDATE Parametros.CampoAdicional SET Obligatorio=1, Ambito=? WHERE IdCampo=?",
            ambito,
            id_campo,
        )
        conn.execute(
            "INSERT Parametros.CampoRol(IdCampo,Rol,PuedeEditar) VALUES(?,?,1)",
            id_campo,
            rol_editor,
        )
    base = conn.execute("SELECT DB_NAME()").fetchval()
    clave = os.environ["PAR_I07_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"DATABASE={base};UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;"
    )
    motor = create_engine(
        URL.create("mssql+pyodbc", query={"odbc_connect": cadena}), poolclass=NullPool
    )
    instalar_contexto(motor)

    usados = set()

    def verificar_workos(*, authentication_challenge_id, code):
        valido = code == "123456" and authentication_challenge_id not in usados
        if valido:
            usados.add(authentication_challenge_id)
        return SimpleNamespace(
            valid=valido, challenge=SimpleNamespace(authentication_factor_id="factor")
        )

    workos = Mock()
    workos.mfa.challenge_factor.side_effect = lambda **_: SimpleNamespace(
        id=f"challenge_{uuid4().hex}"
    )
    workos.mfa.verify_challenge.side_effect = verificar_workos
    monkeypatch.setattr(mfa, "_factores", lambda _: ["factor"])
    monkeypatch.setattr(mfa, "_clave", lambda: b"clave_sintetica_de_prueba")
    monkeypatch.setattr(mfa, "get_workos", lambda: workos)
    monkeypatch.setattr(campos_cliente.funciones, "activa", lambda: False)
    auditar_directo = Mock()
    monkeypatch.setattr("app.core.security.audit.registrar", auditar_directo)
    app = FastAPI()
    app.add_middleware(TraceIdMiddleware)
    codigo_evento = "PAR_CAMPO_PERSONAL_REVELADO"
    recurso, otro, ajeno = "5", "7", "8"
    rol_sin_campo = "SUPERVISOR"
    if ambito == "CLIENTE":
        app.include_router(campos_cliente.router, prefix="/clientes")
        ruta = "/clientes/5/campos-adicionales/personales"
        codigo_evento = "CLI_DATO_REVELADO"
    elif ambito == "GARANTIA":
        app.include_router(garantes_api.router)
        ruta = "/creditos/bienes-garantia/5/campos-adicionales/personales"
        rol_sin_campo = "ADMIN"
        codigo_evento = "CRE_GARANTE_DATO_REVELADO"
    elif ambito == "PRODUCTO":
        app.include_router(campos_adicionales_api.router, prefix="/productos")
        ruta = "/productos/5/campos-adicionales/personales"
    elif ambito == "OFICINA":
        app.include_router(campos_oficina.router)
        ruta = "/organizacion/agencias/001/campos-adicionales/personales"
        recurso, otro, ajeno = "001", "007", "008"
    else:
        app.include_router(campos_canal.router, prefix="/catalogos")
        ruta = "/catalogos/canales/5/campos-adicionales/personales"
    entidad_activa = 41

    async def conexion():
        with en_entidad(Entidad(entidad_activa)), motor.connect() as api:
            yield api

    app.dependency_overrides[campos_cliente.cooperativa] = conexion
    editor = replace(usuario_con_roles(rol_editor), id_organizacion="entidad_41")
    simular_sesion(app, editor)
    revelar = ruta + "/revelacion"
    campo = {"clave": "numero_gremial"}
    try:
        with TestClient(app) as http:
            metadatos = http.get(ruta)
            assert metadatos.status_code == 200, metadatos.text
            assert metadatos.headers["cache-control"] == "no-store"
            assert metadatos.json()[0]["valor"] is None
            assert metadatos.json()[0]["obligatorio"] is True
            assert http.put(ruta, json={"valores": {}}).json()["code"] == (
                "CAMPO_ADICIONAL_REQUERIDO"
            )
            assert http.put(ruta, json={"valores": {"ajeno": "QA"}}).json()["code"] == (
                "CAMPO_NO_HABILITADO"
            )
            assert (
                http.put(
                    ruta, json={"valores": {"numero_gremial": "privado-entidad-41"}}
                ).status_code
                == 204
            )
            assert http.get(ruta).json()[0]["valor"] is None
            ordinaria = ruta.removesuffix("/personales")
            assert http.get(ordinaria).json() == []
            if rol_editor == "ADMIN":
                ordinario_rechazado = http.put(
                    ordinaria, json={"valores": {"numero_gremial": "sin-MFA"}}
                )
                assert ordinario_rechazado.status_code == 422
                error = ordinario_rechazado.json()
                assert (error.get("code") or error["detail"]["code"]) == (
                    "CAMPO_NO_HABILITADO"
                )

            simular_sesion(app, usuario_con_roles(rol_sin_campo))
            assert http.get(ruta).json() == []
            assert http.post(revelar + "/desafio", json=campo).status_code == 404
            assert http.put(
                ruta, json={"valores": {"numero_gremial": "QA"}}
            ).status_code == (422 if ambito == "GARANTIA" else 403)
            if ambito == "GARANTIA":
                simular_sesion(app, usuario_con_roles("SUPERVISOR"))
                assert http.get(ruta).status_code == 403
            if ambito == "OFICINA":
                assert (
                    http.post(
                        revelar.replace("/001/", "/007/") + "/desafio", json=campo
                    ).status_code
                    == 403
                )
            assert workos.mfa.challenge_factor.call_count == 0
            simular_sesion(app, editor)
            assert (
                http.post(
                    revelar.replace(f"/{recurso}/", f"/{ajeno}/") + "/desafio",
                    json=campo,
                ).status_code
                == 404
            )
            assert (
                http.post(revelar, json={**campo, "idEntidad": 42}).status_code == 400
            )

            reto = http.post(revelar + "/desafio", json=campo)
            assert reto.status_code == 200, reto.text
            assert reto.headers["cache-control"] == "no-store"
            assert reto.json()["requiereCodigo"] is True
            prueba = {
                **campo,
                **{k: reto.json()[k] for k in ("idDesafio", "comprobante")},
                "codigo": "123456",
            }
            assert (
                http.post(
                    revelar.replace(f"/{recurso}/", f"/{otro}/"), json=prueba
                ).status_code
                == 422
            )
            entidad_activa = 42
            simular_sesion(app, replace(editor, id_organizacion="entidad_42"))
            peticion_ajena = http.post(revelar, json=prueba)
            assert peticion_ajena.status_code == 422
            assert (
                peticion_ajena.json()["traceId"]
                == peticion_ajena.headers["X-Request-Id"]
            )
            assert workos.mfa.verify_challenge.call_count == 0
            assert (
                http.put(
                    ruta, json={"valores": {"numero_gremial": "privado-entidad-42"}}
                ).status_code
                == 204
            )

            entidad_activa = 41
            simular_sesion(app, editor)
            resultado = http.post(revelar, json=prueba)
            assert resultado.status_code == 200, resultado.text
            assert resultado.json() == {"valor": "privado-entidad-41"}
            assert resultado.headers["cache-control"] == "no-store"
            assert http.post(revelar, json=prueba).status_code == 422
            assert auditar_directo.call_count >= 3

        assert sorted(
            tuple(fila)
            for fila in conn.execute(
                "SELECT IdEntidad,Valor FROM Parametros.CampoValor"
            ).fetchall()
        ) == [(42, "privado-entidad-42")]
        _entidad(conn, 41)
        assert (
            conn.execute("SELECT Valor FROM Parametros.CampoValor").fetchval()
            == "privado-entidad-41"
        )
        eventos = conn.execute(
            "SELECT Contenido FROM Auditoria.EventoPendiente WHERE CodigoEvento=?",
            codigo_evento,
        ).fetchall()
        assert len(eventos) == 1
        contenido = json.loads(eventos[0][0])
        assert contenido["correlacion"] == resultado.headers["x-request-id"]
        assert contenido["sujeto"] == "user_prueba"
        assert contenido["agenciaActor"] == "001"
        assert "idCampo" in eventos[0][0] and "entidad_41" in eventos[0][0]
        assert "privado-entidad" not in eventos[0][0] and "123456" not in eventos[0][0]
    finally:
        motor.dispose()


@pytest.mark.parametrize(
    ("archivo", "codigo", "modulo"),
    [
        (
            "202612291700_par_i07_evento_revelacion_garantia.up.sql",
            "CRE_GARANTE_DATO_REVELADO",
            "creditos",
        ),
        (
            "202612301830_par_i07_evento_campo_personal.up.sql",
            "PAR_CAMPO_PERSONAL_REVELADO",
            "parametros",
        ),
    ],
)
def test_catalogo_de_auditoria_de_revelacion_es_repetible(
    laboratorio, archivo, codigo, modulo
):
    conn = laboratorio
    conn.execute("CREATE SCHEMA Auditoria")
    conn.execute("""
        CREATE TABLE Auditoria.TipoEvento (
            CodigoEvento varchar(100) NOT NULL PRIMARY KEY,
            Modulo varchar(30) NOT NULL,
            Severidad varchar(12) NOT NULL CHECK (Severidad IN ('Informativo','Sensible','Seguridad')),
            EnTransaccion bit NOT NULL,
            Estado char(1) NOT NULL DEFAULT ('A')
        );
    """)
    migracion = (BACKEND / "migrations/seguridad" / archivo).read_text(encoding="utf-8")
    conn.execute(migracion)
    conn.execute(migracion)
    filas = conn.execute("SELECT * FROM Auditoria.TipoEvento").fetchall()
    assert [tuple(fila) for fila in filas] == [(codigo, modulo, "Sensible", True, "A")]
    conn.execute("UPDATE Auditoria.TipoEvento SET Estado='I'")
    with pytest.raises(pyodbc.Error, match="57994"):
        conn.execute(migracion)
    assert conn.execute("SELECT Estado FROM Auditoria.TipoEvento").fetchval() == "I"


def test_etiquetas_y_ayuda_con_edicion_auditada_y_dos_entidades(laboratorio):
    conn = laboratorio
    conn.execute(_sql("up"))
    conn.execute("CREATE SCHEMA Auditoria")
    conn.execute("""
        CREATE TABLE Auditoria.EventoPendiente (
            IdEvento uniqueidentifier NOT NULL PRIMARY KEY,
            CodigoEvento varchar(60) NOT NULL,
            Contenido nvarchar(max) NOT NULL
        );
        CREATE ROLE multientidad_aplicacion;
        CREATE USER prueba_ayuda WITHOUT LOGIN;
        ALTER ROLE multientidad_aplicacion ADD MEMBER prueba_ayuda;
    """)
    permisos = BACKEND / "migrations/cooperativa/202612281725_par_i07_permisos_ayuda"
    for _ in range(2):
        conn.execute(permisos.with_suffix(".up.sql").read_text(encoding="utf-8"))
    autorizados = conn.execute("""
        EXECUTE AS USER = 'prueba_ayuda';
        SELECT HAS_PERMS_BY_NAME('Parametros.Etiqueta','OBJECT','INSERT'),
               HAS_PERMS_BY_NAME('Parametros.Ayuda','OBJECT','UPDATE'),
               HAS_PERMS_BY_NAME('Parametros.Ayuda','OBJECT','DELETE');
        REVERT;
    """).fetchone()
    assert tuple(autorizados) == (1, 1, 0)

    base = conn.execute("SELECT DB_NAME()").fetchval()
    clave = os.environ["PAR_I07_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"DATABASE={base};UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;"
    )
    motor = create_engine(
        URL.create("mssql+pyodbc", query={"odbc_connect": cadena}), poolclass=NullPool
    )
    instalar_contexto(motor)
    request = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 0)})
    admin = usuario_con_roles("ADMIN")
    try:
        with en_entidad(Entidad(41)), motor.connect() as api:
            personalizacion_api.guardar_etiqueta(
                "cliente",
                "es",
                personalizacion_api.TextoEtiqueta(texto="Socio A"),
                admin,
                api,
                request,
                Response(),
            )
            personalizacion_api.guardar_etiqueta(
                "cliente",
                "es-EC",
                personalizacion_api.TextoEtiqueta(texto="Asociado A"),
                admin,
                api,
                request,
                Response(),
            )
            personalizacion_api.guardar_ayuda(
                "socios",
                "1.0",
                "es",
                personalizacion_api.TextoAyuda(
                    texto="Texto A", manual_clave="manual_a_1"
                ),
                admin,
                api,
                request,
                Response(),
            )
            personalizacion_api.guardar_ayuda(
                "socios",
                "1.0",
                "es",
                personalizacion_api.TextoAyuda(
                    texto="Ayuda A", manual_clave="manual_a_1"
                ),
                admin,
                api,
                request,
                Response(),
            )

        with en_entidad(Entidad(42)), motor.connect() as api:
            assert personalizacion_api.rotulo_cliente_para_comprobante(api) is None
            assert (
                personalizacion_api.consultar_etiquetas("es-EC", api, Response()) == []
            )
            with pytest.raises(HTTPException, match="AYUDA_NO_CONFIGURADA"):
                personalizacion_api.consultar_ayuda(
                    "socios", "1.0", "es", api, Response()
                )
            api.rollback()
            personalizacion_api.guardar_etiqueta(
                "cliente",
                "es",
                personalizacion_api.TextoEtiqueta(texto="Cliente B"),
                admin,
                api,
                request,
                Response(),
            )
            assert (
                personalizacion_api.consultar_etiquetas("es-EC", api, Response())[
                    0
                ].texto
                == "Cliente B"
            )
            assert (
                personalizacion_api.rotulo_cliente_para_comprobante(api) == "Cliente B"
            )

        with en_entidad(Entidad(41)), motor.connect() as api:
            respuesta = Response()
            assert (
                personalizacion_api.consultar_etiquetas("es-EC", api, respuesta)[
                    0
                ].texto
                == "Asociado A"
            )
            assert (
                personalizacion_api.rotulo_cliente_para_comprobante(api) == "Asociado A"
            )
            assert respuesta.headers["Cache-Control"] == "no-store"
            ayuda = personalizacion_api.consultar_ayuda(
                "socios", "1.0", "es-EC", api, Response()
            )
            assert (ayuda.texto, ayuda.manual_clave, ayuda.version_app) == (
                "Ayuda A",
                "manual_a_1",
                "1.0",
            )
            with pytest.raises(HTTPException, match="AYUDA_NO_CONFIGURADA"):
                personalizacion_api.consultar_ayuda(
                    "socios", "2.0", "es", api, Response()
                )

        assert (
            conn.execute("SELECT COUNT(*) FROM Auditoria.EventoPendiente").fetchval()
            == 5
        )
        conn.execute(permisos.with_suffix(".down.sql").read_text(encoding="utf-8"))
        _entidad(conn, 41)
        assert conn.execute("SELECT COUNT(*) FROM Parametros.Etiqueta").fetchval() == 2
        assert conn.execute("SELECT COUNT(*) FROM Parametros.Ayuda").fetchval() == 1
    finally:
        motor.dispose()
