"""ATM-08 HTTP con JWT y credencial sinteticos; ninguna conexion SQL real."""

from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.core.api.errors import problema
from app.core.database.db import cooperativa
from app.modules.atm import reversos_nucleo
from app.modules.atm import reversos_service as svc
from app.modules.transacciones import reversos as reversos_ventanilla
from tests.integration.atm_http_scenarios import preparar_fallo_autenticacion
from tests.integration.test_atm_transferencias_local import http  # noqa: F401 -- fixture sin SQL y con spies financieros.
from tests.unit.test_atm_api import api  # noqa: F401 -- fixture RSA y credencial efimeras.

pytestmark = pytest.mark.usefixtures("en_entidad_1")

BODY = {"idTransaccion": 70, "motivo": "TIMEOUT"}
URL = "/api/v1/atm/reversos"


COMPROBANTE = reversos_nucleo.ComprobanteReverso(
    id_transaccion=2002,
    numero_comprobante="REV-20261206-000002",
    estado="Completada",
    codigo_respuesta="00",
    monto=Decimal("40.00"),
    comision=Decimal("0.00"),
    saldo_disponible=Decimal("1000.00"),
    fecha_hora_sistema=datetime(2026, 12, 6, 10, 31),
)


@pytest.fixture
def cliente(request, monkeypatch):
    e = request.getfixturevalue("http")
    monkeypatch.setattr(svc, "prevalidar_reverso", e.prohibido)
    monkeypatch.setattr(reversos_ventanilla.Reverso, "aplicar", e.prohibido)
    e.app.dependency_overrides[cooperativa] = lambda: MagicMock()
    e.llamadas = []
    e.resultado = (COMPROBANTE, False)

    def reversar(conn, sesion, terminal, entrada, ip):
        e.llamadas.append(entrada)
        return e.resultado

    monkeypatch.setattr(reversos_nucleo, "reversar_retiro", reversar)
    yield e
    e.app.dependency_overrides.pop(cooperativa, None)


def test_reverso_devuelve_201_y_el_reintento_200(cliente, caplog):
    r = cliente.client.post(URL, json=BODY, headers=cliente.headers)
    assert r.status_code == 201 and "Idempotent-Replay" not in r.headers
    assert r.headers["cache-control"] == "no-store"
    cuerpo = r.json()
    assert cuerpo["tipoTransaccion"] == "Reverso" and cuerpo["idTransaccion"] == 2002
    assert cuerpo["comision"] == 0 and cuerpo["saldoDisponible"] == 1000.0
    assert cliente.token not in caplog.text + r.text
    cliente.resultado = (COMPROBANTE, True)
    r = cliente.client.post(URL, json=BODY, headers=cliente.headers)
    assert r.status_code == 200 and r.headers["Idempotent-Replay"] == "true"


def test_funcion_deshabilitada_no_filtra_nada(cliente, monkeypatch, caplog):
    def cerrado(*a):
        raise problema(404, "FUNCION_NO_DISPONIBLE", "La funcion no esta disponible.")

    monkeypatch.setattr(reversos_nucleo, "reversar_retiro", cerrado)
    r = cliente.client.post(URL, json=BODY, headers=cliente.headers)
    assert r.status_code == 404 and r.json()["code"] == "FUNCION_NO_DISPONIBLE"
    assert r.headers["content-type"].startswith("application/problem+json")
    assert "idTransaccion" not in r.json()
    assert cliente.token not in caplog.text + r.text
    assert cliente.secret not in caplog.text + r.text


@pytest.mark.parametrize(
    "caso",
    [
        "ausente",
        "invalido",
        "expirado",
        "revocado",
        "version",
        "restringido",
        "bloqueado",
        "coordinacion",
        "credencial",
    ],
)
def test_sesion_y_terminal_validos_son_obligatorios(cliente, caso):
    h = preparar_fallo_autenticacion(cliente, caso)
    r = cliente.client.post(URL, json=BODY, headers=h)
    assert r.status_code in (401, 403)
    cliente.prohibido.assert_not_called()


@pytest.mark.parametrize(
    "cambio",
    [
        {"idTransaccion": True},
        {"idTransaccion": -1},
        {"idTransaccion": "70"},
        {"motivo": "NO_FILTRAR_SECRETO"},
        {"registroUnico": "A1B2C3D4E5F6"},
        {"monto": 1},
    ],
)
def test_contrato_no_inventa_campos_ni_expone_errores(cliente, cambio):
    r = cliente.client.post(URL, json={**BODY, **cambio}, headers=cliente.headers)
    assert r.status_code == 400
    assert "NO_FILTRAR_SECRETO" not in r.text
    cliente.prohibido.assert_not_called()


def test_lector_acotado_y_seguro(cliente):
    h = {**cliente.headers, "Content-Type": "application/json"}
    assert (
        cliente.client.post(
            URL, content='{"idTransaccion":1,"idTransaccion":2}', headers=h
        ).status_code
        == 400
    )
    assert cliente.client.post(URL, content=" " * 2049, headers=h).status_code == 413
    assert (
        cliente.client.post(
            URL, content="{}", headers={**h, "Content-Type": "text/plain"}
        ).status_code
        == 415
    )
    assert (
        cliente.client.post(URL + "?registroUnico=x", json=BODY, headers=h).status_code
        == 400
    )
    assert (
        cliente.client.post("http://testserver" + URL, json=BODY, headers=h).json()[
            "code"
        ]
        == "HTTPS_REQUERIDO"
    )
    cliente.prohibido.assert_not_called()


def test_openapi_documenta_exito_y_reintento(cliente):
    op = cliente.app.openapi()["paths"][URL]["post"]
    assert op["operationId"] == "ATM08"
    assert {"200", "201", "404", "409"} <= op["responses"].keys()
    assert op["security"] == [{"SesionATM": [], "APIKeyHeader": []}]
    assert set(
        op["requestBody"]["content"]["application/json"]["schema"]["properties"]
    ) == set(BODY)
