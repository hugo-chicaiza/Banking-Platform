"""Migraciones de E2-04 (#373): tipos de asiento y conceptos contables.

Sin base de datos: se revisa el texto de los guiones (guarda de base destino, un solo
lote, semilla de RequiereAprobacion y Modulo, y reversión). La ejecución real la hace
Julian en dev con la copia para DBeaver.
"""

import re
from pathlib import Path

import pytest

from app.core.migraciones.archivos import NOMBRE, lotes

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_COOPERATIVA = (
    _MIGRACIONES / "cooperativa" / "202612082000_contabilidad_tipos_asiento_modulo"
)
_SEGURIDAD = (
    _MIGRACIONES / "seguridad" / "202612082010_contabilidad_tipos_conceptos_eventos"
)
_EVENTOS = ("CON_CONCEPTO_CREADO", "CON_CONCEPTO_EDITADO", "CON_TIPO_ASIENTO_EDITADO")
_MODULOS = ("Caja", "ATM", "Creditos", "Cuentas", "Contabilidad")
# Los 38 tipos de dev por módulo (confirmados en la base el 2026-12-08)
_POR_MODULO = {"Caja": 11, "ATM": 6, "Creditos": 4, "Cuentas": 7, "Contabilidad": 10}
_MANUALES = (
    "ASIENTO_MANUAL",
    "MANUAL_APERTURA",
    "MANUAL_GENERAL",
    "MANUAL_RECLASIFICACION",
)
_PAR = re.compile(r"\(''([A-Z0-9_]+)'', ''(\w+)''\)")


def _leer(base: Path, sufijo: str) -> str:
    return base.with_name(base.name + sufijo).read_text(encoding="utf-8")


def _sin_espacios(sql: str) -> str:
    return re.sub(r"\s+", " ", sql)


def _mapa() -> list[tuple[str, str]]:
    """Pares (código, módulo) de la lista VALUES de la semilla."""
    return _PAR.findall(_leer(_COOPERATIVA, ".up.sql"))


# ---------------------------------------------------------------------------
# Cooperativa: RequiereAprobacion y Modulo de Contabilidad.TiposAsiento
# ---------------------------------------------------------------------------


def test_cooperativa_tiene_up_y_down_con_nombre_valido():
    assert NOMBRE.fullmatch(_COOPERATIVA.name + ".up.sql")
    assert _COOPERATIVA.with_name(_COOPERATIVA.name + ".down.sql").exists()


@pytest.mark.parametrize("sufijo", [".up.sql", ".down.sql"])
def test_cooperativa_exige_la_base_y_una_sola_transaccion(sufijo):
    sql = _leer(_COOPERATIVA, sufijo)

    assert sql.index("SESSION_CONTEXT(N'migration_database')") < sql.index(
        "BEGIN TRANSACTION"
    )
    assert "SET XACT_ABORT ON" in sql
    assert "THROW 57373," in sql
    assert sql.rstrip().endswith("COMMIT TRANSACTION;")
    assert len(lotes(sql)) == 1  # sin GO: todo o nada
    # La línea de contexto va solo en la copia para DBeaver
    assert "sp_set_session_context" not in sql


def test_columnas_nuevas_con_default_y_check():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    assert (
        "RequiereAprobacion bit NOT NULL "
        "CONSTRAINT DF_TiposAsiento_RequiereAprobacion DEFAULT (0)" in sql
    )
    assert "Modulo varchar(30) NULL" in sql
    assert "ALTER COLUMN Modulo varchar(30) NOT NULL" in sql
    assert (
        "CONSTRAINT CK_TiposAsiento_Modulo CHECK (Modulo IN "
        "(''Caja'', ''ATM'', ''Creditos'', ''Cuentas'', ''Contabilidad''))" in sql
    )


def test_lo_que_usa_las_columnas_nuevas_va_con_sp_executesql():
    sql = _leer(_COOPERATIVA, ".up.sql")
    dinamico = sql.split("EXEC sys.sp_executesql N'", 1)[1]

    # Fuera del texto dinámico, las columnas nuevas solo aparecen en el ADD y en la
    # guarda de forma (sys.columns): un UPDATE estático no compilaría
    estatico = sql.split("EXEC sys.sp_executesql N'", 1)[0]
    assert "UPDATE" not in estatico.split("BEGIN TRANSACTION", 1)[1]
    assert "SET RequiereAprobacion = EsManual" in dinamico
    assert "SET t.Modulo = m.Modulo" in dinamico


