"""Migraciones de E4-07 (#385): cierre mensual.

Sin base de datos: se revisa el texto de los guiones (guarda de base destino, un solo
lote, idempotencia y reversión). Las definiciones de usp_CerrarPeriodo y del trigger
que crea la migración son las mismas que corre la prueba de QA en SQL Server
(tests/sql/e407_*.sql, workflow e6-concurrencia-sql).
"""

import re
from pathlib import Path

import pytest

from app.core.migraciones.archivos import NOMBRE, lotes

_BACKEND = Path(__file__).resolve().parents[2]
_MIGRACIONES = _BACKEND / "migrations"
_COOPERATIVA = _MIGRACIONES / "cooperativa" / "202612031200_contabilidad_cierre_mensual"
_SEGURIDAD = _MIGRACIONES / "seguridad" / "202612031210_contabilidad_cierre_mensual"
_FIXTURES = _BACKEND / "tests" / "sql"
_EVENTOS = (
    "CON_CIERRE_MENSUAL",
    "CON_CIERRE_MENSUAL_BLOQUEADO",
    "CON_CIERRE_MENSUAL_SOLICITADO",
)


def _leer(base: Path, sufijo: str) -> str:
    return base.with_name(base.name + sufijo).read_text(encoding="utf-8")


def _sin_espacios(sql: str) -> str:
    return re.sub(r"\s+", " ", sql)


def _normalizar(sql: str) -> str:
    return sql.replace("\r\n", "\n").strip()


_LITERAL = re.compile(r"EXEC sys\.sp_executesql N'((?:[^']|'')*)';")


def _definiciones(sql: str) -> list[str]:
    """Los textos que la migración pasa a sp_executesql, sin las comillas dobladas."""
    return [_normalizar(m.replace("''", "'")) for m in _LITERAL.findall(sql)]


_TABLA_VARIABLE = re.compile(
    r"DECLARE\s+@\w+\s+table\s*\((.*?)\);", re.IGNORECASE | re.DOTALL
)
_TEXTO = re.compile(r"^\w+\s+n?(?:var)?char\b", re.IGNORECASE)


def _columnas_de_texto(sql: str) -> list[str]:
    columnas = []
    for cuerpo in _TABLA_VARIABLE.findall(sql):
        for columna in cuerpo.split(","):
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
    assert "THROW 57890" in sql
    assert sql.rstrip().endswith("COMMIT TRANSACTION;")
    assert len(lotes(sql)) == 1  # sin GO: todo o nada


# ---------------------------------------------------------------------------
# CooperativaDB: procedimiento y trigger
# ---------------------------------------------------------------------------


def test_cooperativa_crea_lo_mismo_que_prueba_qa():
    procedimiento, trigger = _definiciones(_leer(_COOPERATIVA, ".up.sql"))

    fixture_usp = (_FIXTURES / "e407_usp_CerrarPeriodo.sql").read_text("utf-8")
    fixture_trg = (_FIXTURES / "e407_trg_PeriodoContable_Cierre.sql").read_text("utf-8")
    assert procedimiento == _normalizar(fixture_usp)
    assert trigger == _normalizar(fixture_trg)


def test_cooperativa_procedimiento_verifica_dias_y_asientos():
    procedimiento, _ = _definiciones(_leer(_COOPERATIVA, ".up.sql"))
    sql = _sin_espacios(procedimiento)

    assert sql.startswith(
        "CREATE OR ALTER PROCEDURE Contabilidad.usp_CerrarPeriodo "
        "@Anio smallint, @Mes tinyint, @CerradoPor int"
    )
    for numero in (51501, 51502, 51503, 51504, 51505, 51506):
        assert f"THROW {numero}," in sql
    assert "WITH (UPDLOCK, HOLDLOCK)" in sql
    assert "Contabilidad.CierreDiario" in sql
    assert "c.Estado = 'CERRADO'" in sql
    assert "('BORRADOR', 'PENDIENTE_APROBACION')" in sql
    # Las verificaciones van antes del UPDATE
    assert sql.index("THROW 51506") < sql.index("UPDATE Contabilidad.PeriodoContable")


