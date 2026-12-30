"""PAR-I03.1 (#866): la marca de la unicidad de Feriado no detiene al generador de la fase 3."""

import pyodbc
import pytest

from scripts import multientidad_fase3
from tests.integration import test_par_i03_migracion_sql as base

pytestmark = base.pytestmark
laboratorio = base.laboratorio

MIGRACION = base.MIGRACION.with_name("202612301500_par_i03_marca_feriados")


def _sql(extension: str) -> str:
    return MIGRACION.with_suffix(f".{extension}.sql").read_text(encoding="utf-8")


def _rechazos(conn: pyodbc.Connection) -> list[str]:
    """Lo que el generador de la fase 3 no admite, con su propia consulta."""
    return [f[0] for f in conn.execute(multientidad_fase3._NO_SOPORTADO).fetchall()]


def _marcas(conn: pyodbc.Connection) -> list[tuple]:
    """Dónde cuelga la marca: objeto o índice, y su valor."""
    filas = conn.execute("""
        SELECT CASE WHEN p.class = 7 THEN 'indice' ELSE o.type_desc END,
               CONVERT(int, p.value)
        FROM sys.extended_properties AS p
        JOIN sys.objects AS o ON o.object_id = p.major_id
        WHERE p.name = N'par_i03_ampliada'
    """).fetchall()
    return [tuple(f) for f in filas]


@pytest.mark.parametrize(
    ("laboratorio", "lugar"),
    [(base.PREVIAS[0], "UNIQUE_CONSTRAINT"), (base.PREVIAS[1], "indice")],
    indirect=["laboratorio"],
)
def test_la_marca_pasa_a_la_tabla_y_se_puede_revertir(laboratorio, lugar):
    conn = laboratorio
    # El generador solo mira las tablas propias
    conn.execute("""
        EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
            @level0type=N'SCHEMA', @level0name=N'Contabilidad',
            @level1type=N'TABLE', @level1name=N'Feriado'
    """)
    _, originales = base._verificar(conn)
    conn.execute(base._sql("up"))
    despues = base._verificar(conn)
    rechazo = ["Contabilidad.Feriado: propiedad extendida en un índice o restricción"]
    assert _marcas(conn) == [(lugar, 1)]
    assert _rechazos(conn) == rechazo

    for _ in range(2):
        conn.execute(_sql("up"))
        assert _marcas(conn) == [("USER_TABLE", 1)]
        assert _rechazos(conn) == []
    assert base._verificar(conn) == despues

    for _ in range(2):
        conn.execute(_sql("down"))
        assert _marcas(conn) == [(lugar, 1)]
    assert _rechazos(conn) == rechazo
    # La reversión de 202612281800 encuentra la marca donde la dejó
    conn.execute(base._sql("down"))
    assert _marcas(conn) == []
    assert base._verificar(conn)[1] == originales


@pytest.mark.parametrize("laboratorio", base.PREVIAS[:1], indirect=True)
def test_sin_marca_no_cambia_nada_y_exige_confirmar_la_base(laboratorio):
    conn = laboratorio
    for sentido in ("up", "down"):
        conn.execute(_sql(sentido))
        assert _marcas(conn) == []

    conn.execute(
        "EXEC sys.sp_set_session_context @key=N'migration_database',@value=N'otra'"
    )
    for sentido in ("up", "down"):
        with pytest.raises(pyodbc.Error, match="58450"):
            conn.execute(_sql(sentido))
