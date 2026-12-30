import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.core.security.auth import Usuario
from app.modules.auth import mfa_personal as mfa
from app.modules.auth.excepcion_mfa import Excepcion


# SEG-009 · Excepción temporal de hardware
@pytest.mark.parametrize(
    "cambio",
    [
        {"horas": 25},
        {"horas": 0},
        {"motivo": "-"},
        {"controles": "-"},
        {"omitir_mfa": True},
    ],
)
def test_excepcion_documentada(cambio):
    campos = {
        "horas": 1,
        "motivo": "Reemplazo de llave",
        "controles": "Supervisión y límites restringidos",
    }
    assert Excepcion.model_validate(campos).horas == 1
    with pytest.raises(ValidationError):
        Excepcion.model_validate({**campos, **cambio})


# SEG-009 · Excepción temporal de hardware
@pytest.mark.parametrize(
    "rol, cambio",
    [
        ("ADMIN", {}),
        ("GERENTE", {}),
        ("CAJERO", {"impersonator": object()}),
        ("CAJERO", {"authentication_method": None}),
        ("CAJERO", {"authentication_method": "SSO"}),
        ("CAJERO", {"authentication_method": "Passkey"}),
        ("CAJERO", {"organization_id": "otra"}),
        ("CAJERO", {"sealed_session": "otra"}),
        ("CAJERO", {"user": SimpleNamespace(id="otro")}),
        ("ASESOR", {}),
    ],
)
def test_no_extrapolar_mfa(monkeypatch, rol, cambio):
    monkeypatch.setattr(
        mfa.politica_roles,
        "vigente",
        lambda: SimpleNamespace(
            privilegiados={"GERENTE"}, niveles={"CAJERO", "GERENTE"}
        ),
    )
    motor = Mock()
    monkeypatch.setattr(mfa, "get_engine", motor)
    u = Usuario("user_1", "sid", "org_1", "", "", (rol,), ())
    ingreso = Mock(
        authentication_method="Password",
        impersonator=None,
        user=SimpleNamespace(id="user_1"),
        organization_id="org_1",
        sealed_session="cookie",
    )
    ingreso.configure_mock(**cambio)
    assert not mfa.excepcion_hardware_vigente(
        u,
        int(time.time()),
        "cookie",
        ingreso,
        roles_habilitados=frozenset({"CAJERO", "ADMIN", "GERENTE"}),
    )
    motor.assert_not_called()


@pytest.mark.parametrize(
    "cambio",
    [
        {},
        {"sid": "otro"},
        {"sub": "otro"},
        {"org_id": "otra"},
        {"client_id": "otro"},
        {"auth_time": 699},
        {"auth_time": 1001},
        {"auth_time": True},
        {"auth_time": None},
    ],
)
def test_senal_passkey_del_canje(monkeypatch, cambio):
    u = Usuario("user_1", "sid", "org_1", "", "", ("ADMIN",), ())
    ingreso = Mock(
        authentication_method="Passkey",
        impersonator=None,
        user=SimpleNamespace(id="user_1"),
        organization_id="org_1",
        sealed_session="sellada",
    )
    claims = {
        "sid": "sid",
        "sub": "user_1",
        "org_id": "org_1",
        "client_id": "cliente",
        "auth_time": 999,
    }
    monkeypatch.setattr(mfa.personal, "_token", lambda _: claims | cambio)
    monkeypatch.setattr(
        mfa, "get_settings", lambda: SimpleNamespace(workos_client_id="cliente")
    )
    monkeypatch.setattr(mfa.time, "time", lambda: 1000)
    assert mfa.ingreso_con_passkey(u, "sellada", ingreso) is (not cambio)
    assert not mfa.ingreso_con_passkey(u, "otra", ingreso)
    ingreso.authentication_method = "Password"
    assert not mfa.ingreso_con_passkey(u, "sellada", ingreso)
    ingreso.authentication_method = "Passkey"
    ingreso.impersonator = object()
    assert not mfa.ingreso_con_passkey(u, "sellada", ingreso)