def test_cooperativa_trigger_agrega_56013_y_conserva_56001_56002():
    _, trigger = _definiciones(_leer(_COOPERATIVA, ".up.sql"))

    assert trigger.startswith(
        "CREATE OR ALTER TRIGGER Contabilidad.trg_PeriodoContable_Cierre"
    )
    for numero in (56001, 56002, 56013):
        assert f"THROW {numero}," in trigger
    assert "AFTER UPDATE, DELETE" in trigger


def test_cooperativa_down_restaura_la_version_anterior():
    procedimiento, trigger = _definiciones(_leer(_COOPERATIVA, ".down.sql"))

    assert procedimiento.startswith(
        "CREATE OR ALTER PROCEDURE Contabilidad.usp_CerrarPeriodo"
    )
    assert trigger.startswith(
        "CREATE OR ALTER TRIGGER Contabilidad.trg_PeriodoContable_Cierre"
    )
    for nuevo in ("THROW 51505", "THROW 51506", "CierreDiario"):
        assert nuevo not in procedimiento
    assert "THROW 56013" not in trigger
    assert "THROW 56001" in trigger


def test_cooperativa_exige_los_objetos_de_los_que_depende():
    sql = _sin_espacios(_leer(_COOPERATIVA, ".up.sql"))

    for objeto, tipo in (
        ("Contabilidad.PeriodoContable", "U"),
        ("Contabilidad.FechaContable", "U"),
        ("Contabilidad.CierreDiario", "U"),
        ("Contabilidad.usp_CerrarPeriodo", "P"),
        ("Contabilidad.trg_PeriodoContable_Cierre", "TR"),
    ):
        assert f"OBJECT_ID(N'{objeto}', N'{tipo}') IS NULL" in sql


# ---------------------------------------------------------------------------
# SeguridadDB: operación de E0-08 y eventos
# ---------------------------------------------------------------------------


def test_seguridad_registra_la_operacion_idempotente():
    sql = _sin_espacios(_leer(_SEGURIDAD, ".up.sql"))

    assert "('CON-CIERRE-MENSUAL', N'Cerrar mes contable')" in sql
    assert (
        "'Contabilidad', 'cooperativa', N'[\"ADMIN\",\"CONTADOR\",\"SUPERVISOR\"]'"
        in sql
    )
    assert "'con-plantilla-aprobar', 1, 'A'" in sql
    assert "WHERE NOT EXISTS" in sql
    assert "existe con otra definicion" in sql


def test_seguridad_roles_iguales_a_los_del_codigo():
    from app.modules.contabilidad import cierre_mensual

    sql = _leer(_SEGURIDAD, ".up.sql")
    roles = re.search(r"N'\[(.*?)\]'", sql)
    assert roles is not None
    assert {r.strip('"') for r in roles.group(1).split(",")} == cierre_mensual.ROLES
    assert f"'{cierre_mensual.PERMISO_APROBACION}'" in sql


def test_seguridad_registra_los_eventos():
    sql = _leer(_SEGURIDAD, ".up.sql")

    assert "('CON_CIERRE_MENSUAL', 'contabilidad', 'Sensible', 1)" in sql
    assert "('CON_CIERRE_MENSUAL_BLOQUEADO', 'contabilidad', 'Sensible', 0)" in sql
    assert "('CON_CIERRE_MENSUAL_SOLICITADO', 'contabilidad', 'Sensible', 0)" in sql
    assert "EXCEPT" in sql


@pytest.mark.parametrize("sufijo", [".up.sql", ".down.sql"])
def test_seguridad_tablas_variables_con_intercalacion(sufijo):
    columnas = _columnas_de_texto(_leer(_SEGURIDAD, sufijo))

    assert columnas
    for columna in columnas:
        assert "COLLATE" in columna, columna
    sql = _leer(_SEGURIDAD, sufijo)
    if "CodigoTransaccion varchar" in sql:
        assert "CodigoTransaccion varchar(20) COLLATE Latin1_General_100_BIN2" in sql


def test_seguridad_down_conserva_el_historial():
    sql = _sin_espacios(_leer(_SEGURIDAD, ".down.sql"))

    assert "Seguridad.SolicitudAprobacion" in sql
    assert "Auditoria.vw_Bitacora" in sql
    assert sql.index("THROW 57890, 'Existen solicitudes") < sql.index("DELETE FROM")
    for evento in _EVENTOS:
        assert f"'{evento}'" in sql
