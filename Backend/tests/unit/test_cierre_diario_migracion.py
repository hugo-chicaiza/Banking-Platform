"""Migración de E4-06 (#384), PR 1: estado del día contable.

Sin base de datos: se revisa el texto del guion (guarda de base destino, tabla
CierreDiario, trigger de día cerrado y fn_FechaModificable). La ejecución real se
prueba en la base de desarrollo.
"""

import re
from pathlib import Path

import pytest

from app.core.migraciones.archivos import NOMBRE, descubrir, lotes

_CARPETA = Path(__file__).resolve().parents[2] / "migrations" / "cooperativa"
_BASE = _CARPETA / "202611302100_contabilidad_cierre_diario"


def _leer(sufijo: str) -> str:
    return _BASE.with_name(_BASE.name + sufijo).read_text(encoding="utf-8")


def _plano(sql: str) -> str:
    return re.sub(r"\s+", " ", sql)


_UP = _plano(_leer(".up.sql"))
_DOWN = _plano(_leer(".down.sql"))


_TABLA_VARIABLE = re.compile(
    r"DECLARE\s+@\w+\s+table\s*\((.*?)\);", re.IGNORECASE | re.DOTALL
)
_TEXTO = re.compile(r"^\w+\s+n?(?:var)?char\b", re.IGNORECASE)


def _columnas_de_texto(sql: str) -> list[str]:
    """Columnas char/varchar/nchar/nvarchar de las tablas variables del guion."""
    columnas = []
    for cuerpo in _TABLA_VARIABLE.findall(sql):
        for columna in cuerpo.split(","):
            columna = " ".join(columna.split())
            if _TEXTO.match(columna):
                columnas.append(columna)
    return columnas


def _bloque(inicio: str, fin: str) -> str:
    return _UP[_UP.index(inicio) : _UP.index(fin, _UP.index(inicio))]


_TRIGGER = _bloque("CREATE OR ALTER TRIGGER", "END;'")
_FUNCION = _bloque("CREATE OR ALTER FUNCTION", "FROM resultado AS r;")


# ---------------------------------------------------------------------------
# Archivo
# ---------------------------------------------------------------------------


def test_nombre_y_reversion():
    assert NOMBRE.fullmatch(_BASE.name + ".up.sql")
    assert _BASE.with_name(_BASE.name + ".down.sql").exists()
    # El sello no choca con ninguna otra migración de la carpeta
    assert _BASE.name + ".up.sql" in {m.archivo for m in descubrir(_CARPETA)}


@pytest.mark.parametrize("sufijo", [".up.sql", ".down.sql"])
def test_guarda_de_base_y_una_sola_transaccion(sufijo):
    sql = _leer(sufijo)

    guarda = sql.index("SESSION_CONTEXT(N'migration_database')")
    assert guarda < sql.index("BEGIN TRANSACTION")
    assert "SET XACT_ABORT ON" in sql
    assert sql.rstrip().endswith("COMMIT TRANSACTION;")
    # Sin GO: el trigger y la función van con sp_executesql dentro del mismo lote
    assert len(lotes(sql)) == 1


def test_verifica_las_tablas_base_antes_de_tocar_nada():
    previo = _UP[: _UP.index("BEGIN TRANSACTION")]

    for objeto in (
        "Contabilidad.FechaContable",
        "Contabilidad.PeriodoContable",
        "Contabilidad.AsientoContable",
        "Contabilidad.fn_IdFechaContable",
    ):
        assert objeto in previo


# ---------------------------------------------------------------------------
# Contabilidad.CierreDiario
# ---------------------------------------------------------------------------


def test_tabla_solo_si_falta_con_pk_y_fk_al_dia():
    assert (
        "IF OBJECT_ID(N'Contabilidad.CierreDiario', N'U') IS NULL "
        "CREATE TABLE Contabilidad.CierreDiario" in _UP
    )
    assert "IdFechaContable int NOT NULL CONSTRAINT PK_CierreDiario PRIMARY KEY" in _UP
    assert "REFERENCES Contabilidad.FechaContable (IdFechaContable)" in _UP


