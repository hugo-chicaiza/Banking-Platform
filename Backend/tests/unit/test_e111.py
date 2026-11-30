from datetime import date
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.database.db import cooperativa
from app.main import app
from app.modules.aprobaciones import manejadores
from app.modules.parametros import feriados, limites
from tests.sesion import simular_sesion, usuario_con_roles


def test_feriado_trasladado_exige_fecha_original_y_motivo():
    with pytest.raises(ValidationError):
        feriados.FeriadoEntrada.model_validate(
            {
                "nombre": "Feriado",
                "fechaDesde": "2027-11-04",
                "fechaHasta": "2027-11-04",
                "fechaOriginal": "2027-11-03",
            }
        )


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


def test_fin_de_semana_es_inhabil_sin_consultar_db():
    conn = Mock()
    assert not feriados.es_habil(conn, date(2027, 1, 2), 1)
    conn.execute.assert_not_called()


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


@pytest.mark.parametrize(
    ("rol", "agencia", "status"),
    [
        ("ADMIN", None, 403),
        ("ADMIN", "002", 403),
        ("SUPERVISOR", "001", 403),
        ("ADMIN", "001", 201),
    ],
)
def test_mutar_feriados_exige_matriz_y_permiso(rol, agencia, status, monkeypatch):
    from dataclasses import replace

    app.dependency_overrides[cooperativa] = lambda: Mock()
    simular_sesion(app, replace(usuario_con_roles(rol), id_agencia=agencia))
    guardar = Mock(
        return_value={
            "idFeriado": 1,
            "nombre": "Prueba",
            "fechaDesde": "2027-01-05",
            "fechaHasta": "2027-01-05",
            "anulado": False,
        }
    )
    monkeypatch.setattr(feriados, "guardar", guardar)
    try:
        r = TestClient(app).post(
            "/api/v1/parametros/feriados",
            json={
                "nombre": "Prueba",
                "fechaDesde": "2027-01-05",
                "fechaHasta": "2027-01-05",
            },
        )
        assert r.status_code == status
        assert guardar.call_count == (1 if status == 201 else 0)
    finally:
        app.dependency_overrides.clear()
