from unittest.mock import Mock

import httpx
import pytest
from fastapi import HTTPException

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