def test_estados_y_quien_inicia_y_cierra():
    assert "CHECK (Estado IN ('EN_CIERRE', 'CERRADO'))" in _UP
    assert "FechaInicio datetime2(7) NOT NULL" in _UP
    assert "IniciadoPor int NOT NULL" in _UP
    assert "FechaCierre datetime2(7) NULL" in _UP
    assert "CerradoPor int NULL" in _UP
    # CERRADO exige fecha y responsable; EN_CIERRE no los tiene todavía
    assert (
        "(Estado = 'EN_CIERRE' AND FechaCierre IS NULL AND CerradoPor IS NULL) "
        "OR (Estado = 'CERRADO' AND FechaCierre IS NOT NULL AND CerradoPor IS NOT NULL)"
        in _UP
    )


@pytest.mark.parametrize(
    "columna",
    [
        "NumeroAsientos int NULL",
        "TotalDebitos decimal(18, 2) NULL",
        "TotalCreditos decimal(18, 2) NULL",
        "EfectivoBoveda decimal(18, 2) NULL",
        "FisicoBoveda decimal(18, 2) NULL",
        "EfectivoVentanilla decimal(18, 2) NULL",
        "FisicoVentanilla decimal(18, 2) NULL",
        "EfectivoATM decimal(18, 2) NULL",
        "FisicoATM decimal(18, 2) NULL",
        "Observacion varchar(300) NULL",
    ],
)
def test_totales_del_issue_nullable(columna):
    # Los llena el proceso de cierre (PR 2) sin otra migración
    assert columna in _UP


def test_totales_cuadran_si_existen():
    assert (
        "TotalDebitos IS NULL OR TotalCreditos IS NULL OR TotalDebitos = TotalCreditos"
        in _UP
    )


# ---------------------------------------------------------------------------
# trg_AsientoContable_DiaCerrado
# ---------------------------------------------------------------------------


def test_trigger_en_insert_update_y_delete():
    assert (
        "CREATE OR ALTER TRIGGER Contabilidad.trg_AsientoContable_DiaCerrado "
        "ON Contabilidad.AsientoContable AFTER INSERT, UPDATE, DELETE" in _TRIGGER
    )
    assert "FROM inserted AS i" in _TRIGGER
    assert "FROM deleted AS d" in _TRIGGER


def test_trigger_lee_el_estado_del_dia_con_holdlock():
    assert (
        "JOIN Contabilidad.CierreDiario AS c WITH (HOLDLOCK) "
        "ON c.IdFechaContable = dias.IdFechaContable" in _TRIGGER
    )


def test_trigger_rechaza_cerrado_y_en_cierre_salvo_origen_cierre():
    assert (
        "WHERE c.Estado = ''CERRADO'' "
        "OR (c.Estado = ''EN_CIERRE'' AND dias.Origen <> ''CIERRE'')" in _TRIGGER
    )
    assert "THROW 56110," in _TRIGGER


def test_trigger_permite_siempre_el_paso_a_reversado():
    # Igual que trg_AsientoContable_PeriodoAC01: en las dos mitades (inserted y deleted)
    excepcion = "OR d.Estado <> ''CONTABILIZADO'' OR i.Estado <> ''REVERSADO''"
    assert _TRIGGER.count(excepcion) == 2
    assert "WHERE d.IdAsientoContable IS NULL" in _TRIGGER  # INSERT
    assert "WHERE i.IdAsientoContable IS NULL" in _TRIGGER  # DELETE


def test_codigo_56110_solo_lo_lanza_esta_migracion():
    from app.core.api.errors import _DB_ERRORES

    raiz = Path(__file__).resolve().parents[2]
    lanzan = [
        archivo.name
        for patron in ("migrations/**/*.sql", "migrations/*.tsql")
        for archivo in raiz.glob(patron)
        if re.search(r"THROW\s+56110,", archivo.read_text(encoding="utf-8"))
    ]
    assert lanzan == ["202611302100_contabilidad_cierre_diario.up.sql"]
    # Y el backend lo traduce (409 DIA_CERRADO)
    assert _DB_ERRORES[56110][:2] == (409, "DIA_CERRADO")


