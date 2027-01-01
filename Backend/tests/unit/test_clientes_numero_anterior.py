"""PAR-I09: buscar un cliente por el número que tenía en la entidad absorbida."""

from unittest.mock import MagicMock

from app.modules.clientes import repository
from app.modules.clientes.schemas import ClienteBusqueda


def test_el_numero_anterior_es_un_filtro_suficiente():
    filtros = ClienteBusqueda.model_validate({"numeroAnterior": " A-1 "})
    assert filtros.tiene_filtro()
    assert filtros.numero_anterior == "A-1"


def test_la_tabla_de_absorciones_solo_se_consulta_al_buscar_por_ella(monkeypatch):
    consultas = []
    monkeypatch.setattr(
        repository, "_rows", lambda _c, sql, p: consultas.append((sql, p)) or []
    )
    monkeypatch.setattr(repository, "_direcciones_por_clientes", lambda *_a, **_k: [])

    repository.consultar_clientes(MagicMock(), identificacion="x")
    repository.consultar_clientes(MagicMock(), numero_anterior="A-1")

    assert "Sistema.AbsorcionNumero" not in consultas[0][0]
    assert "NumeroAnterior = :numero_anterior" in consultas[1][0]
    assert consultas[1][1]["numero_anterior"] == "A-1"
