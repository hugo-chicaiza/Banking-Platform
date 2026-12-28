"""PAR-I03.1: feriados por ciudad, reglas y series en una base desechable local."""

import os
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest

from app.core.migraciones.__main__ import ConexionSql
from app.core.migraciones.archivos import descubrir
from app.core.migraciones.ejecutor import Ejecutor
from scripts.generar_aislamiento import _base, politicas

pytestmark = pytest.mark.skipif(
    os.environ.get("PAR_I03_SQL_LOCAL") != "1",
    reason="Requiere un SQL Server desechable en 127.0.0.1 (PAR_I03_SQL_LOCAL=1)",
)

BACKEND = Path(__file__).resolve().parents[2]
MIGRACION = (
    BACKEND / "migrations/cooperativa/202612281800_par_i03_calendario_reglas_series"
)
VERIFICADOR = BACKEND / "scripts/sql/multientidad/verificar_par_i03.sql"
PREFIJO = "BankingPARI03_"

# Cómo pudo quedar creada la unicidad de Feriado y qué ámbito admitía
UNICIDAD = {
    "restriccion": """ALTER TABLE Contabilidad.Feriado ADD CONSTRAINT
        UQ_Feriado_Nombre_Desde UNIQUE (IdEntidad, Nombre, FechaDesde)""",
    "indice": """CREATE UNIQUE INDEX UQ_Feriado_Nombre_Desde
        ON Contabilidad.Feriado (IdEntidad, Nombre, FechaDesde)""",
}
SOLO_NACIONALES = "FestivaNacional=1 AND FestivaLocal=0 AND IdCiudad IS NULL"
CON_LOCALES = "FestivaNacional=1 AND IdCiudad IS NULL OR FestivaLocal=1"
PREVIAS = [("restriccion", SOLO_NACIONALES), ("indice", CON_LOCALES)]
TABLAS = {
    "Contabilidad.Feriado",
    "Parametros.SerieIndice",
    "Parametros.SerieIndiceValor",
    "ProductosFinancieros.SubProductoCalendario",
}
NUEVAS = sorted(TABLAS - {"Contabilidad.Feriado"})


def _sql(extension: str) -> str:
    return MIGRACION.with_suffix(f".{extension}.sql").read_text(encoding="utf-8")


def _estructura_previa(conn: pyodbc.Connection, unicidad: str, ambito: str) -> None:
    for esquema in ("Contabilidad", "Parametros", "ProductosFinancieros"):
        conn.execute(f"CREATE SCHEMA {esquema}")
    conn.execute(f"""
        CREATE TABLE Contabilidad.Feriado (
            IdEntidad smallint NOT NULL
                DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
            IdFeriado int IDENTITY(1,1) NOT NULL, Nombre varchar(150) NOT NULL,
            FechaDesde date NOT NULL, FechaHasta date NOT NULL,
            FestivaNacional bit NOT NULL, FestivaLocal bit NOT NULL, IdCiudad int NULL,
            CONSTRAINT PK_Feriado PRIMARY KEY (IdFeriado, IdEntidad),
            CONSTRAINT CK_Feriado_Ambito CHECK ({ambito}));
        INSERT Contabilidad.Feriado
            (IdEntidad, Nombre, FechaDesde, FechaHasta, FestivaNacional, FestivaLocal)
        VALUES (41, 'Navidad', '20261225', '20261225', 1, 0),
               (42, 'Navidad', '20261225', '20261225', 1, 0);
        CREATE TABLE Parametros.Preexistente (IdEntidad smallint NOT NULL, Dato int NOT NULL);
        CREATE TABLE ProductosFinancieros.SubProducto (
            IdSubProducto int NOT NULL, IdEntidad smallint NOT NULL,
            CONSTRAINT PK_SubProducto PRIMARY KEY (IdSubProducto, IdEntidad));
        INSERT ProductosFinancieros.SubProducto VALUES (1, 41), (2, 42);
    """)
    conn.execute(UNICIDAD[unicidad])
    conn.execute(_base()["00_base.up.sql"])
    propias = {
        "Contabilidad": "Feriado",
        "Parametros": "Preexistente",
        "ProductosFinancieros": "SubProducto",
    }
    archivos = politicas(
        [
            {"esquema": e, "tabla": t, "grupo": "Propia", "tipo": "smallint"}
            for e, t in propias.items()
        ]
    )
    for esquema in propias:
        conn.execute(archivos[f"10_politica_{esquema}.up.sql"])
        conn.execute(archivos[f"activar_{esquema}.sql"])
    conn.execute("""
        IF DATABASE_PRINCIPAL_ID(N'multientidad_aplicacion') IS NULL
            CREATE ROLE multientidad_aplicacion;
        CREATE USER aplicacion_prueba WITHOUT LOGIN;
        ALTER ROLE multientidad_aplicacion ADD MEMBER aplicacion_prueba;
    """)


