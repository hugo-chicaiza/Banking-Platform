"""Depósitos y retiros usan todas las denominaciones activas del catálogo."""

from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.caja import repository as repo
from app.modules.caja import service
from app.modules.caja.schemas import Desglose, OperacionVentanilla
from tests.caja_ventanilla import CUERPO_DEPOSITO


@pytest.mark.parametrize("solo_activas,esperado", [(False, 0), (True, 1)])
def test_filtro_de_activas_en_sql(solo_activas: bool, esperado: int) -> None:
    conn = Mock()
    conn.execute.return_value.mappings.return_value = [
        {"IdDenominacion": 7, "Valor": Decimal("100.00")}
    ]
    valores = repo.valores_denominaciones(conn, [7], solo_activas=solo_activas)
    assert valores == {7: Decimal("100.00")}
    sql, parametros = conn.execute.call_args.args
    assert "(:activas = 0 OR Estado = 'A')" in str(sql)
    assert parametros == {"ids": [7], "activas": esperado}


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
