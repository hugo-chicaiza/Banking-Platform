"""Control de revisión del filtro por entidad (AIS-I04.1). Sin motor SQL."""

import shutil
from pathlib import Path

import pytest

from app.core.migraciones.archivos import descubrir
from scripts import revisar_filtro_entidad as r

_GRUPO = (
    "EXEC sys.sp_addextendedproperty @name=N'multientidad', @value={valor},\n"
    "    @level0type=N'SCHEMA', @level0name=N'Caja',\n"
    "    @level1type=N'TABLE', @level1name=N'Nueva';\n"
)
_PROPIA = _GRUPO.format(valor="N'Propia'")
_TABLA = (
    "CREATE TABLE Caja.Nueva (\n"
    "    IdEntidad smallint NOT NULL CONSTRAINT DF_Nueva_IdEntidad\n"
    "        DEFAULT (ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1))\n"
    ");\n"
)
_FILTRO = "ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Caja.Nueva;\n"
_BLOQUEO = "ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Caja.Nueva;\n"
_NUEVA = "202701010000_caja_nueva.up.sql"
_MOTIVO = {("Caja", "Nueva"): "motivo"}
_COMPLETA = _TABLA + _PROPIA + _FILTRO + _BLOQUEO


def test_el_codigo_y_las_migraciones_actuales_pasan():
    assert r.main() == 0


def _app(tmp_path, fuente: str, excepciones=None) -> list[str]:
    (tmp_path / "modulo.py").write_text(fuente, encoding="utf-8")
    return r.revisar_motores(tmp_path, excepciones or {})


@pytest.mark.parametrize(
    "fuente",
    [
        "from sqlalchemy import create_engine\ndef f():\n    create_engine('x')\n",
        "from sqlalchemy import create_engine as ce\nmotor = ce('x')\n",
        "import sqlalchemy as sa\nmotor = sa.create_engine('x')\n",
        (
            "from sqlalchemy.ext.asyncio import create_async_engine\n"
            "abrir = create_async_engine\n"
        ),
        "import pyodbc\ndef f():\n    pyodbc.connect('x')\n",
        "from pyodbc import connect\nconnect('x')\n",
        "from app.core.database.db import create_engine\ncreate_engine('x')\n",
        "from app.core.database import db\ndb.create_engine('x')\n",
        "from . import db\ndb.create_engine('x')\n",
        "from .. import database\ndatabase.db.create_engine('x')\n",
        "from .db import create_engine\ncreate_engine('x')\n",
        "from sqlalchemy import *\nmotor = create_engine('x')\n",
        "from pyodbc import *\nconnect('x')\n",
    ],
)
def test_una_conexion_fuera_de_get_engine_falla(tmp_path, fuente):
    assert _app(tmp_path, fuente)


def test_la_excepcion_vale_solo_para_su_funcion(tmp_path):
    fuente = (
        "from sqlalchemy import create_engine\n"
        "def f():\n    create_engine('x')\n"
        "def g():\n    create_engine('x')\n"
    )
    fallos = _app(tmp_path, fuente, {("modulo.py", "f"): "motivo"})
    assert fallos == ["app/modulo.py:5: abre una conexión SQL fuera de get_engine"]


def test_una_excepcion_sin_motivo_o_sin_uso_falla(tmp_path):
    fuente = "from sqlalchemy import create_engine\ndef f():\n    create_engine('x')\n"
    assert _app(tmp_path, fuente, {("modulo.py", "f"): " "})
    assert _app(tmp_path, "x = 1\n", {("modulo.py", "f"): "motivo"})


