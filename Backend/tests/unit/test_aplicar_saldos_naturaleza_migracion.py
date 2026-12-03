"""#628 · Migración de usp_E401_AplicarSaldos con el signo de cada cuenta.

Sin base de datos: se revisa el texto (guarda de base destino, un solo lote, CREATE OR
ALTER, 56107) y que la reversión devuelva exactamente la versión de
20261117_e401_versiones.sql. El comportamiento se prueba en
tests/integration/test_aplicar_saldos_naturaleza_sql.py.
"""

import re
from pathlib import Path

import pytest

from app.core.migraciones.archivos import NOMBRE, lotes

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
_BASE = (
    _MIGRACIONES / "cooperativa" / "202612031320_contabilidad_aplicar_saldos_naturaleza"
)
_ORIGINAL = _MIGRACIONES / "20261117_e401_versiones.sql"
_PROCEDIMIENTO = "CREATE OR ALTER PROCEDURE Contabilidad.usp_E401_AplicarSaldos"


def _leer(sufijo: str) -> str:
    return _BASE.with_name(_BASE.name + sufijo).read_text(encoding="utf-8")


def _sin_espacios(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def _procedimiento(sql: str) -> str:
    """El texto del procedimiento que crea la migración, sin el escape de sp_executesql."""
    cuerpo = sql.split("EXEC sys.sp_executesql N'", 1)[1].split("END;';", 1)[0]
    return cuerpo.replace("''", "'") + "END;"


def _crudo(procedimiento: str) -> str:
    return procedimiento.split("crudo AS (", 1)[1].split("),", 1)[0]


def test_tiene_up_y_down_con_nombre_valido():
    assert NOMBRE.fullmatch(_BASE.name + ".up.sql")
    assert _BASE.with_name(_BASE.name + ".down.sql").exists()


@pytest.mark.parametrize("sufijo", [".up.sql", ".down.sql"])
def test_exige_la_base_destino_y_una_sola_transaccion(sufijo):
    sql = _leer(sufijo)

    guarda = sql.index("SESSION_CONTEXT(N'migration_database')")
    assert guarda < sql.index("BEGIN TRANSACTION")
    assert "SET XACT_ABORT ON" in sql
    assert "THROW 57896," in sql
    assert sql.rstrip().endswith("COMMIT TRANSACTION;")
    assert len(lotes(sql)) == 1  # sin GO: todo o nada
    assert sql.count("CREATE OR ALTER PROCEDURE") == 1
    assert _procedimiento(sql).startswith(_PROCEDIMIENTO + " @IdAsiento int AS")


def test_el_neto_sube_sin_signo_y_cada_cuenta_aplica_su_naturaleza():
    procedimiento = _sin_espacios(_procedimiento(_leer(".up.sql")))

    # El neto de cada cuenta del asiento no mira la naturaleza
    crudo = _crudo(procedimiento)
    assert "Naturaleza" not in crudo
    assert (
        "SUM(CASE WHEN m.TipoMovimiento='DEBITO' THEN m.Monto ELSE -m.Monto END)"
        in crudo
    )
    # Y el signo se pone en cada cuenta del árbol, con la suya
    assert (
        "CASE c.Naturaleza WHEN 'DEUDORA' THEN SUM(a.Neto) "
        "WHEN 'ACREEDORA' THEN -SUM(a.Neto) END" in procedimiento
    )
    assert "ON c.IdCuentaContable=a.IdCuentaContable" in procedimiento
    assert "GROUP BY a.IdCuentaContable,c.Naturaleza" in procedimiento
    # Ningún SUM recibe un NULL: el aviso 8153 llegaría al cliente antes que el 56107
    assert not re.search(r"SUM\(CASE c\.Naturaleza", procedimiento)


def test_detiene_una_naturaleza_desconocida_antes_de_tocar_saldos():
    procedimiento = _procedimiento(_leer(".up.sql"))

    lanza = procedimiento.index("THROW 56107")
    assert procedimiento.index("WHERE Monto IS NULL") < lanza
    assert lanza < procedimiento.index("UPDATE Contabilidad.CuentasContables")


def test_conserva_firma_transaccion_y_orden_de_bloqueos():
    procedimiento = _sin_espacios(_procedimiento(_leer(".up.sql")))

    assert "IF @@TRANCOUNT=0 THROW 56105" in procedimiento
    assert "SELECT IdCuenta,Monto FROM @Deltas ORDER BY IdCuenta" in procedimiento
    assert "SET Saldo=Saldo+@Monto" in procedimiento


def test_la_reversion_devuelve_la_version_de_e401():
    original = next(
        lote
        for lote in lotes(_ORIGINAL.read_text(encoding="utf-8"))
        if lote.startswith(_PROCEDIMIENTO)
    )

    assert _sin_espacios(_procedimiento(_leer(".down.sql"))) == _sin_espacios(original)
    assert "56107" not in _procedimiento(_leer(".down.sql"))
