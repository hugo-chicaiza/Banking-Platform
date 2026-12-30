import time
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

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
        ("CAJERO", {"authentication_method": "Password"}),
        ("CAJERO", {"organization_id": "otra"}),
        ("CAJERO", {"sealed_session": "otra"}),
        ("CAJERO", {"user": SimpleNamespace(id="otro")}),
        ("ASESOR", {}),
    ],
)
def test_no_extrapolar_mfa(monkeypatch, rol, cambio):
    monkeypatch.setattr(
        mfa, "get_settings", lambda: SimpleNamespace(e104_politica_roles_activa=True)
    )
    monkeypatch.setattr(
        mfa.politica_roles,
        "vigente",
        lambda: SimpleNamespace(
            excepcion_passkey={"CAJERO"},
            privilegiados={"GERENTE"},
            niveles={"CAJERO", "GERENTE"},
        ),
    )
    motor = Mock()
    monkeypatch.setattr(mfa, "get_engine", motor)
    u = Usuario("user_1", "sid", "org_1", "", "", (rol,), ())
    ingreso = Mock(
        authentication_method="Passkey",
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
    "caso",
    [
        "passkey",
        "password",
        "sin_excepcion",
        "sin_sesion",
        "renovacion",
        "otro_cliente",
        "sin_factor",
    ],
)
def test_ingreso_y_continuidad_con_evidencia(monkeypatch, caso):
    from app.core.database import entidad
    from app.modules.auth import acceso_personal, personal

    cfg = SimpleNamespace(
        personal_mfa_obligatorio=True,
        workos_client_id="cliente",
        personal_roles_excepcion_passkey="CAJERO",
        e104_politica_roles_activa=True,
    )
    monkeypatch.setattr(mfa, "get_settings", lambda: cfg)
    monkeypatch.setattr(personal, "get_settings", lambda: cfg)
    monkeypatch.setattr(
        mfa.politica_roles,
        "vigente",
        lambda: SimpleNamespace(
            excepcion_passkey={"CAJERO"}, privilegiados=set(), niveles={"CAJERO": 1}
        ),
    )
    usuario = Usuario("user_1", "sid", "org_1", "", "", ("CAJERO",), ())
    ingreso = Mock(
        authentication_method="Passkey",
        impersonator=None,
        user=SimpleNamespace(id="user_1"),
        sealed_session="cookie",
        organization_id="org_1",
    )
    if caso == "password":
        ingreso.authentication_method = "Password"
    if caso == "sin_factor":
        ingreso.authentication_method = None
    token = {
        "auth_time": int(time.time()),
        "sid": "sid",
        "org_id": "org_1",
        "sub": "user_1",
        "client_id": "otro" if caso == "otro_cliente" else "cliente",
    }
    monkeypatch.setattr(personal, "_token", lambda _: token)
    motor = MagicMock()
    consulta = motor.connect.return_value.__enter__.return_value.scalar
    consulta.return_value = caso not in {"sin_excepcion", "sin_sesion"}
    monkeypatch.setattr(mfa, "get_engine", lambda _: motor)
    monkeypatch.setattr(acceso_personal, "vigente", lambda *_: True)
    with entidad.en_entidad(entidad.Entidad(1, "org_1")):
        anterior = caso in {"renovacion", "sin_sesion"}
        assert personal.verificar(usuario, "cookie", None if anterior else ingreso) is (
            caso in {"passkey", "renovacion"}
        )
        if consulta.called:
            sql, params = consulta.call_args.args
            assert params["e"] == 1 and params["org"] == "org_1"
            assert params["nuevo"] == int(not anterior)
            assert "s.SolicitudMfa=u.SolicitudMfa" in str(sql)


def test_aprobacion_es_directa_y_ajena():
    from app.modules.aprobaciones.identidad import Actor
    from app.modules.aprobaciones.servicio import NO_DELEGABLES
    from app.modules.auth.excepcion_mfa import OPERACION_MFA

    assert OPERACION_MFA.codigo in NO_DELEGABLES
    admin = Actor("u", "org", None, 1, ("ADMIN",), frozenset({"seg:mfa:aprobar"}), ())
    assert not OPERACION_MFA.permite_intervenir(admin, "1")
    assert OPERACION_MFA.permite_intervenir(admin, "2")
    assert OPERACION_MFA.permite_aprobar(admin)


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


