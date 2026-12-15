"""E1-11: límites operativos institucionales (los feriados se prueban en test_feriados.py)."""

from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.modules.aprobaciones import manejadores
from app.modules.parametros import limites


def test_maximo_por_operacion_no_puede_ser_menor_al_umbral():
    with pytest.raises(ValidationError):
        limites.LimiteEntrada.model_validate(
            {
                "codigoTipoTransaccion": "Retiro",
                "idCanal": 1,
                "vigenciaDesde": "2027-01-01",
                "montoMaximoOperacion": "100",
                "montoRequiereAprobacion": "101",
            }
        )


def test_grupos_solo_proceden_de_roles_verificados(monkeypatch):
    monkeypatch.setattr(
        limites, "get_settings", lambda: Mock(e111_grupos_workos={"CAJERO": 42})
    )
    assert limites.grupos_autorizados(("SUPERVISOR",)) == ()
    assert limites.grupos_autorizados(("CAJERO", "SUPERVISOR")) == (42,)


def test_limite_reutiliza_la_cola_sensible_con_permiso_de_aprobacion():
    op = manejadores.registro_inicial().obtener("PAR-EDITAR", "LimiteOperacion")
    assert op is limites.OPERACION
    assert op.permiso_aprobacion == "parametros:aprobar"
    assert not op.solicitud_directa


def test_grupos_configurados_agrupa_roles_por_grupo(monkeypatch):
    monkeypatch.setattr(
        limites,
        "get_settings",
        lambda: Mock(e111_grupos_workos={"SUPERVISOR": 7, "CAJERO": 42, "ASESOR": 7}),
    )
    assert [g.model_dump(by_alias=True) for g in limites.grupos_configurados()] == [
        {"grupoId": 7, "roles": ["ASESOR", "SUPERVISOR"]},
        {"grupoId": 42, "roles": ["CAJERO"]},
    ]


def test_sin_grupos_configurados_la_lista_es_vacia(monkeypatch):
    monkeypatch.setattr(limites, "get_settings", lambda: Mock(e111_grupos_workos={}))
    assert limites.grupos_configurados() == []


def test_ruta_de_grupos_en_la_seccion_de_parametros():
    from app.core.security.secciones import seccion_api

    assert (
        seccion_api("GET", "/api/v1/parametros/limites-operacion/grupos")
        == "parametros.consultar"
    )
