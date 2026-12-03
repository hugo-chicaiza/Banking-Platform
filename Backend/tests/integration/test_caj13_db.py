"""CAJ-13: integración contra BD de PRUEBA (rollback)."""

from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, text

from app.modules.caja import repository as repo
from tests.caja_bd import (
    SIN_BD,
    conexion_de_prueba,
)

pytestmark = SIN_BD


@pytest.fixture
def conn() -> Iterator[Connection]:
    yield from conexion_de_prueba()


def test_caj13_totales_distinguen_devoluciones_parciales_y_finales(
    conn: Connection,
) -> None:
    id_jornada = conn.scalar(text("SELECT MAX(IdJornadaCaja) FROM Caja.JornadasCaja"))
    if id_jornada is None:
        pytest.skip("No hay jornadas en la BD de prueba")
    totales = repo.calcular_totales(conn, id_jornada)
    assert totales is not None

    parcial, final = conn.execute(
        text("""
            SELECT COALESCE(SUM(CASE WHEN IdCuadreCaja IS NULL THEN Monto ELSE 0 END), 0),
                   COALESCE(SUM(CASE WHEN IdCuadreCaja IS NOT NULL THEN Monto ELSE 0 END), 0)
            FROM Caja.DevolucionesCaja WHERE IdJornadaCaja = :id AND Estado = 'REGISTRADA'
        """),
        {"id": id_jornada},
    ).one()
    assert totales["TotalDevolucionesBoveda"] == parcial + final
    assert totales["TotalDevolucionFinal"] == final


def test_caj13_devoluciones_admiten_registro_antes_del_cuadre(conn: Connection) -> None:
    anulable = conn.scalar(
        text("""
        SELECT is_nullable FROM sys.columns
        WHERE object_id = OBJECT_ID(N'Caja.DevolucionesCaja') AND name = 'IdCuadreCaja'
    """)
    )
    assert anulable == 1
