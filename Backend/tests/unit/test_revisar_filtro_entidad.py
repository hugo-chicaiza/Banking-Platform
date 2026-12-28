"""Control de revisión del filtro por entidad (AIS-I04.1). Sin motor SQL."""

import pytest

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
    assert r.revisar_tablas([(_NUEVA, sql)]) == []


@pytest.mark.parametrize(
    "sql",
    [
        _TABLA,
        _TABLA + _GRUPO.format(valor="N'Otro'"),
        "CREATE TABLE SinEsquema (x int);",
        _TABLA + _PROPIA,
        _TABLA + _PROPIA + _FILTRO,
        _TABLA + _PROPIA + _BLOQUEO,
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
    excepcion = {("Caja", "Nueva"): "motivo"}
    sin_politica = [(_NUEVA, _TABLA + _PROPIA)]
    assert r.excepciones_obsoletas(sin_politica, excepcion) == []
    assert r.excepciones_obsoletas([], excepcion)
    con_politica = [(_NUEVA, _TABLA + _PROPIA + _FILTRO + _BLOQUEO)]
    assert r.excepciones_obsoletas(con_politica, excepcion)
