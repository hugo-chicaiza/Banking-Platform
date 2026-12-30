"""Ninguna migración nueva deja propiedades extendidas en una clave o un índice.

scripts/multientidad_fase3.py se niega a generar si las encuentra, porque se perderían al
rehacer la clave. En la tabla, una columna o un CHECK sí se admiten.
"""

import re
from pathlib import Path

import pytest

_MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"
# Ya aplicada, no se edita: 202612301500_par_i03_marca_feriados mueve su marca a la tabla
_CORREGIDAS = {"202612281800_par_i03_calendario_reglas_series.up.sql"}
_PROPIEDAD = re.compile(
    r"sp_addextendedproperty\b[^;]*?@level2type\s*=\s*N?'(INDEX|CONSTRAINT)'"
    r"\s*,\s*@level2name\s*=\s*N?'(\w+)'",
    re.IGNORECASE,
)


def _en_claves(sql: str) -> list[str]:
    return [
        nombre
        for tipo, nombre in _PROPIEDAD.findall(sql)
        if tipo.upper() == "INDEX" or not nombre.upper().startswith(("CK_", "DF_"))
    ]


@pytest.mark.parametrize(
    ("tipo", "nombre", "esperado"),
    [
        ("CONSTRAINT", "UQ_Tabla", ["UQ_Tabla"]),
        ("INDEX", "IX_Tabla", ["IX_Tabla"]),
        ("CONSTRAINT", "CK_Tabla", []),
        ("COLUMN", "Nombre", []),
    ],
)
def test_reconoce_donde_cuelga_la_propiedad(tipo, nombre, esperado):
    sql = (
        "EXEC sys.sp_addextendedproperty @name=N'x', @value=1,\n"
        "    @level0type=N'SCHEMA', @level0name=N'E', @level1type=N'TABLE',\n"
        f"    @level1name=N'Tabla', @level2type=N'{tipo}', @level2name=N'{nombre}';"
    )
    assert _en_claves(sql) == esperado


def test_ninguna_migracion_marca_una_clave_o_un_indice():
    marcadas = {
        archivo.name: nombres
        for archivo in _MIGRACIONES.rglob("*.up.sql")
        if (nombres := _en_claves(archivo.read_text(encoding="utf-8-sig")))
    }
    assert marcadas.keys() == _CORREGIDAS, marcadas
