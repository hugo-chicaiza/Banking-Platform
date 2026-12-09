"""CAJ_SERIES_DENOMINACIONES: formato, catálogo y errores de usp_RegistrarSeriesBilletes."""

from datetime import date
from decimal import Decimal
from typing import Any, cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import traducir_error_bd
from app.modules.parametros import denominaciones_serie, general
from app.modules.parametros.tipos import convertir

CLAVE = denominaciones_serie.CLAVE
LISTA = {"Clave": CLAVE, "TipoDato": "Lista", "Modulo": "Caja"}


def codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return cast(dict[str, str], error.value.detail)["code"]


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [
        (["100.00"], {Decimal(100)}),
        (["100", "50.5", "20.00"], {Decimal(100), Decimal("50.5"), Decimal(20)}),
        ([], set()),
    ],
)
def test_leer_valores_faciales(valor: list[str], esperado: set[Decimal]) -> None:
    assert denominaciones_serie.leer(valor) == esperado


@pytest.mark.parametrize(
    "valor",
    [
        "100.00",
        [100],
        ["100.001"],
        ["0100"],
        ["-5"],
        ["0"],
        ["1e2"],
        [" 100"],
        ["100", "100.00"],
        ["１００"],  # dígitos no ASCII
    ],
)
def test_leer_rechaza_formatos_invalidos(valor: object) -> None:
    with pytest.raises(ValueError):
        denominaciones_serie.leer(valor)


def test_conversion_e009_valida_formato_solo_de_esta_clave() -> None:
    assert convertir(LISTA, '["100.00"]') == ["100.00"]
    with pytest.raises(HTTPException) as error:
        convertir(LISTA, '["cien"]')
    assert codigo(error) == "TIPO_PARAMETRO_INVALIDO"
    # Otra lista no hereda la regla de valores faciales.
    assert convertir({**LISTA, "Clave": "OTRA_LISTA"}, '["cien"]') == ["cien"]


def _definicion(monkeypatch: pytest.MonkeyPatch, clave: str) -> None:
    monkeypatch.setattr(
        general,
        "definicion",
        Mock(
            return_value={
                **LISTA,
                "Clave": clave,
                "IdParametro": 1,
                "Estado": "A",
                "AdmiteAgencia": False,
                "ValorMinimo": None,
                "ValorMaximo": None,
                "ValoresPermitidos": None,
            }
        ),
    )


def test_e009_rechaza_valores_que_no_son_billetes_activos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _definicion(monkeypatch, CLAVE)
    monkeypatch.setattr(
        denominaciones_serie, "faltantes", Mock(return_value=[Decimal(7)])
    )
    with pytest.raises(HTTPException) as error:
        general.validar(
            Mock(), CLAVE, '["100.00","7.00"]', date(2027, 1, 1), None, None
        )
    assert error.value.status_code == 422
    assert codigo(error) == "DENOMINACION_NO_VALIDA"


def test_e009_acepta_billetes_activos(monkeypatch: pytest.MonkeyPatch) -> None:
    _definicion(monkeypatch, CLAVE)
    faltantes = Mock(return_value=[])
    monkeypatch.setattr(denominaciones_serie, "faltantes", faltantes)
    general.validar(Mock(), CLAVE, '["100.00"]', date(2027, 1, 1), None, None)
    assert faltantes.call_args.args[1] == {Decimal(100)}


def test_e009_otras_claves_no_consultan_el_catalogo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _definicion(monkeypatch, "OTRA_LISTA")
    faltantes = Mock()
    monkeypatch.setattr(denominaciones_serie, "faltantes", faltantes)
    general.validar(Mock(), "OTRA_LISTA", '["x"]', date(2027, 1, 1), None, None)
    faltantes.assert_not_called()


class _Resultado:
    def __init__(self, filas: list[dict[str, Any]]) -> None:
        self._filas = filas

    def mappings(self) -> list[dict[str, Any]]:
        return self._filas


def test_billetes_activos_consulta_solo_billetes_activos() -> None:
    conn = Mock()
    conn.execute.return_value = _Resultado(
        [{"IdDenominacion": 4, "Valor": Decimal("100.00")}]
    )
    assert denominaciones_serie.billetes_activos(conn, frozenset({Decimal(100)})) == {
        4: Decimal(100)
    }
    sql = str(conn.execute.call_args.args[0])
    assert "TipoPieza = 'Billete'" in sql and "Estado = 'A'" in sql
    assert denominaciones_serie.faltantes(
        conn, frozenset({Decimal(100), Decimal(7)})
    ) == [Decimal(7)]


def test_billetes_activos_sin_valores_no_consulta() -> None:
    conn = Mock()
    assert denominaciones_serie.billetes_activos(conn, frozenset()) == {}
    conn.execute.assert_not_called()


@pytest.mark.parametrize(
    ("numero", "estado", "codigo_api"),
    [
        (51206, 422, "DENOMINACION_NO_VALIDA"),
        (51212, 503, "CONFIGURACION_INCOMPLETA"),
        (51213, 422, "DENOMINACION_SIN_SERIE"),
        (51214, 422, "SERIES_SUPERAN_DESGLOSE"),
    ],
)
def test_errores_del_procedimiento_de_series(
    numero: int, estado: int, codigo_api: str
) -> None:
    original = Exception(f"[42000] [SQL Server]Mensaje ({numero}) (SQLExecDirectW)")
    error = traducir_error_bd(DBAPIError("EXEC", {}, original))
    assert error.status_code == estado
    assert cast(dict[str, str], error.detail)["code"] == codigo_api