def test_la_semilla_cubre_los_38_tipos_de_dev_sin_repetir():
    mapa = _mapa()
    codigos = [codigo for codigo, _ in mapa]

    assert len(codigos) == 38
    assert len(set(codigos)) == 38
    assert {modulo for _, modulo in mapa} == set(_MODULOS)
    for modulo, cantidad in _POR_MODULO.items():
        assert sum(1 for _, m in mapa if m == modulo) == cantidad
    assert set(_MANUALES) <= set(codigos)
    # DEV_CAJA es una familia de plantillas, no un tipo de asiento
    assert "DEV_CAJA" not in codigos


def test_falla_si_queda_un_tipo_sin_modulo_antes_del_not_null():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    lanza = sql.index("WHERE Modulo IS NULL) THROW 57373")
    assert sql.index("SET t.Modulo = m.Modulo") < lanza
    assert lanza < sql.index("ALTER COLUMN Modulo varchar(30) NOT NULL")
    assert "WHERE RequiereAprobacion <> EsManual) THROW 57373" in sql


def test_repetible_comprueba_la_forma_si_las_columnas_ya_existen():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    guarda = sql.index("COL_LENGTH('Contabilidad.TiposAsiento', 'RequiereAprobacion')")
    assert guarda < sql.index("RETURN;") < sql.index("BEGIN TRANSACTION")
    for objeto in ("DF_TiposAsiento_RequiereAprobacion", "CK_TiposAsiento_Modulo"):
        assert objeto in sql[guarda : sql.index("RETURN;")]


def test_cooperativa_la_reversion_quita_check_default_y_columnas():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".down.sql"))

    orden = [
        "DROP CONSTRAINT CK_TiposAsiento_Modulo",
        "DROP CONSTRAINT DF_TiposAsiento_RequiereAprobacion",
        "DROP COLUMN Modulo",
        "DROP COLUMN RequiereAprobacion",
    ]
    posiciones = [sql.index(paso) for paso in orden]
    assert posiciones == sorted(posiciones)


# ---------------------------------------------------------------------------
# Seguridad: eventos de auditoría
# ---------------------------------------------------------------------------


def test_seguridad_tiene_up_y_down_con_nombre_valido():
    assert NOMBRE.fullmatch(_SEGURIDAD.name + ".up.sql")
    assert _SEGURIDAD.with_name(_SEGURIDAD.name + ".down.sql").exists()


@pytest.mark.parametrize("sufijo", [".up.sql", ".down.sql"])
def test_seguridad_exige_la_base_y_una_sola_transaccion(sufijo):
    sql = _leer(_SEGURIDAD, sufijo)

    assert sql.index("SESSION_CONTEXT(N'migration_database')") < sql.index(
        "BEGIN TRANSACTION"
    )
    assert "SET XACT_ABORT ON" in sql
    assert sql.rstrip().endswith("COMMIT TRANSACTION;")
    assert len(lotes(sql)) == 1
    assert "sp_set_session_context" not in sql
    for evento in _EVENTOS:
        assert f"'{evento}'" in sql


def test_los_tres_eventos_van_en_la_transaccion_de_la_operacion():
    sql = _sin_espacios(_leer(_SEGURIDAD, ".up.sql"))

    assert "MERGE Auditoria.TipoEvento WITH (HOLDLOCK) AS d" in sql
    for evento in _EVENTOS:
        assert f"('{evento}', 'contabilidad', 'Sensible', CAST(1 AS bit))" in sql
    # Comprueba la definición final, también si los eventos ya existían
    assert "AND EnTransaccion = 1 AND Estado = 'A' ) <> 3 THROW 57373" in sql


def test_seguridad_la_reversion_conserva_la_bitacora():
    sql = _sin_espacios(_leer(_SEGURIDAD, ".down.sql"))

    assert sql.index("Auditoria.vw_Bitacora") < sql.index(
        "DELETE FROM Auditoria.TipoEvento"
    )
