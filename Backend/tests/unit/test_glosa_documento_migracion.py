"""Migración 202612150900 (#456): glosa por línea y documento de soporte.

Sin base de datos: se revisa el texto. La ejecución real se prueba en dev.
"""

from pathlib import Path

from app.core.migraciones.archivos import NOMBRE, lotes

_BASE = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612150900_contabilidad_glosa_documento"
)
_SUBE = _BASE.with_name(_BASE.name + ".up.sql")
_BAJA = _BASE.with_name(_BASE.name + ".down.sql")


def test_nombre_un_solo_lote_y_guarda_de_base():
    assert NOMBRE.match(_SUBE.name)
    for ruta in (_SUBE, _BAJA):
        sql = ruta.read_text(encoding="utf-8")
        assert len(list(lotes(sql))) == 1
        guarda = sql.index("SESSION_CONTEXT(N'migration_database')")
        assert guarda < sql.index("BEGIN TRANSACTION") < sql.index("COMMIT")


def test_las_columnas_admiten_null_y_se_crean_una_vez():
    sql = _SUBE.read_text(encoding="utf-8")

    for tabla in ("AsientoManualLinea", "MovimientosContables"):
        assert f"IF COL_LENGTH('Contabilidad.{tabla}', 'Glosa') IS NULL" in sql
        assert f"ALTER TABLE Contabilidad.{tabla} ADD Glosa nvarchar(200) NULL" in sql
    assert "IF OBJECT_ID(N'Contabilidad.AsientoDocumentoSoporte', N'U') IS NULL" in sql


def test_la_reversion_quita_lo_que_agrega():
    sql = _BAJA.read_text(encoding="utf-8")

    assert "DROP TABLE IF EXISTS Contabilidad.AsientoDocumentoSoporte" in sql
    for tabla in ("AsientoManualLinea", "MovimientosContables"):
        assert f"ALTER TABLE Contabilidad.{tabla} DROP COLUMN Glosa" in sql
