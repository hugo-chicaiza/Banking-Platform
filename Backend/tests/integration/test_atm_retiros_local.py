"""ATM-03 HTTP: JWT/credencial sinteticos, sin SQL ni efectos financieros."""

from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.core.api.errors import problema
from app.core.database.db import cooperativa
from app.modules.atm import retiros_nucleo
from app.modules.atm import retiros_service as svc
from tests.integration.atm_http_scenarios import preparar_fallo_autenticacion
from tests.integration.test_atm_transferencias_local import http  # noqa: F401 -- fixture con spies de escritores y SQL prohibido.
from tests.unit.test_atm_api import api  # noqa: F401 -- RSA/credencial efimeras.

pytestmark = pytest.mark.usefixtures("en_entidad_1")

URL = "/api/v1/atm/retiros"
BODY = {"idCuenta": 77, "monto": 150, "registroUnico": "A1B2C3D4E5F6"}


EJECUTAR_REAL = retiros_nucleo.ejecutar_retiro
COMPROBANTE = retiros_nucleo.ComprobanteRetiro(
    id_transaccion=2001,
    numero_comprobante="ATM-20261206-000001",
    tipo_transaccion="Retiro",
    estado="Completada",
    codigo_respuesta="00",
    monto=Decimal("40.00"),
    comision=Decimal("0.00"),
    saldo_disponible=Decimal("960.00"),
    denominaciones=[
        retiros_nucleo.DenominacionEntregada(id_denominacion=3, cantidad=2)
    ],
    fecha_hora_sistema=datetime(2026, 12, 6, 10, 30),
)


@pytest.fixture
def cliente(request, monkeypatch):
    e = request.getfixturevalue("http")
    monkeypatch.setattr(svc, "prevalidar_retiro", e.prohibido)
    monkeypatch.setattr(svc.repo, "leer_gavetas", e.prohibido)
    e.app.dependency_overrides[cooperativa] = lambda: MagicMock()
    e.llamadas = []

    def ejecutar(conn, sesion, terminal, entrada, ip):
        e.llamadas.append(entrada)
        return e.resultado

    e.resultado = (COMPROBANTE, False)
    monkeypatch.setattr(retiros_nucleo, "ejecutar_retiro", ejecutar)
    yield e
    e.app.dependency_overrides.pop(cooperativa, None)


def test_retiro_devuelve_201_con_comprobante_sin_pan(cliente, caplog):
    r = cliente.client.post(URL, json=BODY, headers=cliente.headers)
    assert r.status_code == 201
    assert "Idempotent-Replay" not in r.headers
    assert r.headers["cache-control"] == "no-store"
    cuerpo = r.json()
    assert cuerpo["idTransaccion"] == 2001
    assert cuerpo["numeroComprobante"] == "ATM-20261206-000001"
    assert cuerpo["monto"] == 40.0 and cuerpo["comision"] == 0
    assert cuerpo["saldoDisponible"] == 960.0
    assert cuerpo["denominaciones"] == [{"idDenominacion": 3, "cantidad": 2}]
    assert not {"numeroTarjeta", "pan", "pin"} & {k.lower() for k in cuerpo}
    assert cliente.token not in caplog.text + r.text


def test_reintento_devuelve_200_con_cabecera(cliente):
    cliente.resultado = (COMPROBANTE, True)
    r = cliente.client.post(URL, json=BODY, headers=cliente.headers)
    assert r.status_code == 200
    assert r.headers["Idempotent-Replay"] == "true"
    assert r.json()["idTransaccion"] == 2001


def test_funcion_deshabilitada_no_filtra_nada(cliente, monkeypatch, caplog):
    def cerrado(*a):
        raise problema(404, "FUNCION_NO_DISPONIBLE", "La funcion no esta disponible.")

    monkeypatch.setattr(retiros_nucleo, "ejecutar_retiro", cerrado)
    r = cliente.client.post(URL, json=BODY, headers=cliente.headers)
    assert r.status_code == 404 and r.json()["code"] == "FUNCION_NO_DISPONIBLE"
    assert r.headers["content-type"].startswith("application/problem+json")
    assert "idTransaccion" not in r.json()
    assert cliente.token not in caplog.text + r.text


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
def test_seguridad_se_aplica_antes_del_404(cliente, caso):
    h = preparar_fallo_autenticacion(cliente, caso)
    r = cliente.client.post(URL, json=BODY, headers=h)
    assert r.status_code in (401, 403)
    cliente.prohibido.assert_not_called()


def test_origen_fuera_de_sesion(cliente, monkeypatch):
    # Servicio real: la cuenta de la sesión se valida antes de abrir SQL.
    monkeypatch.setattr(retiros_nucleo, "ejecutar_retiro", EJECUTAR_REAL)
    cliente.app.dependency_overrides[cooperativa] = lambda: cliente.prohibido
    r = cliente.client.post(
        URL, json={**BODY, "idCuenta": 999}, headers=cliente.headers
    )
    assert r.status_code == 404 and r.json()["code"] == "CUENTA_NO_ENCONTRADA"


@pytest.mark.parametrize(
    "cambio",
    [
        {"monto": True},
        {"monto": 0},
        {"monto": 1.001},
        {"moneda": "EUR"},
        {"exonerada": True},
        {"fechaHoraDispositivo": "NO_FILTRAR_SECRETO"},
    ],
)
def test_entrada_estricta_no_expone_valores(cliente, cambio):
    r = cliente.client.post(URL, json={**BODY, **cambio}, headers=cliente.headers)
    assert r.status_code == 400 and "NO_FILTRAR_SECRETO" not in r.text
    cliente.prohibido.assert_not_called()


def test_lector_json_seguro(cliente):
    h = {**cliente.headers, "Content-Type": "application/json"}
    assert (
        cliente.client.post(
            URL, content='{"idCuenta":1,"idCuenta":2}', headers=h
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
        cliente.client.post(URL + "?monto=1", json=BODY, headers=h).status_code == 400
    )
    assert (
        cliente.client.post("http://testserver" + URL, json=BODY, headers=h).json()[
            "code"
        ]
        == "HTTPS_REQUERIDO"
    )
    cliente.prohibido.assert_not_called()


def test_importe_exacto_y_fecha_opcional(cliente):
    raw = '{"idCuenta":77,"monto":9999999999999999.99,"registroUnico":"A1B2C3D4E5F6","fechaHoraDispositivo":"2026-11-09T12:30:00-05:00"}'
    assert (
        cliente.client.post(
            URL,
            content=raw,
            headers={**cliente.headers, "Content-Type": "application/json"},
        ).status_code
        == 201
    )
    assert cliente.llamadas[0].monto == Decimal("9999999999999999.99")
    assert cliente.llamadas[0].fecha_hora_dispositivo.hour == 12


def test_openapi_documenta_exito_y_reintento(cliente):
    op = cliente.app.openapi()["paths"][URL]["post"]
    assert op["operationId"] == "ATM03"
    assert {"200", "201", "404", "409", "422"} <= op["responses"].keys()
    assert op["security"] == [{"SesionATM": [], "APIKeyHeader": []}]
    schema = op["requestBody"]["content"]["application/json"]["schema"]
    assert set(schema["properties"]) == set(BODY) | {"fechaHoraDispositivo"}
