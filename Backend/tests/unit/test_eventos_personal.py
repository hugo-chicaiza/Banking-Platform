from datetime import UTC, datetime
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from pydantic import SecretStr

from app.core.database import entidad
from app.core.trazabilidad import en_traza
from app.modules.auth import fallos_personal as f


@pytest.fixture
def eventos(monkeypatch):
    cfg = Mock(
        workos_eventos_personal=True,
        workos_client_id="cliente",
        workos_api_key=SecretStr("prueba"),
    )
    monkeypatch.setattr(f, "get_settings", lambda: cfg)
    actual = entidad.Entidad(1, "org_a")
    monkeypatch.setattr(entidad, "resolver", lambda org: actual)
    motor = MagicMock()
    monkeypatch.setattr(f, "get_engine", lambda _: motor)
    procesar = Mock(return_value=True)
    registro = Mock()
    monkeypatch.setattr(f, "procesar", procesar)
    monkeypatch.setattr(f.audit, "registrar_en_transaccion", registro)
    cliente = httpx.Client
    peticiones = []
    respuestas = []

    def responder(request):
        peticiones.append(request)
        return respuestas.pop(0)

    monkeypatch.setattr(
        f.httpx,
        "Client",
        lambda **kw: cliente(transport=httpx.MockTransport(responder), **kw),
    )
    with entidad.en_entidad(actual), en_traza("prueba-1069"):
        yield cfg, motor, procesar, registro, peticiones, respuestas


def evento():
    return {
        "id": "event_uno",
        "event": "authentication.password_failed",
        "created_at": datetime.now(UTC).isoformat(),
        "context": {"client_id": "cliente"},
        "data": {"organization_id": "org_a", "user_id": "user_uno", "status": "failed"},
    }


def pagina(datos, after=None):
    return httpx.Response(200, json={"data": datos, "list_metadata": {"after": after}})


def test_paginar_y_auditar_solo_una_vez(eventos, caplog):
    _, motor, procesar, registro, peticiones, respuestas = eventos
    procesar.side_effect = [True, False]
    e = evento()
    respuestas.extend([pagina([e], "event_uno"), pagina([e])])
    with caplog.at_level("INFO", logger=f.__name__):
        total = f.recibir()
    assert (total.procesados, total.modificados, total.errores) == (2, 1, 0)
    assert len(peticiones) == 2
    assert peticiones[0].url.params["organization_id"] == "org_a"
    assert peticiones[1].url.params["after"] == "event_uno"
    assert (
        peticiones[1].url.params["range_end"] == peticiones[0].url.params["range_end"]
    )
    assert registro.call_count == 1
    assert registro.call_args.args[0] is motor.begin.return_value.__enter__.return_value
    assert registro.call_args.args[1].correlacion == "prueba-1069"
    assert "user_uno" not in caplog.text


def test_rechazar_antes_de_abrir_sql(eventos):
    _, motor, _, _, _, respuestas = eventos
    e = evento()
    respuestas.append(
        pagina(
            [
                {},
                e | {"data": {"user_id": "user_a"}},
                e | {"data": e["data"] | {"status": "succeeded"}},
                e | {"context": {"client_id": "otro"}},
                e | {"context": {"client_id": "cliente", "organization_id": "otra"}},
                e | {"data": e["data"] | {"organization_id": "otra"}},
            ]
        )
    )
    assert f.recibir().errores == 6
    motor.begin.assert_not_called()


@pytest.mark.parametrize("codigo", [302, 401, 429, 503])
def test_error_remoto_no_filtra_ni_cuenta(eventos, codigo, caplog):
    _, motor, _, _, _, respuestas = eventos
    respuestas.append(
        httpx.Response(
            codigo, text="privado", headers={"location": "https://example.org"}
        )
    )
    assert f.recibir().errores == 1
    motor.begin.assert_not_called()
    assert "privado" not in caplog.text


def test_rollback_sin_avanzar_pagina(eventos):
    _, motor, _, registro, peticiones, respuestas = eventos
    registro.side_effect = f.SQLAlchemyError("privado")
    respuestas.append(pagina([evento()], "event_uno"))
    total = f.recibir()
    assert total.errores == 1 and total.modificados == 0
    assert len(peticiones) == 1
    assert motor.begin.return_value.__exit__.call_args.args[0] is f.SQLAlchemyError


def test_desactivado_y_organizacion_incorrecta(eventos, monkeypatch):
    cfg, _, _, _, peticiones, _ = eventos
    cfg.workos_eventos_personal = False
    assert f.recibir().procesados == 0
    cfg.workos_eventos_personal = True
    monkeypatch.setattr(entidad, "resolver", lambda _: entidad.Entidad(2, "org_a"))
    assert f.recibir().errores == 1
    assert not peticiones