@pytest.mark.parametrize(
    "cambio",
    [
        {},
        {"iss": "otro"},
        {"aud": "otro"},
        {"sub": "otro"},
        {"sid": "otra"},
        {"org_id": "otra"},
        {"entity": "2"},
        {"auth_time": 0},
        {"purpose": "otra"},
        {"uv": False},
        {"attested": False},
        {"non_exportable": False},
        {"backup_eligible": True},
        {"method": "Password"},
        {"exp": 1},
        {"firma": False},
        {"iat": 0},
        {"uv": 1},
    ],
)
def test_hardware_firmado(monkeypatch, cambio):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    from app.core.database import entidad
    from app.modules.auth import acceso_personal, personal

    llave = ec.generate_private_key(ec.SECP256R1())
    publica = (
        llave.public_key()
        .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    cfg = SimpleNamespace(
        personal_mfa_obligatorio=True,
        workos_client_id="cliente",
        personal_hardware_issuer="verificador",
        personal_hardware_public_key=publica,
    )
    monkeypatch.setattr(mfa, "get_settings", lambda: cfg)
    monkeypatch.setattr(personal, "get_settings", lambda: cfg)
    monkeypatch.setattr(acceso_personal, "vigente", lambda *_: True)
    ahora = int(time.time())
    datos = {
        "iss": "verificador",
        "aud": "cliente",
        "sub": "user_1",
        "sid": "sid",
        "org_id": "org_1",
        "entity": "1",
        "purpose": "SEG-009",
        "method": "FIDO2",
        "uv": True,
        "attested": True,
        "non_exportable": True,
        "backup_eligible": False,
        "auth_time": ahora,
        "iat": ahora,
        "exp": ahora + 240,
    }
    token = {k: datos[k] for k in ("sub", "sid", "org_id", "auth_time")}
    token["client_id"] = "cliente"
    firma = ec.generate_private_key(ec.SECP256R1()) if "firma" in cambio else llave
    token["seg_hardware"] = jwt.encode({**datos, **cambio}, firma, algorithm="ES256")
    monkeypatch.setattr(personal, "_token", lambda _: token)
    consulta = Mock()
    monkeypatch.setattr(mfa, "excepcion_hardware_vigente", consulta)
    u = Usuario("user_1", "sid", "org_1", "", "", ("ADMIN",), ())
    ingreso = Mock(
        authentication_method="Passkey",
        impersonator=None,
        user=SimpleNamespace(id="user_1"),
        organization_id="org_1",
        sealed_session="cookie",
    )
    with entidad.en_entidad(entidad.Entidad(1, "org_1")):
        for canje in (ingreso, None):
            decision = personal.DecisionMfa()
            assert personal.verificar(u, "cookie", canje, decision=decision) is (
                not cambio
            )
            assert decision.solicitud is None
        ingreso.authentication_method = "Password"
        assert not personal.verificar(u, "cookie", ingreso)
    consulta.assert_not_called()


def test_perfiles_y_consulta(monkeypatch):
    from datetime import datetime

    from fastapi import HTTPException

    from app.core.security.auth import ROLES
    from app.modules.auth import excepcion_mfa as exc

    base = {
        "niveles": dict.fromkeys(ROLES, 1),
        "privilegiados": {"SUPERVISOR"},
        "incompatibles": [],
    }
    modelo = mfa.politica_roles.PoliticaRoles
    assert not modelo.model_validate(base).excepcion_passkey
    for rol in ["ADMIN", "SUPERVISOR", "DESCONOCIDO"]:
        with pytest.raises(ValidationError):
            modelo.model_validate({**base, "excepcion_passkey": [rol]})
    politica = modelo.model_validate({**base, "excepcion_passkey": ["CAJERO"]})
    monkeypatch.setattr(mfa.politica_roles, "vigente", lambda: politica)
    monkeypatch.setattr(
        mfa, "get_settings", lambda: SimpleNamespace(e104_politica_roles_activa=True)
    )
    permitidos = frozenset({"CAJERO", "ASESOR"})
    assert mfa.admite_excepcion({"CAJERO"}, permitidos)
    assert not mfa.admite_excepcion({"CAJERO", "ASESOR"}, permitidos)
    conn = Mock()
    monkeypatch.setattr(exc, "id_actual", lambda: 4)
    fila = conn.execute.return_value.one_or_none
    fila.return_value = None
    with pytest.raises(HTTPException) as error:
        exc.consultar(conn, 8, "org_a")
    assert error.value.status_code == 404
    assert conn.execute.call_args.args[1] == {"e": 4, "u": 8, "org": "org_a"}
    fila.return_value = SimpleNamespace(
        SolicitudMfa=43,
        ExcepcionMfaDesdeUTC=datetime(2026, 1, 1),
        ExcepcionMfaHasta=datetime(2026, 1, 2),
        ControlesMfa="Supervisi?n de operaciones",
        EnPlazo=0,
    )
    resultado = exc.consultar(conn, 8, "org_a")
    assert not resultado.dentro_de_plazo and resultado.id_solicitud == 43
