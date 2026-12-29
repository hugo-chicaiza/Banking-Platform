"""Vigencia y relaciones del catálogo geográfico en SQL Server aislado."""

import os
from contextlib import closing
from datetime import date
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException, Request, Response
from sqlalchemy import create_engine, text

from app.core.database.entidad import Entidad, en_entidad
from app.modules.catalogos import geografia_ec, propios
from app.modules.catalogos import importaciones_geografia as cargas
from scripts.generar_aislamiento import _base, politicas
from tests.sesion import usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("PAR_I02_SQL_LOCAL") != "1",
    reason="Requiere SQL Server aislado en 127.0.0.1:11435.",
)

BACKEND = Path(__file__).resolve().parents[2]
MIGRACION = BACKEND / "migrations/cooperativa/202612281600_par_i02_geografia"


def test_vigencia_del_canton_y_parroquia_en_sql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clave = os.environ["PAR_I02_SQL_PASSWORD"].replace("}", "}}")
    cadena = (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=127.0.0.1,11435;"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;"
    )
    nombre = f"BankingPARGeo_{uuid4().hex}"
    up = MIGRACION.with_suffix(".up.sql").read_text(encoding="utf-8")
    down = MIGRACION.with_suffix(".down.sql").read_text(encoding="utf-8")
    with closing(
        pyodbc.connect(cadena + "DATABASE=master", timeout=8, autocommit=True)
    ) as master:
        assert master.execute(
            "SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))"
        ).fetchval() in (
            2,
            3,
            4,
            9,
        )
        master.execute(f"CREATE DATABASE [{nombre}]")
        try:
            destino = cadena + f"DATABASE={nombre}"
            with closing(pyodbc.connect(destino, timeout=8, autocommit=True)) as conn:
                assert conn.execute("SELECT DB_NAME()").fetchval() == nombre
                conn.execute(
                    "EXEC sys.sp_set_session_context N'migration_database',?", nombre
                )
                conn.execute("CREATE SCHEMA Catalogo")
                conn.execute("""
                    CREATE TABLE Catalogo.Ciudad (IdCiudad int NOT NULL PRIMARY KEY);
                    INSERT Catalogo.Ciudad VALUES (100);
                    EXEC sys.sp_addextendedproperty N'multientidad',N'Común',
                        N'SCHEMA',N'Catalogo',N'TABLE',N'Ciudad';
                """)
                conn.execute(up)
                conn.execute(down)
                conn.execute(down)
                conn.execute(up)
                conn.execute(up)
                conn.execute("""
                    INSERT Catalogo.Canton
                    VALUES ('0101',N'Cantón sintético A',2025,'20260101',NULL),
                           ('0101',N'Cantón sintético revisado',2026,'20261229',NULL),
                           ('2401',N'Cantón sintético B',2026,'20261229',NULL);
                    INSERT Catalogo.Parroquia
                    VALUES ('010150',N'Parroquia de la edición anterior','0101',
                            '20260101','20260101',NULL),
                           ('010151',N'Parroquia de la edición nueva','0101',
                            '20261229','20261229',NULL);
                """)
                with pytest.raises(pyodbc.IntegrityError, match="CK_Parroquia_Codigo"):
                    conn.execute("""
                        INSERT Catalogo.Parroquia
                        VALUES ('020150',N'Prefijo inválido','0101','20260101','20260101',NULL);
                    """)
                with pytest.raises(pyodbc.IntegrityError, match="FK_Parroquia_Canton"):
                    conn.execute("""
                        INSERT Catalogo.Parroquia
                        VALUES ('010150',N'Edición sin cantón','0101','20190101','20190101',NULL);
                    """)
                with pytest.raises(pyodbc.Error, match="57962"):
                    conn.execute(down)
                assert (
                    conn.execute(
                        "SELECT COUNT(*) FROM Catalogo.Ciudad WHERE IdCiudad=100"
                    ).fetchval()
                    == 1
                )
                conn.execute("""
                    CREATE TABLE Catalogo.Prueba (IdEntidad smallint NOT NULL, Dato int NOT NULL);
                    CREATE ROLE multientidad_aplicacion;
                """)
                conn.execute("CREATE SCHEMA Auditoria")
                conn.execute("""
                    CREATE TABLE Auditoria.EventoPendiente (
                        IdEvento uniqueidentifier NOT NULL PRIMARY KEY,
                        CodigoEvento varchar(60) NOT NULL,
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
                ruta = (
                    BACKEND
                    / "migrations/cooperativa/202612281650_par_i02_cargas_geograficas"
                )
                publicar = ruta.with_suffix(".up.sql").read_text(encoding="utf-8")
                retirar = ruta.with_suffix(".down.sql").read_text(encoding="utf-8")
                conn.execute(publicar)
                conn.execute(retirar)
                conn.execute(publicar)
                conn.execute(publicar)
                cat = (
                    BACKEND
                    / "migrations/cooperativa/202612281710_par_i02_catalogos_propios"
                )
                propios_up = cat.with_suffix(".up.sql").read_text(encoding="utf-8")
                conn.execute(propios_up)
                conn.execute(cat.with_suffix(".down.sql").read_text(encoding="utf-8"))
                conn.execute(propios_up)
                conn.execute(propios_up)

            engine = create_engine(
                "mssql+pyodbc://", creator=lambda: pyodbc.connect(destino, timeout=8)
            )
            try:
                with engine.connect() as consulta:
                    monkeypatch.setattr(geografia_ec, "hoy", lambda: date(2026, 12, 28))
                    activos = geografia_ec.listar_cantones(consulta)
                    assert [(f.codigo, f.edicion) for f in activos] == [("0101", 2025)]
                    assert geografia_ec.listar_cantones(consulta, "24") == []
                    assert [
                        f.codigo
                        for f in geografia_ec.listar_parroquias("0101", consulta)
                    ] == ["010150"]

                    monkeypatch.setattr(geografia_ec, "hoy", lambda: date(2026, 12, 29))
                    assert [
                        (f.codigo, f.edicion)
                        for f in geografia_ec.listar_cantones(consulta)
                    ] == [
                        ("0101", 2026),
                        ("2401", 2026),
                    ]
                    assert [
                        f.codigo
                        for f in geografia_ec.listar_parroquias("0101", consulta)
                    ] == ["010151"]
                _comprobar_publicacion(engine, monkeypatch)
                _comprobar_catalogos_propios(engine, monkeypatch)
            finally:
                engine.dispose()
        finally:
            assert (
                nombre.startswith("BankingPARGeo_")
                and len(nombre) == len("BankingPARGeo_") + 32
            )
            master.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            master.execute(f"DROP DATABASE [{nombre}]")


def _comprobar_publicacion(engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cargas, "hoy", lambda: date(2026, 12, 29))
    admin = usuario_con_roles("ADMIN")
    actor = admin.interno()
    assert actor is not None
    request = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 0)})
    filas = cargas.leer_csv(
        "geografia.csv",
        (
            "Codigo,Nombre,Edicion,Desde,Hasta\n"
            "2401,Cantón QA,2027,2027-01-01,\n"
            "240150,Cabecera QA,2027,2027-01-01,\n"
        ).encode(),
    )
    with engine.connect() as conn:
        _entidad(conn, 41)
        revision = cargas._guardar_revision(conn, actor, filas)
        assert all(f.error is None for f in revision.filas)
        _entidad(conn, 42)
        with pytest.raises(HTTPException, match="CARGA_GEOGRAFIA_NO_ENCONTRADA"):
            cargas.aplicar(revision.id_importacion, request, admin, conn)
        _entidad(conn, 41)
        for _ in range(2):
            aplicada = cargas.aplicar(revision.id_importacion, request, admin, conn)
            assert aplicada.filas_aplicadas == 2
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Auditoria.EventoPendiente")
            ).scalar()
            == 1
        )
        assert conn.execute(
            text("""
            SELECT VigenciaHasta FROM Catalogo.Canton WHERE Codigo='2401' AND Edicion=2026
        """)
        ).scalar() == date(2026, 12, 31)
        monkeypatch.setattr(geografia_ec, "hoy", lambda: date(2026, 12, 31))
        assert geografia_ec.listar_parroquias("2401", conn) == []
        monkeypatch.setattr(geografia_ec, "hoy", lambda: date(2027, 1, 1))
        assert [f.codigo for f in geografia_ec.listar_parroquias("2401", conn)] == [
            "240150"
        ]


def _entidad(conn, id_: int) -> None:
    conn.execute(
        text("EXEC sys.sp_set_session_context @key=N'IdEntidad',@value=:id"),
        {"id": id_},
    )
    conn.commit()


# REQ asvs 8.2.2
def _comprobar_catalogos_propios(engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(propios, "hoy", lambda: date(2026, 12, 28))
    admin = usuario_con_roles("ADMIN")
    request = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 0)})
    datos = propios.NuevoCatalogoPropio(
        codigo="referencias", nombre="Referencias sintéticas"
    )
    with engine.connect() as conn:
        _entidad(conn, 41)
        with en_entidad(Entidad(41)):
            a = propios.crear(datos, admin, conn, request)
            for nombre, inicio in (
                ("Hoy", date(2026, 12, 28)),
                ("Mañana", date(2026, 12, 29)),
            ):
                propio = propios.NuevoValorPropio(
                    codigo="AAA", nombre=nombre, vigencia_desde=inicio
                )
                propios.versionar(a.id_catalogo, propio, admin, conn, request)
            with pytest.raises(HTTPException, match="VIGENCIA_SOLAPADA"):
                propios.versionar(a.id_catalogo, propio, admin, conn, request)
            assert [
                v.nombre
                for v in propios.vigentes(a.id_catalogo, admin, conn, Response())
            ] == ["Hoy"]
            assert [
                v.nombre
                for v in propios.versiones(a.id_catalogo, admin, conn, Response())
            ] == ["Mañana", "Hoy"]
        _entidad(conn, 42)
        with en_entidad(Entidad(42)):
            b = propios.crear(datos, admin, conn, request)
            assert a.id_catalogo != b.id_catalogo
            assert [
                c.id_catalogo for c in propios.catalogos(admin, conn, Response())
            ] == [b.id_catalogo]
            with pytest.raises(HTTPException, match="CATALOGO_PROPIO_NO_ENCONTRADO"):
                propios.vigentes(a.id_catalogo, admin, conn, Response())
            conn.rollback()
            with pytest.raises(HTTPException, match="CATALOGO_PROPIO_NO_ENCONTRADO"):
                propios.versionar(a.id_catalogo, propio, admin, conn, request)
        _entidad(conn, 41)
        with en_entidad(Entidad(41)):
            monkeypatch.setattr(propios, "hoy", lambda: date(2026, 12, 29))
            assert [
                v.nombre
                for v in propios.vigentes(a.id_catalogo, admin, conn, Response())
            ] == ["Mañana"]
