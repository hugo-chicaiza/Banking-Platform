"""Migraciones de E4-09 (#506): parámetros y evento del Seguro de Depósitos.

Sin base de datos: se revisa el texto de los guiones (guarda de base destino, un solo
lote, intercalación de las tablas variables, idempotencia y reversión).
"""

import re
from pathlib import Path

import pytest

from app.core.migraciones.archivos import NOMBRE, lotes
from app.modules.contabilidad import seguro_depositos

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_COOPERATIVA = (
    _MIGRACIONES / "cooperativa" / "202612031300_contabilidad_seguro_depositos"
)
_SEGURIDAD = _MIGRACIONES / "seguridad" / "202612031310_contabilidad_seguro_depositos"
_NUMEROS = {_COOPERATIVA: 57891, _SEGURIDAD: 57892}


def _leer(base: Path, sufijo: str) -> str:
    return base.with_name(base.name + sufijo).read_text(encoding="utf-8")


def _sin_espacios(sql: str) -> str:
    return re.sub(r"\s+", " ", sql)


_TABLA_VARIABLE = re.compile(
    r"DECLARE\s+@\w+\s+table\s*\((.*?)\);", re.IGNORECASE | re.DOTALL
)
_TEXTO = re.compile(r"^\w+\s+n?(?:var)?char\b", re.IGNORECASE)


def _columnas_de_texto(sql: str) -> list[str]:
    columnas = []
    for cuerpo in _TABLA_VARIABLE.findall(sql):
        # Las comas de decimal(19, 4) no separan columnas
        for columna in re.split(r",(?![^()]*\))", cuerpo):
            columna = " ".join(columna.split())
            if _TEXTO.match(columna):
                columnas.append(columna)
    return columnas


@pytest.mark.parametrize("base", [_COOPERATIVA, _SEGURIDAD])
def test_tienen_up_y_down_con_nombre_valido(base):
    assert NOMBRE.fullmatch(base.name + ".up.sql")
    assert base.with_name(base.name + ".down.sql").exists()


@pytest.mark.parametrize("base", [_COOPERATIVA, _SEGURIDAD])
@pytest.mark.parametrize("sufijo", [".up.sql", ".down.sql"])
def test_exigen_la_base_destino_y_una_sola_transaccion(base, sufijo):
    sql = _leer(base, sufijo)

    guarda = sql.index("SESSION_CONTEXT(N'migration_database')")
    assert guarda < sql.index("BEGIN TRANSACTION")
    assert "SET XACT_ABORT ON" in sql
    assert f"THROW {_NUMEROS[base]}," in sql
    assert sql.rstrip().endswith("COMMIT TRANSACTION;")
    assert len(lotes(sql)) == 1  # sin GO: todo o nada


@pytest.mark.parametrize("base", [_COOPERATIVA, _SEGURIDAD])
@pytest.mark.parametrize("sufijo", [".up.sql", ".down.sql"])
def test_tablas_variables_con_intercalacion(base, sufijo):
    columnas = _columnas_de_texto(_leer(base, sufijo))

    assert columnas
    for columna in columnas:
        assert "COLLATE" in columna, columna


# ---------------------------------------------------------------------------
# CooperativaDB: parámetros sin valor
# ---------------------------------------------------------------------------


def test_cooperativa_define_los_tres_parametros_del_codigo():
    sql = _leer(_COOPERATIVA, ".up.sql")

    for clave in seguro_depositos.PARAMETROS:
        assert f"('{clave}', 'Contabilidad'," in sql
    assert sql.count("'Decimal', 'Porcentaje', 0, 100)") == 2
    assert "'Decimal', 'USD', 0, NULL)" in sql


def test_cooperativa_no_registra_valores():
    sql = _leer(_COOPERATIVA, ".up.sql")

    assert "ParametroValor" not in sql


def test_cooperativa_es_idempotente_y_detecta_otra_definicion():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    assert (
        "WHERE NOT EXISTS ( SELECT 1 FROM Parametros.Parametro AS p WITH (UPDLOCK, HOLDLOCK)"
        in sql
    )
    assert "EXCEPT" in sql
    assert "existe con otra definicion" in sql
    assert "Clave varchar(60) COLLATE Latin1_General_100_BIN2" in sql
    assert "TipoDato varchar(10) COLLATE Latin1_General_100_BIN2" in sql


def test_cooperativa_down_conserva_parametros_con_valores():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".down.sql"))

    assert "Parametros.ParametroValor" in sql
    assert sql.index("THROW 57891, 'Los parametros") < sql.index(
        "DELETE p FROM Parametros.Parametro"
    )
    for clave in seguro_depositos.PARAMETROS:
        assert f"('{clave}')" in sql


# ---------------------------------------------------------------------------
# SeguridadDB: evento
# ---------------------------------------------------------------------------


def test_seguridad_registra_el_evento_en_transaccion():
    sql = _leer(_SEGURIDAD, ".up.sql")

    assert f"('{seguro_depositos.EVENTO_PRIMA}', 'contabilidad', 'Sensible', 1)" in sql
    assert "WHERE NOT EXISTS" in sql
    assert "EXCEPT" in sql


def test_seguridad_down_respeta_la_bitacora():
    sql = _sin_espacios(_leer(_SEGURIDAD, ".down.sql"))

    assert "Auditoria.vw_Bitacora" in sql
    assert sql.index("THROW 57892, 'El evento ya tiene") < sql.index(
        "DELETE t FROM Auditoria.TipoEvento"
    )