def _cadena(base: str) -> str:
    clave = os.environ["PAR_I03_SQL_PASSWORD"].replace("}", "}}")
    puerto = int(os.environ.get("PAR_I03_SQL_PORT", "11435"))
    return (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER=127.0.0.1,{puerto};"
        f"UID=sa;PWD={{{clave}}};Encrypt=yes;TrustServerCertificate=yes;DATABASE={base}"
    )


def _conectar(base: str) -> closing[pyodbc.Connection]:
    return closing(pyodbc.connect(_cadena(base), timeout=8, autocommit=True))


@pytest.fixture
def laboratorio(request: pytest.FixtureRequest) -> Iterator[pyodbc.Connection]:
    nombre = PREFIJO + uuid4().hex
    with _conectar("master") as admin:
        admin.execute(f"CREATE DATABASE [{nombre}]")
        # Como Azure SQL: las lecturas usan versiones de fila
        admin.execute(f"ALTER DATABASE [{nombre}] SET READ_COMMITTED_SNAPSHOT ON")
        try:
            with _conectar(nombre) as conn:
                conn.execute(
                    "EXEC sys.sp_set_session_context @key=N'migration_database',@value=?",
                    nombre,
                )
                _estructura_previa(conn, *request.param)
                yield conn
        finally:
            admin.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{nombre}]")


def _entidad(conn: pyodbc.Connection, id_entidad: int | None) -> None:
    conn.execute(
        "EXEC sys.sp_set_session_context @key=N'IdEntidad',@value=?", id_entidad
    )


def _verificar(conn: pyodbc.Connection) -> tuple[dict[str, tuple], dict[str, str]]:
    cursor = conn.execute(VERIFICADOR.read_text(encoding="utf-8"))
    tablas = {f"{f.Esquema}.{f.Tabla}": tuple(f)[3:] for f in cursor.fetchall()}
    assert cursor.nextset()
    restricciones = cursor.fetchall()
    assert all(r.Vigente == 1 for r in restricciones)
    return tablas, {r.Restriccion: r.Definicion for r in restricciones}


def _feriado(conn: pyodbc.Connection, ciudad: int | None, nacional: bool) -> None:
    conn.execute(
        """
        INSERT Contabilidad.Feriado
            (Nombre, FechaDesde, FechaHasta, FestivaNacional, FestivaLocal, IdCiudad)
        VALUES ('Fundación', '20261206', '20261206', ?, ?, ?)
        """,
        nacional,
        not nacional,
        ciudad,
    )


