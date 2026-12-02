"""CAJ-15: integración contra BD de PRUEBA (rollback)."""

from collections.abc import Iterator

import pytest
from sqlalchemy import Connection

from tests.caja_bd import (
    SIN_BD,
    conexion_de_prueba,
    definicion_de,
    parametros_de,
)

pytestmark = SIN_BD


@pytest.fixture
def conn() -> Iterator[Connection]:
    yield from conexion_de_prueba()


def test_codigos_throw_devolucion(conn: Connection) -> None:
    definicion = definicion_de(conn, "Caja.usp_RegistrarDevolucionCaja")
    faltantes = [
        c
        for c in (
            51104,
            51105,
            51106,
            51107,
            51108,
            51109,
            51110,
            51111,
            51112,
            51113,
            51114,
            51115,
            51116,
            51117,
            51118,
        )
        if str(c) not in definicion
    ]
    assert not faltantes, faltantes


def test_caj15_procedimiento_expone_idempotencia_parcial(conn: Connection) -> None:
    parametros = parametros_de(conn, "Caja.usp_RegistrarDevolucionCaja")
    assert parametros[-3:] == ["@Clave", "@Huella", "@Repetida"]
