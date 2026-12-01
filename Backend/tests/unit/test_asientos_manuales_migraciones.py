"""Migraciones de E4-04 (#383): asientos manuales.

Sin base de datos: se revisa el texto de los guiones (guarda de base destino, objetos
idempotentes y reversión que conserva el histórico). La ejecución real se prueba en la
base de desarrollo.
"""

import re
from pathlib import Path

from app.core.migraciones.archivos import NOMBRE, lotes

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_COOPERATIVA = (
    _MIGRACIONES / "cooperativa" / "202611302000_contabilidad_asientos_manuales"
)


def _leer(base: Path, sufijo: str) -> str:
    return base.with_name(base.name + sufijo).read_text(encoding="utf-8")


def _sin_espacios(sql: str) -> str:
    return re.sub(r"\s+", " ", sql)


# ---------------------------------------------------------------------------
# Cooperativa: tipo manual, líneas del borrador, anulación y secuencia
# ---------------------------------------------------------------------------


def test_cooperativa_tiene_up_y_down_con_nombre_valido():
    assert NOMBRE.fullmatch(_COOPERATIVA.name + ".up.sql")
    assert _COOPERATIVA.with_name(_COOPERATIVA.name + ".down.sql").exists()


def test_cooperativa_exige_la_base_destino_y_una_sola_transaccion():
    for sufijo in (".up.sql", ".down.sql"):
        sql = _leer(_COOPERATIVA, sufijo)
        guarda = sql.index("SESSION_CONTEXT(N'migration_database')")
        assert guarda < sql.index("BEGIN TRANSACTION")
        assert "SET XACT_ABORT ON" in sql
        assert sql.rstrip().endswith("COMMIT TRANSACTION;")
        assert len(lotes(sql)) == 1  # sin GO: todo o nada


def test_cooperativa_crea_objetos_solo_si_faltan():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    assert (
        "IF OBJECT_ID(N'Contabilidad.SeqBorradorAsiento', N'SO') IS NULL "
        "CREATE SEQUENCE Contabilidad.SeqBorradorAsiento AS bigint" in sql
    )
    for tabla in ("AsientoManualLinea", "AsientoManualAnulacion"):
        assert (
            f"IF OBJECT_ID(N'Contabilidad.{tabla}', N'U') IS NULL "
            f"CREATE TABLE Contabilidad.{tabla}" in sql
        )
    assert (
        "IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WITH (UPDLOCK, HOLDLOCK) "
        "WHERE Codigo = 'ASIENTO_MANUAL')" in sql
    )


def test_cooperativa_tipo_manual_no_se_sobrescribe():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    assert "VALUES ('ASIENTO_MANUAL', N'Asiento manual'" in sql
    assert ", 1, 'A');" in sql  # EsManual = 1, activo
    # Si ya existía con EsManual = 0, la migración se detiene en vez de cambiarlo
    assert "WHERE Codigo = 'ASIENTO_MANUAL' AND EsManual = 1) THROW 57840" in sql


def test_cooperativa_reglas_de_las_lineas():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    assert "REFERENCES Contabilidad.AsientoContable (IdAsientoContable)" in sql
    assert "REFERENCES Contabilidad.CuentasContables (IdCuentaContable)" in sql
    assert "CHECK (TipoMovimiento IN ('DEBITO', 'CREDITO'))" in sql
    assert "Monto decimal(18, 2) NOT NULL" in sql
    assert "CHECK (Monto > 0)" in sql
    assert "UNIQUE (IdAsientoContable, Orden)" in sql
    # Sin CHECK de cuadre: el borrador puede guardarse sin cuadrar
    assert "SUM(" not in sql


def test_cooperativa_numero_provisional_cabe_en_la_columna():
    # 'B' + bigint (19 dígitos como máximo) = 20 = AsientoContable.NumeroAsiento
    assert len("B" + str(2**63 - 1)) == 20
    assert "AS bigint" in _leer(_COOPERATIVA, ".up.sql")


def test_cooperativa_down_conserva_el_historico():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".down.sql"))

    linea = sql.index("FROM Contabilidad.AsientoManualLinea WITH (UPDLOCK, HOLDLOCK)")
    anulacion = sql.index(
        "FROM Contabilidad.AsientoManualAnulacion WITH (UPDLOCK, HOLDLOCK)"
    )
    asientos = sql.index("WHERE IdTipoAsiento = @tipo")
    borrado = sql.index("DROP TABLE IF EXISTS Contabilidad.AsientoManualAnulacion")
    assert max(linea, anulacion, asientos) < borrado
    assert "DROP SEQUENCE IF EXISTS Contabilidad.SeqBorradorAsiento" in sql
    # Solo borra el tipo que creó (propiedad extendida), no uno que ya existía
    assert "name = N'E404_TipoAsientoManual'" in sql
    assert "WHERE IdTipoAsiento = @tipo AND Codigo = 'ASIENTO_MANUAL'" in sql