def _contar(conn: pyodbc.Connection, tabla: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {tabla}").fetchval()


def _cargar_serie(conn: pyodbc.Connection) -> int:
    serie = conn.execute("""
        INSERT Parametros.SerieIndice (Codigo, Nombre, Unidad, Periodicidad, Fuente)
        OUTPUT inserted.IdSerie
        VALUES ('TASA_PRUEBA', N'Tasa de prueba', 'PORCENTAJE', 'MENSUAL', N'Prueba')
    """).fetchval()
    for fecha, valor in (("20261001", 7.1), ("20261101", 7.25), ("20261201", 7.4)):
        conn.execute(
            "INSERT Parametros.SerieIndiceValor (IdSerie, Fecha, Valor) VALUES (?, ?, ?)",
            serie,
            fecha,
            valor,
        )
    return serie


@pytest.mark.parametrize("laboratorio", PREVIAS, indirect=True)
def test_reversible_con_un_feriado_cantonal_y_una_serie_cargada(laboratorio):
    conn = laboratorio
    _, originales = _verificar(conn)
    conn.execute(_sql("up"))
    conn.execute(_sql("up"))
    tablas, restricciones = _verificar(conn)
    assert tablas.keys() == TABLAS
    for nombre in NUEVAS:
        grupo, tipo, anulable, defecto, filtros, bloqueos = tablas[nombre]
        assert (grupo, tipo, anulable) == ("Propia", "smallint", False)
        assert "session_context" in defecto.lower()
        assert (filtros, bloqueos) == (1, 1)
    assert tablas["Contabilidad.Feriado"][-2:] == (1, 1)
    assert (
        restricciones["UQ_Feriado_Nombre_Desde"]
        == "IdEntidad, Nombre, FechaDesde, IdCiudad"
    )

    _entidad(conn, 41)
    _feriado(conn, 170150, nacional=False)
    _feriado(conn, 90150, nacional=False)
    serie = _cargar_serie(conn)
    regla = conn.execute("""
        INSERT ProductosFinancieros.SubProductoCalendario (IdSubProducto, VigenciaDesde)
        OUTPUT inserted.Desplazamiento, inserted.BaseDias, inserted.ConteoMeses
        VALUES (1, '20261228')
    """).fetchone()
    assert tuple(regla) == ("NINGUNO", 360, "COMPLETOS")

    with pytest.raises(pyodbc.Error, match="57977"):
        conn.execute(_sql("down"))
    # El rechazo no quita datos ni deja una tabla sin su filtro
    assert _verificar(conn) == (tablas, restricciones)
    assert _contar(conn, "Contabilidad.Feriado") == 3
    assert _contar(conn, "Parametros.SerieIndiceValor") == 3

    conn.execute("DELETE ProductosFinancieros.SubProductoCalendario")
    conn.execute("DELETE Parametros.SerieIndiceValor")
    conn.execute("DELETE Parametros.SerieIndice WHERE IdSerie=?", serie)
    # Sin reglas ni series, el mismo feriado en dos ciudades también la detiene
    with pytest.raises(pyodbc.Error, match="57977"):
        conn.execute(_sql("down"))
    conn.execute("DELETE Contabilidad.Feriado WHERE IdCiudad IS NOT NULL")
    conn.execute(_sql("down"))
    conn.execute(_sql("down"))
    tablas, restricciones = _verificar(conn)
    assert restricciones == originales
    assert all(tablas[t][0] is None for t in NUEVAS)
    assert tablas["Contabilidad.Feriado"][-2:] == (1, 1)
    assert _contar(conn, "Contabilidad.Feriado") == 1
    conn.execute(_sql("up"))


@pytest.mark.parametrize("laboratorio", PREVIAS[:1], indirect=True)
def test_la_reversion_no_pierde_un_feriado_que_antes_no_cabia(laboratorio):
    conn = laboratorio
    conn.execute(_sql("up"))
    _entidad(conn, 42)
    _feriado(conn, 170150, nacional=False)
    _entidad(conn, 41)
    with pytest.raises(pyodbc.Error, match="CK_Feriado_Ambito"):
        conn.execute(_sql("down"))
    _entidad(conn, 42)
    assert _contar(conn, "Contabilidad.Feriado") == 2


@pytest.mark.parametrize("laboratorio", PREVIAS[:1], indirect=True)
def test_reglas_de_datos_y_separacion_por_entidad(laboratorio):
    conn = laboratorio
    conn.execute(_sql("up"))
    _entidad(conn, 41)
    # Primero el ámbito: sobre un feriado ya cargado, el motor informa el duplicado
    for ciudad, nacional in ((170150, True), (None, False)):
        with pytest.raises(pyodbc.IntegrityError, match="CK_Feriado_Ambito"):
            _feriado(conn, ciudad, nacional)
    for ciudad, nacional in ((None, True), (170150, False)):
        _feriado(conn, ciudad, nacional)
        with pytest.raises(pyodbc.IntegrityError, match="UQ_Feriado_Nombre_Desde"):
            _feriado(conn, ciudad, nacional)
    serie = _cargar_serie(conn)
    with pytest.raises(pyodbc.IntegrityError, match="PK_SerieIndiceValor"):
        conn.execute(
            "INSERT Parametros.SerieIndiceValor (IdSerie, Fecha, Valor) "
            "VALUES (?, '20261201', 9)",
            serie,
        )
    # Una corrección es otra revisión de la misma fecha; el valor anterior se conserva
    revision = (
        "INSERT Parametros.SerieIndiceValor (IdSerie, Fecha, Revision, Valor) "
        "VALUES (?, '20261201', ?, 7.45)"
    )
    conn.execute(revision, serie, 2)
    assert _contar(conn, "Parametros.SerieIndiceValor") == 4
    with pytest.raises(pyodbc.IntegrityError, match="CK_SerieIndiceValor_Revision"):
        conn.execute(revision, serie, 0)
    regla = (
        "INSERT ProductosFinancieros.SubProductoCalendario "
        "(IdSubProducto, VigenciaDesde, Desplazamiento, BaseDias, ConteoMeses) "
        "VALUES (?, ?, ?, ?, ?)"
    )
    conn.execute(regla, 1, "20260101", "NINGUNO", 360, "COMPLETOS")
    conn.execute(regla, 1, "20261228", "SIGUIENTE", 365, "REALES")
    for valores, restriccion in (
        ((1, "20261228", "ANTERIOR", 360, "REALES"), "UQ_SubProductoCalendario"),
        ((1, "20270101", "OTRO", 360, "REALES"), "CK_SubProductoCalendario_Despl"),
        ((1, "20270101", "ANTERIOR", 366, "REALES"), "CK_SubProductoCalendario_Base"),
        ((1, "20270101", "ANTERIOR", 360, "OTRO"), "CK_SubProductoCalendario_Conteo"),
        ((2, "20270101", "ANTERIOR", 360, "REALES"), "FK_SubProductoCalendario"),
    ):
        with pytest.raises(pyodbc.IntegrityError, match=restriccion):
            conn.execute(regla, *valores)
    # Corregir la regla de una fecha también agrega otra revisión
    revision = (
        "INSERT ProductosFinancieros.SubProductoCalendario "
        "(IdSubProducto, VigenciaDesde, Revision) VALUES (1, '20261228', ?)"
    )
    conn.execute(revision, 2)
    assert _contar(conn, "ProductosFinancieros.SubProductoCalendario") == 3
    with pytest.raises(pyodbc.IntegrityError, match="CK_SubProductoCalendario_Rev"):
        conn.execute(revision, 0)

    _entidad(conn, 42)
    assert [_contar(conn, t) for t in NUEVAS] == [0, 0, 0]
    assert _contar(conn, "Contabilidad.Feriado") == 1
    with pytest.raises(pyodbc.IntegrityError, match="FK_SerieIndiceValor_Serie"):
        conn.execute(
            "INSERT Parametros.SerieIndiceValor (IdSerie, Fecha, Valor) "
            "VALUES (?, '20270101', 1)",
            serie,
        )
    with pytest.raises(pyodbc.Error, match="33504"):
        conn.execute(
            "INSERT Parametros.SerieIndiceValor (IdEntidad, IdSerie, Fecha, Valor) "
            "VALUES (41, ?, '20270101', 1)",
            serie,
        )
    _cargar_serie(conn)


@pytest.mark.parametrize("laboratorio", PREVIAS[1:], indirect=True)
def test_un_feriado_ambiguo_de_otra_entidad_detiene_la_migracion(laboratorio):
    conn = laboratorio
    antes = _verificar(conn)
    _entidad(conn, 42)
    # La definición anterior lo admitía: local, pero sin ciudad
    _feriado(conn, None, nacional=False)
    _entidad(conn, 41)
    with pytest.raises(pyodbc.Error, match="57975"):
        conn.execute(_sql("up"))
    assert _verificar(conn) == antes


@pytest.mark.parametrize("laboratorio", PREVIAS[:1], indirect=True)
def test_la_aplicacion_lee_y_agrega_pero_no_reescribe_el_historial(laboratorio):
    conn = laboratorio
    conn.execute(_sql("up"))
    _entidad(conn, 41)
    conn.execute("EXECUTE AS USER='aplicacion_prueba'")
    try:
        _cargar_serie(conn)
        assert _contar(conn, "Parametros.SerieIndiceValor") == 3
        for tabla, columna in (
            ("Parametros.SerieIndice", "Nombre=N'x'"),
            ("Parametros.SerieIndiceValor", "Valor=0"),
            ("ProductosFinancieros.SubProductoCalendario", "BaseDias=365"),
        ):
            for sentencia in (f"UPDATE {tabla} SET {columna}", f"DELETE {tabla}"):
                with pytest.raises(pyodbc.Error, match="229"):
                    conn.execute(sentencia)
    finally:
        conn.execute("REVERT")


def _aplicar_con_el_ejecutor(conn: pyodbc.Connection) -> list[str]:
    base = conn.execute("SELECT DB_NAME()").fetchval()
    sql = ConexionSql(_cadena(base))
    try:
        return Ejecutor(
            sql,
            base="cooperativa",
            nombre_base=base,
            login_aplicacion="",
            migraciones=[
                m
                for m in descubrir(MIGRACION.parent)
                if m.archivo == f"{MIGRACION.name}.up.sql"
            ],
            habilitado=True,
            entidades=lambda: [41, 42],
        ).aplicar()
    finally:
        sql._conn.close()
        sql._conn.engine.dispose()


@pytest.mark.parametrize("laboratorio", PREVIAS[1:], indirect=True)
def test_el_ejecutor_la_aplica_y_la_registra_o_no_deja_nada(laboratorio):
    conn = laboratorio
    antes = _verificar(conn)
    _entidad(conn, 42)
    _feriado(conn, None, nacional=False)
    with pytest.raises(pyodbc.Error, match="57975"):
        _aplicar_con_el_ejecutor(conn)
    assert _verificar(conn) == antes
    assert _contar(conn, "Migracion.Bitacora") == 0

    conn.execute("DELETE Contabilidad.Feriado WHERE FestivaLocal=1")
    assert _aplicar_con_el_ejecutor(conn) == [f"{MIGRACION.name}.up.sql"]
    assert _contar(conn, "Migracion.Bitacora") == 1
    assert _verificar(conn)[0].keys() == TABLAS
    assert _aplicar_con_el_ejecutor(conn) == []


@pytest.mark.parametrize("laboratorio", PREVIAS[:1], indirect=True)
def test_nadie_lee_feriados_mientras_el_filtro_esta_retirado(laboratorio):
    conn = laboratorio
    with _conectar(conn.execute("SELECT DB_NAME()").fetchval()) as otra:
        _entidad(otra, 41)
        assert _contar(otra, "Contabilidad.Feriado") == 1
        otra.execute("SET LOCK_TIMEOUT 300")
        conn.execute("BEGIN TRANSACTION")
        conn.execute(
            "ALTER SECURITY POLICY Aislamiento.Entidad_Contabilidad "
            "DROP FILTER PREDICATE ON Contabilidad.Feriado"
        )
        with pytest.raises(pyodbc.Error, match="1222"):
            _contar(otra, "Contabilidad.Feriado")
        conn.execute("ROLLBACK")
        assert _contar(otra, "Contabilidad.Feriado") == 1