@pytest.mark.parametrize(
    "sql",
    [
        _TABLA + _PROPIA + _FILTRO + _BLOQUEO,
        _TABLA + _GRUPO.format(valor="N'Com' + NCHAR(250) + N'n'"),
        (
            "-- CREATE TABLE Caja.Comentada (x int);\n/* CREATE TABLE Caja.Otra */\n"
            "CREATE TABLE #temporal (x int);\n"
        ),
        # Variable de tabla dentro de la migración de grupos, con comillas dobladas
        (
            "CREATE TABLE [Caja].[Nueva] (x int);\n"
            "INSERT INTO @t (Tabla, Grupo) VALUES (N'Nueva', N'T' + NCHAR(233) + N'cnica');\n"
            "SET @s = N' @name=N''multientidad'', @level0name=N''Caja'', ';\n"
        ),
    ],
)
def test_una_tabla_bien_declarada_pasa(sql):
    assert r.revisar_tablas([(_NUEVA, sql)], no_propias=_MOTIVO) == []


@pytest.mark.parametrize(
    "sql",
    [
        _TABLA,
        _TABLA + _GRUPO.format(valor="N'Otro'"),
        "CREATE TABLE SinEsquema (x int);",
        _TABLA + _PROPIA,
        _TABLA + _PROPIA + _FILTRO,
        _TABLA + _PROPIA + _BLOQUEO,
        _TABLA + _PROPIA + _FILTRO + _BLOQUEO.replace(";", " AFTER INSERT;"),
        "CREATE TABLE Caja.Nueva (IdEntidad smallint NOT NULL CONSTRAINT "
        "DF_Nueva_IdEntidad DEFAULT (1));" + _PROPIA + _FILTRO + _BLOQUEO,
        "CREATE TABLE Caja.Nueva (x int);" + _PROPIA + _FILTRO + _BLOQUEO,
    ],
)
def test_una_tabla_nueva_incompleta_falla(sql):
    assert r.revisar_tablas([(_NUEVA, sql)])


def test_la_clasificacion_puede_llegar_despues_y_vale_la_ultima():
    crear = ("202611010000_caja_nueva.up.sql", "CREATE TABLE Caja.Nueva (x int);")
    grupo = ("202612241304_multientidad_caja.up.sql", _PROPIA)
    assert r.revisar_tablas([crear, grupo]) == []
    mala = ("202612251200_caja_otra.up.sql", _GRUPO.format(valor="N'Otro'"))
    assert r.revisar_tablas([crear, grupo, mala])


def test_una_excepcion_de_politica_sin_uso_falla():
    sin_politica = [[(_NUEVA, _TABLA + _PROPIA)]]
    assert r.excepciones_obsoletas(sin_politica, _MOTIVO, {}) == []
    assert r.excepciones_obsoletas([], _MOTIVO, {})
    assert r.excepciones_obsoletas([[(_NUEVA, _COMPLETA)]], _MOTIVO, {})


@pytest.mark.parametrize("grupo", ["Común", "Decidir", "Técnica"])
def test_una_tabla_nueva_no_propia_exige_motivo(grupo):
    sql = "CREATE TABLE Caja.Nueva (x int);" + _GRUPO.format(valor=f"N'{grupo}'")
    assert r.revisar_tablas([(_NUEVA, sql)], no_propias={})
    assert r.revisar_tablas([(_NUEVA, sql)], no_propias={("Caja", "Nueva"): " "})
    assert r.revisar_tablas([(_NUEVA, sql)], no_propias=_MOTIVO) == []
    assert r.excepciones_obsoletas([[(_NUEVA, sql)]], {}, _MOTIVO) == []
    assert r.excepciones_obsoletas([[(_NUEVA, _COMPLETA)]], {}, _MOTIVO)


