from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.transacciones import catalogo_operacion


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> tuple[int, str]:
    return error.value.status_code, cast(dict[str, str], error.value.detail)["code"]


def test_id_canal_por_codigo() -> None:
    conn = Mock()
    conn.execute.return_value.all.return_value = [(4,)]
    assert catalogo_operacion.id_canal(conn, "VENT") == 4
    sql, parametros = conn.execute.call_args.args
    assert parametros == {"codigo": "VENT"}
    assert "CodigoCanal = :codigo AND Estado = 'A'" in str(sql)


@pytest.mark.parametrize("filas", [[], [(0,)], [(4,), (5,)]])
def test_id_canal_falla_cerrado(filas: list[tuple[int]]) -> None:
    conn = Mock()
    conn.execute.return_value.all.return_value = filas
    with pytest.raises(HTTPException) as error:
        catalogo_operacion.id_canal(conn, "VENT")
    assert _codigo(error) == (503, "CONFIGURACION_INCOMPLETA")


def test_pais_desde_agencia_ciudad_pais() -> None:
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = "ECU"
    assert catalogo_operacion.pais_agencia(conn, "002") == "ECU"
    sql, parametros = conn.execute.call_args.args
    assert parametros == {"agencia": "002"}
    texto = str(sql)
    assert "Organizacion.Agencia" in texto
    assert "Catalogo.Ciudad" in texto and "Catalogo.Paises" in texto


@pytest.mark.parametrize("pais", [None, "", "EC", "EC1", "ECUA"])
def test_pais_falla_cerrado(pais: str | None) -> None:
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = pais
    with pytest.raises(HTTPException) as error:
        catalogo_operacion.pais_agencia(conn, "002")
    assert _codigo(error) == (503, "CONFIGURACION_INCOMPLETA")
