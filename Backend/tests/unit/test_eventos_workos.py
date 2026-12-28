from datetime import UTC, datetime
from unittest.mock import Mock

import httpx
import pytest
from fastapi import HTTPException
from workos import WorkOSClient

from app.core.tareas import catalogo, registro
from app.modules.auth import eventos_workos as api
from app.modules.auth import personal


def test_oidc_cache_por_cliente(monkeypatch):
    monkeypatch.setattr(personal, "_cache", {})
    reloj = Mock(return_value=1)
    monkeypatch.setattr(personal, "time", Mock(monotonic=reloj))
    consulta = Mock()
    consulta.return_value.json.return_value = {
        "issuer": "https://auth.ejemplo.test/user_management/client_org",
        "jwks_uri": "https://no-usar.test",
    }
    monkeypatch.setattr(httpx, "get", consulta)
    for _ in range(2):
        assert (
            personal._emisor("client_uno", "")
            == "https://auth.ejemplo.test/user_management/client_org"
        )
    consulta.assert_called_once_with(
        "https://api.workos.com/user_management/client_uno/.well-known/openid-configuration",
        timeout=4,
        follow_redirects=False,
    )
    assert (
        personal._emisor("client_uno", "https://legacy.test") == "https://legacy.test"
    )
    consulta.side_effect = httpx.ReadTimeout("timeout")
    with pytest.raises(HTTPException):
        personal._emisor("client_dos", "")
    reloj.return_value = 3602
    with pytest.raises(HTTPException):
        personal._emisor("client_uno", "")


@pytest.mark.parametrize(
    "valor",
    [
        "http://workos.com",
        "https://u@host",
        "https://host/x?y",
        "https://host#frag",
        None,
        {},
    ],
)
def test_oidc_no_acepta_metadatos_invalidos(monkeypatch, valor):
    monkeypatch.setattr(personal, "_cache", {})
    consulta = Mock()
    consulta.return_value.json.return_value = {"issuer": valor}
    monkeypatch.setattr(httpx, "get", consulta)
    with pytest.raises(HTTPException) as e:
        personal._emisor("client_uno", "")
    assert e.value.status_code == 503
    with pytest.raises(HTTPException):
        personal._emisor("client_../otro", "")
    assert consulta.call_count == 1


def test_api_con_transporte_real_del_sdk_sin_red(monkeypatch):
    from secrets import token_hex

    temporal = token_hex(16)
    cliente = WorkOSClient(api_key=temporal, client_id="client_prueba")
    monkeypatch.setattr(api, "get_workos", lambda: cliente)

    def respuesta(request):
        assert request.url.path == "/events"
        assert request.headers["Authorization"] == f"Bearer {temporal}"
        assert "authentication_factor.deleted" in request.url.params.get_list("events")
        assert "authentication.mfa_failed" not in request.url.params.get_list("events")
        assert request.url.params["after"] == "event_1"
        assert "range_start" not in request.url.params
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "event_2",
                        "event": "authentication_factor.deleted",
                        "created_at": "2026-01-01T00:00:00Z",
                        "data": {"user_id": "user_1"},
                    }
                ]
            },
        )

    monkeypatch.setattr(
        cliente._http_client._client, "_transport", httpx.MockTransport(respuesta)
    )
    monkeypatch.setattr(cliente._http_client._client, "_mounts", {})
    assert api._pagina("event_1", datetime.now(UTC))[0].usuario == "user_1"


def test_consumo_global_y_sin_red_fuera_principal(monkeypatch):
    assert "SEG_EVENTOS_WORKOS" in catalogo.GLOBALES
    with api.entidad.en_entidad(api.entidad.Entidad(2)), pytest.raises(RuntimeError):
        registro._eventos_workos()


def test_recupera_por_ventanas_y_no_inventa_historial(monkeypatch):
    from datetime import timedelta

    cliente = Mock()
    llamada = cliente._http_client.request
    llamada.return_value = {"data": []}
    monkeypatch.setattr(api, "get_workos", lambda: cliente)
    ahora = datetime.now(UTC).replace(tzinfo=None)
    assert api._pagina(None, ahora - timedelta(days=61)) == []
    assert llamada.call_count == 3
    assert "range_end" in llamada.call_args_list[0].kwargs["params"]
    assert "range_end" not in llamada.call_args.kwargs["params"]
    with pytest.raises(RuntimeError, match="retención"):
        api._pagina(None, ahora - timedelta(days=91))
    llamada.return_value = {"data": [{"id": "incorrecto"}]}
    with pytest.raises(ValueError, match="Formato"):
        api._pagina(None, ahora)


def test_consumidor_recupera_cursor_y_pagina(monkeypatch):
    from datetime import timedelta
    from unittest.mock import MagicMock

    conexion = MagicMock()
    motor = MagicMock()
    motor.begin.return_value.__enter__.return_value = conexion
    ahora = datetime.now(UTC).replace(tzinfo=None)
    conexion.execute.return_value.one.return_value = (
        "event_0",
        ahora - timedelta(hours=1),
        ahora,
    )
    monkeypatch.setattr(api, "get_engine", lambda _: motor)
    monkeypatch.setattr(api, "get_settings", lambda: Mock(workos_client_id="client_1"))
    lote = [
        api.Evento(
            id=f"event_{i}",
            event="user.updated",
            created_at=datetime.now(UTC),
            data={"id": "user_1"},
        )
        for i in range(1, 101)
    ]
    pagina = Mock(
        side_effect=[api.BadRequestException(httpx.Response(400), {}), lote, []]
    )
    monkeypatch.setattr(api, "_pagina", pagina)
    monkeypatch.setattr(api, "_guardar", Mock(return_value="Aplicado"))
    with api.entidad.en_entidad(api.entidad.Entidad(1)):
        assert api.consumir().modificados == 100
    assert pagina.call_args_list[1].args == (None, ahora - timedelta(minutes=1))
    assert pagina.call_args_list[2].args[0] == "event_100"
