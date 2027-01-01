"""PAR-I09: buscar una cuenta por el número que tenía en la entidad absorbida."""

from unittest.mock import MagicMock

from app.modules.cuentas import repository
from app.modules.cuentas.schemas import BuscarCuentas


def test_el_numero_anterior_viaja_como_parametro(monkeypatch):
    consultas = []
    monkeypatch.setattr(
        repository, "_rows", lambda _c, sql, p: consultas.append((sql, p)) or []
    )
    datos = BuscarCuentas.model_validate({"numeroAnterior": " A-1 "})

    repository.consultar_cuentas(MagicMock(), numero_anterior=datos.numero_anterior)

    sql, parametros = consultas[0]
    assert "NumeroAnterior = :numero_anterior" in sql
    assert parametros["numero_anterior"] == "A-1"
