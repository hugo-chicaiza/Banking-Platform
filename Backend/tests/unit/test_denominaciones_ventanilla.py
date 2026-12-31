"""Depósitos y retiros usan todas las denominaciones activas del catálogo."""

from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.caja import repository as repo
from app.modules.caja import service
from app.modules.caja.schemas import Desglose, OperacionVentanilla
from tests.caja_ventanilla import CUERPO_DEPOSITO


def test_filtro_de_activas_excluye_las_piezas_retiradas() -> None:
    conn = Mock()
    conn.execute.return_value.mappings.return_value = [
        {"id_denominacion": 7, "valor": Decimal("100.00"), "estado": "A"},
        {"id_denominacion": 8, "valor": Decimal("50.00"), "estado": "I"},
    ]
    valores = repo.valores_denominaciones(conn, [7, 8], solo_activas=True)
    assert valores == {7: Decimal("100.00")}


def test_consulta_historica_preserva_el_valor_de_las_piezas_retiradas() -> None:
    conn = Mock()
    conn.execute.return_value.tuples.return_value.all.return_value = [
        (8, Decimal("50.00")),
    ]
    assert repo.valores_denominaciones(conn, [8]) == {8: Decimal("50.00")}
    sql, parametros = conn.execute.call_args.args
    assert "Estado" not in str(sql) and "Vigencia" not in str(sql)
    assert parametros == {"ids": [8]}


def test_sin_ids_no_consulta() -> None:
    conn = Mock()
    assert repo.valores_denominaciones(conn, [], solo_activas=True) == {}
    conn.execute.assert_not_called()


def test_ventanilla_exige_activas(monkeypatch: pytest.MonkeyPatch) -> None:
    valores = Mock(return_value={})
    monkeypatch.setattr(repo, "valores_denominaciones", valores)
    datos = OperacionVentanilla.model_validate(CUERPO_DEPOSITO)
    with pytest.raises(HTTPException, match="DENOMINACION_NO_ENCONTRADA"):
        service._validar_desglose(Mock(), datos, obligatorio=True)
    assert valores.call_args.kwargs == {"solo_activas": True}


def test_conteo_conserva_piezas_retiradas(monkeypatch: pytest.MonkeyPatch) -> None:
    valores = Mock(return_value={1: Decimal("2.00")})
    monkeypatch.setattr(repo, "valores_denominaciones", valores)
    total = service.monto_de_desglose(Mock(), [Desglose(id_denominacion=1, cantidad=3)])
    assert total == Decimal("6.00")
    assert valores.call_args.kwargs == {"solo_activas": False}