def test_la_columna_de_otro_esquema_no_vale():
    otra = _COMPLETA.replace("Caja", "Canal")
    sin_columna = "CREATE TABLE Caja.Nueva (x int);" + _PROPIA + _FILTRO + _BLOQUEO
    fallos = r.revisar_tablas([(_NUEVA, otra + sin_columna)])
    assert fallos and all("Caja.Nueva" in f for f in fallos)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * INTO Caja.Copia FROM Caja.Nueva;",
        "SELECT a, b\nINTO [Caja].[Copia]\nFROM Caja.Nueva",
        'CREATE TABLE "Caja"."Copia" (x int);',
        'CREATE TABLE [Caja] . "Copia" (x int);',
    ],
)
def test_otras_formas_de_crear_una_tabla_se_revisan(sql):
    fallos = r.revisar_tablas([(_NUEVA, sql)])
    assert fallos == [f"{_NUEVA}: Caja.Copia sin grupo multientidad válido"]


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO Caja.Copia SELECT * FROM Caja.Nueva;",
        "MERGE INTO Caja.Copia AS c USING x ON 1 = 1;",
        "UPDATE Caja.Nueva SET a = 1 OUTPUT inserted.a INTO Caja.Copia;",
        "SELECT * INTO #copia FROM Caja.Nueva;",
    ],
)
def test_un_into_que_no_crea_tabla_no_cuenta(sql):
    assert r.revisar_tablas([(_NUEVA, sql)]) == []


_REALES = Path(__file__).resolve().parents[2] / "migrations" / "cooperativa"
_POSTERIOR = "202701010000_prueba_posterior.up.sql"
_POLITICA = "ALTER SECURITY POLICY Aislamiento.Entidad_Caja "


def _tras_las_reales(sql: str) -> list[str]:
    archivos = [(m.archivo, m.contenido) for m in descubrir(_REALES)]
    return r.revisar_tablas([*archivos, (_POSTERIOR, sql)])


@pytest.mark.parametrize(
    "sql",
    [
        # Tabla nueva, cuya política está en su migración
        _POLITICA + "DROP FILTER PREDICATE ON Caja.AtencionSocio;",
        _POLITICA + "DROP BLOCK PREDICATE ON [caja].[atencionsocio];",
        _POLITICA + "ALTER FILTER PREDICATE dbo.fn_Todo(IdEntidad) ON Caja.CajaFisica;",
        # Tablas convertidas: su política la emite el generador
        _POLITICA + "DROP FILTER PREDICATE ON Caja.CajaFisica;",
        _POLITICA + "WITH (STATE = OFF);",
        "EXEC(N'" + _POLITICA + "WITH (STATE = OFF);');",
        "DROP SECURITY POLICY Aislamiento.Entidad_Caja;",
        "DROP SECURITY POLICY IF EXISTS [Aislamiento].[Entidad_Caja];",
        "ALTER TABLE Caja.CajaFisica DROP COLUMN IdEntidad;",
        "ALTER TABLE [Caja].[CajaFisica] DROP COLUMN IF EXISTS x, [IdEntidad]",
        "ALTER TABLE Caja.CajaFisica DROP CONSTRAINT x, COLUMN IdEntidad;",
        "ALTER TABLE Caja.CajaFisica DROP CONSTRAINT IF EXISTS DF_CajaFisica_IdEntidad;",
        (
            "ALTER TABLE Caja.CajaFisica DROP CONSTRAINT DF_CajaFisica_IdEntidad;\n"
            "ALTER TABLE Caja.CajaFisica ADD CONSTRAINT DF_CajaFisica_IdEntidad "
            "DEFAULT (1) FOR IdEntidad;"
        ),
        _GRUPO.format(valor="N'Común'").replace("Nueva", "CajaFisica"),
    ],
)
def test_una_migracion_posterior_que_retira_el_aislamiento_falla(sql):
    assert _tras_las_reales(sql)