# ---------------------------------------------------------------------------
# fn_FechaModificable
# ---------------------------------------------------------------------------


def test_funcion_inline_con_su_firma():
    assert (
        "CREATE OR ALTER FUNCTION Contabilidad.fn_FechaModificable (@Fecha date) "
        "RETURNS TABLE AS" in _FUNCION
    )
    assert "AS Modificable" in _UP and "CAST(r.Motivo AS varchar(30)) AS Motivo" in _UP
    assert "WHEN r.Motivo IS NULL THEN 1 ELSE 0" in _UP


def test_motivos_en_el_orden_pedido():
    motivos = [
        "FECHA_NO_ENCONTRADA",
        "FECHA_EN_CURSO",
        "DIA_CERRADO",
        "PERIODO_CERRADO",
        "FECHA_CON_MOVIMIENTOS",
    ]
    posiciones = [_FUNCION.index(f"''{m}''") for m in motivos]
    assert posiciones == sorted(posiciones)


def test_fecha_en_curso_usa_la_fecha_contable_vigente_de_ecuador():
    assert "Contabilidad.fn_IdFechaContable(" in _FUNCION
    assert "SYSDATETIMEOFFSET() AT TIME ZONE ''SA Pacific Standard Time''" in _FUNCION
    assert "WHERE @Fecha > v.Fecha" in _FUNCION


def test_dia_cerrado_y_periodo_cerrado():
    assert (
        "JOIN Contabilidad.CierreDiario AS c ON c.IdFechaContable = d.IdFechaContable"
        in _FUNCION
    )
    assert (
        "JOIN Contabilidad.PeriodoContable AS p ON p.Anio = d.Anio AND p.Mes = d.Mes "
        "WHERE p.Estado = ''CERRADO''" in _FUNCION
    )


@pytest.mark.parametrize(
    "tabla",
    [
        "Contabilidad.AsientoContable",
        "Boveda.MovimientoBoveda",
        "Caja.SolicitudDotacion",
        "Caja.CuadreCaja",
        "Transacciones.Transaccion",
        "Cuentas.MovimientoTransaccion",
        "Credito.CreditoSolicitud",
    ],
)
def test_movimientos_cubre_cada_referencia_al_dia(tabla):
    assert f"(N'{tabla}')" in _UP


def test_tablas_variables_declaran_su_intercalacion():
    # Error 468 en seguridad/202611302010: una tabla variable no debe depender de la
    # intercalación de tempdb. Toda columna de texto declara la suya.
    columnas = _columnas_de_texto(_leer(".up.sql"))

    assert columnas == [
        "Tabla nvarchar(128) COLLATE SQL_Latin1_General_CP1_CI_AS PRIMARY KEY"
    ]
    # Sin tablas temporales (#tabla): tomarían la intercalación de tempdb
    assert not re.search(r"(TABLE|INTO|FROM|JOIN)\s+#", _UP, re.IGNORECASE)


def test_movimientos_solo_con_tablas_que_existen():
    assert "WHERE OBJECT_ID(r.Tabla, N'U') IS NOT NULL" in _UP
    assert "AND COL_LENGTH(r.Tabla, N'IdFechaContable') IS NOT NULL" in _UP
    assert "r.IdFechaContable = d.IdFechaContable" in _UP
    assert "WITHIN GROUP (ORDER BY r.Tabla)" in _UP
    assert "SELECT 1 FROM dia AS d WHERE 1 = 0' + @movimientos + N'" in _UP


# ---------------------------------------------------------------------------
# Reversión
# ---------------------------------------------------------------------------


def test_down_conserva_el_historico_y_borra_en_orden():
    historico = _DOWN.index("FROM Contabilidad.CierreDiario WITH (UPDLOCK, HOLDLOCK)")
    trigger = _DOWN.index(
        "DROP TRIGGER IF EXISTS Contabilidad.trg_AsientoContable_DiaCerrado"
    )
    funcion = _DOWN.index("DROP FUNCTION IF EXISTS Contabilidad.fn_FechaModificable")
    tabla = _DOWN.index("DROP TABLE IF EXISTS Contabilidad.CierreDiario")
    assert historico < trigger < funcion < tabla
