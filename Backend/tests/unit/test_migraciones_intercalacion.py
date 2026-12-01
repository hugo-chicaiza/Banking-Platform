"""Intercalación de las tablas variables y temporales en las migraciones nuevas.

En dev, seguridad/202611302010 falló con el error 468: una tabla variable toma la
intercalación por defecto y se comparó con TransaccionesInterfaz.CodigoTransaccion,
que es Latin1_General_100_BIN2. Desde entonces, toda columna de texto de una tabla
variable o temporal declara su intercalación (COLLATE) con la de la columna real.

Solo se revisan las migraciones posteriores a la última aplicada a mano en dev
(2026-12-01). Las aplicadas no se editan: cambiar su texto cambia su suma SHA-256 y el
ejecutor la rechaza como alterada.
"""

import re
from pathlib import Path

import pytest

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"

# Última migración aplicada a mano en dev el 2026-12-01 (docs/E0-pendientes.md).
# cooperativa/202611302100_contabilidad_cierre_diario queda fuera: ya está aplicada y
# su @Referencias.Tabla no lleva COLLATE, pero solo pasa por OBJECT_ID, COL_LENGTH,
# PARSENAME y QUOTENAME; no se compara con ninguna columna real.
_APLICADAS_HASTA = "202611302100"

_TABLA = re.compile(
    r"(?:DECLARE\s+@\w+\s+TABLE|CREATE\s+TABLE\s+#+\w+)\s*\((.*?)\)\s*;",
    re.IGNORECASE | re.DOTALL,
)
_TEXTO = re.compile(r"^\w+\s+n?(?:var)?char\b", re.IGNORECASE)
_COLLATE = re.compile(r"\bCOLLATE\b", re.IGNORECASE)


def _columnas_sin_intercalacion(sql: str) -> list[str]:
    """Columnas char/varchar/nchar/nvarchar de tablas variables o temporales sin COLLATE."""
    faltan = []
    for cuerpo in _TABLA.findall(sql):
        # Comas dentro de paréntesis (decimal(18, 2)) no separan columnas
        for columna in re.split(r",(?![^()]*\))", cuerpo):
            columna = " ".join(columna.split())
            if _TEXTO.match(columna) and not _COLLATE.search(columna):
                faltan.append(columna)
    return faltan


def _nuevas() -> list[Path]:
    return sorted(
        ruta
        for ruta in _MIGRACIONES.glob("*/*.up.sql")
        if ruta.name[:12] > _APLICADAS_HASTA
    )


@pytest.mark.parametrize("ruta", _nuevas(), ids=lambda r: f"{r.parent.name}/{r.name}")
def test_migraciones_nuevas_declaran_la_intercalacion(ruta):
    assert _columnas_sin_intercalacion(ruta.read_text(encoding="utf-8")) == []


def test_detecta_columnas_de_texto_sin_intercalacion():
    sql = """
        DECLARE @Operaciones table (
            Codigo varchar(20) COLLATE Latin1_General_100_BIN2 PRIMARY KEY,
            Nombre nvarchar(100),
            Monto decimal(18, 2),
            Activa bit
        );
        CREATE TABLE #Eventos (Codigo char(3), Modulo varchar(30) COLLATE DATABASE_DEFAULT);
    """

    assert _columnas_sin_intercalacion(sql) == [
        "Nombre nvarchar(100)",
        "Codigo char(3)",
    ]


def test_la_migracion_del_cierre_diario_queda_fuera_por_estar_aplicada():
    # Aplicada en dev el 2026-12-01: su texto no se edita (suma SHA-256 del ejecutor)
    ruta = (
        _MIGRACIONES / "cooperativa" / "202611302100_contabilidad_cierre_diario.up.sql"
    )

    assert ruta.name[:12] <= _APLICADAS_HASTA
    assert ruta not in _nuevas()
    assert _columnas_sin_intercalacion(ruta.read_text(encoding="utf-8")) == [
        "Tabla nvarchar(128) PRIMARY KEY"
    ]
