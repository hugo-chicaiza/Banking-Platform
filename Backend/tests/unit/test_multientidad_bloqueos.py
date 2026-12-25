"""Multientidad: nombres de los bloqueos de aplicación por entidad."""

import sqlite3

import pytest

from app.core.database.entidad import ENTIDAD_SQL, declarar_recurso


@pytest.mark.parametrize(
    "entidad,nombre",
    [
        (None, "enquo-funciones"),
        (1, "enquo-funciones"),
        (2, "enquo-funciones:2"),
    ],
)
def test_la_entidad_1_conserva_el_nombre_del_bloqueo(entidad, nombre):
    """La expresión que se envía a SQL Server, evaluada en SQLite."""
    expresion = declarar_recurso("'enquo-funciones'")
    expresion = expresion.removeprefix("DECLARE @recurso nvarchar(255) = ")
    expresion = expresion.removesuffix(";").replace("N':'", "':'")
    valor = "1" if entidad is None else str(entidad)  # sin contexto, ISNULL da 1
    expresion = expresion.replace(ENTIDAD_SQL, valor)
    assert sqlite3.connect(":memory:").execute(f"SELECT {expresion}").fetchone() == (
        nombre,
    )
