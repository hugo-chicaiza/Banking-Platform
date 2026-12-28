from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.auth import acceso_personal as acceso
from app.modules.auth import sesiones


# REQ asvs 6.3.1
def test_firma_invalida(monkeypatch):
    monkeypatch.setenv("WORKOS_EVENTOS_SECRET", "prueba")
    acceso.get_settings.cache_clear()
    try:
        with pytest.raises(HTTPException) as error:
            acceso.recibir(b"{}", "incorrecta")
        assert error.value.status_code == 400
    finally:
        acceso.get_settings.cache_clear()


# REQ asvs 7.4.2
def test_limites_absolutos(monkeypatch):
    from unittest.mock import MagicMock

    monkeypatch.setattr(sesiones, "get_engine", MagicMock())
    monkeypatch.setattr(sesiones, "valor", Mock(side_effect=[60, 24]))
    assert sesiones.limites_sesion() == (15, 12)


@pytest.fixture
def motor(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from pydantic import SecretStr

    motor = MagicMock()
    conn = motor.begin.return_value.__enter__.return_value
    motor.connect.return_value.__enter__.return_value = conn
    monkeypatch.setattr(acceso, "get_engine", lambda _: motor)
    monkeypatch.setattr(
        acceso.entidad,
        "entidades_activas",
        lambda: [acceso.entidad.Entidad(1, "org_1")],
    )
    monkeypatch.setattr(
        acceso,
        "get_settings",
        lambda: SimpleNamespace(
            workos_eventos_secret=SecretStr("qa"),
            personal_avisos_secret=SecretStr("qa"),
            personal_avisos_url="https://avisos.test",
        ),
    )
    monkeypatch.setattr(acceso, "get_workos", MagicMock())
    monkeypatch.setattr(acceso.httpx, "post", MagicMock())
    return conn


# REQ asvs 6.3.1
# REQ asvs 6.3.5
# REQ asvs 6.3.7
@pytest.mark.parametrize(
    "tipo",
    ["authentication.password_failed", "user.updated", "authentication_factor.deleted"],
)
def test_evento_firmado(monkeypatch, motor, tipo):
    import hmac
    import json
    import time
    from types import SimpleNamespace

    datos = {"id": "user_1", "user_id": "user_1", "organization_id": "org_1"}
    body = json.dumps({"id": "evt_1", "event": tipo, "data": datos}).encode()
    ahora = str(int(time.time() * 1000))
    firma = hmac.digest(b"qa", ahora.encode() + b"." + body, "sha256").hex()
    motor.scalar.side_effect = [1, None, True]
    motor.execute.return_value.one_or_none.return_value = SimpleNamespace(UsuarioID=7)
    esperado = {
        "user.updated": "Datos",
        "authentication.password_failed": "Bloqueo",
        "authentication_factor.deleted": "Factor",
    }[tipo]
    motor.execute.return_value.all.return_value = [
        SimpleNamespace(
            Revocar=esperado != "Datos",
            Avisado=False,
            HuellaObjetivo=None,
            KeyUsuario="user_1",
            Tipo=esperado,
            UsuarioID=7,
            Evento="evt_1",
        )
    ]
    motor.scalars.return_value.all.return_value = [b"x" * 32]
    gestion = cast(Mock, acceso.get_workos().user_management)
    gestion.list_sessions.return_value = [
        SimpleNamespace(organization_id=o, status="active", id=o)
        for o in ["org_1", "org_2"]
    ]
    monkeypatch.setattr(acceso, "revocar_sesion_local", Mock())
    acceso.recibir(body, f"t={ahora}, v1={firma}")
    eventos = [
        args.args[1]
        for args in motor.execute.call_args_list
        if "INSERT Seguridad.EventoPersonal" in str(args.args[0])
    ]
    assert len(eventos) == 1 and eventos[0]["t"] == esperado
    if esperado == "Datos":
        gestion.revoke_session.assert_not_called()
    else:
        gestion.revoke_session.assert_called_once_with(session_id="org_1")
    assert cast(Mock, acceso.httpx.post).call_args.kwargs["json"] == {
        "entidad": 1,
        "usuario": 7,
        "evento": "evt_1",
        "tipo": esperado,
    }
    with pytest.raises(HTTPException):
        acceso.recibir(body + b" ", f"t={ahora}, v1={firma}")


# REQ asvs 7.4.2
def test_inactividad_y_acceso(motor):
    from app.core.security.auth import Usuario
    from app.core.tareas import registro

    u = Usuario("user_1", "sid", "org_1", "", "", ("ADMIN",), ())
    motor.scalar.side_effect = ["ADMIN", "CAJERO", 7, None]
    assert acceso.vigente(u, 100)
    assert not acceso.vigente(u, 100)
    assert acceso.registrar_ingreso(u)
    assert not acceso.registrar_ingreso(u)
    motor.scalars.return_value.all.side_effect = [[7], [b"a" * 32]]
    motor.execute.return_value.all.return_value = []
    assert registro._inactivar_personal().modificados == 1


# REQ asvs 7.4.2
def test_revocacion_individual_no_cierra_sesion_nueva(motor, monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace

    motor.execute.return_value.all.return_value = [
        SimpleNamespace(
            Revocar=True,
            Avisado=True,
            KeyUsuario="user_1",
            Evento="cierre",
            HuellaObjetivo=sha256(b"vieja").digest(),
        )
    ]
    gestion = cast(Mock, acceso.get_workos().user_management)
    gestion.list_sessions.return_value = [
        SimpleNamespace(organization_id="org_1", status="active", id=sid)
        for sid in ("vieja", "nueva")
    ]
    monkeypatch.setattr(acceso, "revocar_sesion_local", Mock())
    assert acceso.despachar() == 0
    gestion.revoke_session.assert_called_once_with(session_id="vieja")