@pytest.mark.parametrize(
    "sql",
    [
        _POLITICA + "WITH (STATE = OFF);\n" + _POLITICA + "WITH (STATE = ON);",
        (
            _POLITICA
            + "DROP FILTER PREDICATE ON Caja.AtencionSocio;\n"
            + _POLITICA
            + "ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) "
            "ON Caja.AtencionSocio;"
        ),
        (
            "ALTER TABLE Caja.CajaFisica DROP CONSTRAINT DF_CajaFisica_IdEntidad;\n"
            "ALTER TABLE Caja.CajaFisica ADD CONSTRAINT DF_CajaFisica_IdEntidad "
            "DEFAULT (ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1)) "
            "FOR IdEntidad;"
        ),
        "DROP TABLE Caja.AtencionSocio;",
        "ALTER TABLE Caja.CajaFisica DROP COLUMN OtraColumna;",
        "-- DROP SECURITY POLICY Aislamiento.Entidad_Caja;",
    ],
)
def test_una_migracion_posterior_que_repone_o_no_retira_pasa(sql):
    assert _tras_las_reales(sql) == []


@pytest.mark.parametrize("nombre", ["20270101_x.sql", "sin_fecha.tsql"])
def test_un_guion_suelto_nuevo_tambien_exige_motivo(tmp_path, nombre):
    for base in ("cooperativa", "seguridad"):
        (tmp_path / base).mkdir()
    sql = "CREATE TABLE Caja.Nueva (x int);" + _GRUPO.format(valor="N'Decidir'")
    (tmp_path / nombre).write_text(sql, encoding="utf-8")
    assert r.revisar_migraciones(tmp_path, {}, {})
    assert r.revisar_migraciones(tmp_path, {}, _MOTIVO) == []


def test_las_reversiones_no_cuentan(tmp_path):
    for base in ("cooperativa", "seguridad"):
        (tmp_path / base).mkdir()
    carpeta = tmp_path / "cooperativa"
    (carpeta / _NUEVA).write_text(_COMPLETA, encoding="utf-8")
    (carpeta / _NUEVA.replace(".up.", ".down.")).write_text(
        "DROP SECURITY POLICY Aislamiento.Entidad_Caja;\n"
        "ALTER TABLE Caja.Nueva DROP COLUMN IdEntidad;",
        encoding="utf-8",
    )
    assert r.revisar_migraciones(tmp_path, {}, {}) == []


def test_la_siembra_decide_cada_tabla_propia():
    assert r.revisar_siembra() == []


def test_una_tabla_propia_sin_decision_de_siembra_falla(tmp_path, monkeypatch):
    for base in ("cooperativa", "seguridad"):
        shutil.copytree(r._BACKEND / "migrations" / base, tmp_path / base)
    (tmp_path / "cooperativa" / "209901010000_nueva.up.sql").write_text(
        "CREATE TABLE ATM.Inventada (IdEntidad smallint NOT NULL);\n"
        "EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',\n"
        "    @level0type=N'SCHEMA', @level0name=N'ATM',\n"
        "    @level1type=N'TABLE', @level1name=N'Inventada';\n",
        encoding="ascii",
    )
    assert r.revisar_siembra(tmp_path) == [
        "cooperativa: atm.inventada es Propia y no tiene decisión de siembra"
    ]
    obsoleta = r.semillas.SIN_SIEMBRA["cooperativa"] | {"ATM": "Inventada Fantasma"}
    monkeypatch.setitem(r.semillas.SIN_SIEMBRA, "cooperativa", obsoleta)
    assert "cooperativa: atm.fantasma tiene decisión de siembra y no es Propia" in (
        r.revisar_siembra(tmp_path)
    )


def test_la_politica_trasladada_exige_reponer_los_predicados():
    quitar = "DROP SECURITY POLICY Aislamiento.Entidad_HomologacionCiiu;"
    fallos = _tras_las_reales(quitar)
    assert any("catalogo.homologacionciiu el predicado FILTER" in f for f in fallos)
    assert any("catalogo.homologacionciiu el predicado BLOCK" in f for f in fallos)

    reponer = """ALTER SECURITY POLICY Aislamiento.Entidad_Catalogo
        ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad)
            ON Catalogo.HomologacionCiiu,
        ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad)
            ON Catalogo.HomologacionCiiu;"""
    assert _tras_las_reales(quitar + reponer) == []
