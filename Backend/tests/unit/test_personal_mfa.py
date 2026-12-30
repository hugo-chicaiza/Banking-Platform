import time
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from pydantic import ValidationError

from app.core.security.auth import Usuario
from app.modules.auth import mfa_personal as mfa
from app.modules.auth.excepcion_mfa import Excepcion


# SEG-009 · Excepción temporal de passkey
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


# SEG-009 · Excepción temporal de passkey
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
        mfa.politica_roles,
        "institucional",
        lambda: SimpleNamespace(
            activa=True,
            politica=SimpleNamespace(
                excepcion_authkit={"CAJERO"},
                privilegiados={"GERENTE"},
                niveles={"CAJERO", "GERENTE"},
            ),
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
    if cambio:
        assert not mfa.canje_reciente(u, "cookie", ingreso)
    else:
        assert not mfa.admite_excepcion(
            {rol}, frozenset({"CAJERO", "ADMIN", "GERENTE"})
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
        personal_roles_excepcion_authkit="CAJERO",
    )
    monkeypatch.setattr(mfa, "get_settings", lambda: cfg)
    monkeypatch.setattr(personal, "get_settings", lambda: cfg)
    monkeypatch.setattr(
        mfa.politica_roles,
        "institucional",
        lambda: SimpleNamespace(
            activa=True,
            politica=SimpleNamespace(
                excepcion_authkit={"CAJERO"}, privilegiados=set(), niveles={"CAJERO": 1}
            ),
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
    consulta.return_value = None if caso in {"sin_excepcion", "sin_sesion"} else 71
    monkeypatch.setattr(mfa, "get_engine", lambda _: motor)
    monkeypatch.setattr(acceso_personal, "vigente", lambda *_: True)
    monkeypatch.setattr(mfa, "get_cookie_password", lambda: "clave")
    monkeypatch.setattr(
        mfa.Session,
        "unseal_data",
        lambda *_: {"seg009_authkit": [71, mfa._vinculo(token)]},
    )
    with entidad.en_entidad(entidad.Entidad(1, "org_1")):
        anterior = caso in {"renovacion", "sin_sesion", "sin_excepcion"}
        assert personal.verificar(usuario, "cookie", None if anterior else ingreso) is (
            caso in {"passkey", "renovacion"}
        )
        if consulta.called:
            sql, params = consulta.call_args.args
            assert params["e"] == 1 and params["org"] == "org_1"
            assert params["nuevo"] == 0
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
    assert mfa.canje_reciente(u, "sellada", ingreso) is (not cambio)
    assert not mfa.canje_reciente(u, "otra", ingreso)
    ingreso.authentication_method = "Password"
    assert not mfa.canje_reciente(u, "sellada", ingreso)
    ingreso.authentication_method = "Passkey"
    ingreso.impersonator = object()
    assert not mfa.canje_reciente(u, "sellada", ingreso)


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
    assert not modelo.model_validate(base).excepcion_authkit
    for rol in ["ADMIN", "SUPERVISOR", "DESCONOCIDO"]:
        with pytest.raises(ValidationError):
            modelo.model_validate({**base, "excepcion_authkit": [rol]})
    politica = modelo.model_validate({**base, "excepcion_authkit": ["CAJERO"]})
    monkeypatch.setattr(
        mfa.politica_roles,
        "institucional",
        lambda: SimpleNamespace(activa=True, politica=politica),
    )
    permitidos = frozenset({"CAJERO", "ASESOR"})
    assert mfa.admite_excepcion({"CAJERO"}, permitidos)
    assert not mfa.admite_excepcion({"CAJERO"}, frozenset())
    assert not mfa.admite_excepcion({"CAJERO", "ASESOR"}, permitidos)
    monkeypatch.setattr(
        mfa.politica_roles,
        "institucional",
        lambda: SimpleNamespace(activa=False, politica=politica),
    )
    assert not mfa.admite_excepcion({"CAJERO"}, permitidos)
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
        ControlesMfa="Supervisión de operaciones",
        EnPlazo=1,
        Revocada=1,
    )
    resultado = exc.consultar(conn, 8, "org_a")
    assert resultado.dentro_de_plazo and resultado.revocada_por_corte
    assert resultado.id_solicitud == 43


@pytest.mark.parametrize(
    "cambio",
    [
        {},
        {"sid": "otro"},
        {"sub": "otro"},
        {"org_id": "otra"},
        {"client_id": "otro"},
        {"auth_time": 12},
    ],
)
def test_renovacion_vinculada(monkeypatch, cambio):
    from cryptography.fernet import Fernet
    from workos.session import Session

    clave = Fernet.generate_key().decode()
    monkeypatch.setattr(mfa, "get_cookie_password", lambda: clave)
    token = {
        "sid": "sid",
        "sub": "user",
        "org_id": "org",
        "client_id": "client",
        "auth_time": 123,
    }
    monkeypatch.setattr(mfa.personal, "_token", lambda _: token)
    sellada = Session.seal_data({"access_token": "prueba"}, clave)
    assert mfa.renovar(sellada, sellada) is None
    anterior = mfa.marcar(sellada, 71)
    monkeypatch.setattr(mfa.personal, "_token", lambda _: token | cambio)
    nueva = mfa.renovar(anterior, sellada)
    if cambio:
        assert nueva is None
    else:
        assert nueva is not None
        assert Session.unseal_data(nueva, clave)["seg009_authkit"][0] == 71


@pytest.mark.parametrize("metodo", ["Passkey", 71, "eliminado", None])
def test_exige_evidencia_de_la_sesion(monkeypatch, metodo):
    from cryptography.fernet import Fernet
    from workos.session import Session

    clave = Fernet.generate_key().decode()
    monkeypatch.setattr(mfa, "get_cookie_password", lambda: clave)
    token = {
        "sid": "sid",
        "sub": "user",
        "org_id": "org",
        "client_id": "client",
        "auth_time": int(time.time()),
    }
    monkeypatch.setattr(mfa.personal, "_token", lambda _: token)

    def aprobada(*args, decision):
        decision.solicitud = 71
        return True

    monkeypatch.setattr(mfa, "excepcion_authkit_vigente", aprobada)
    monkeypatch.setattr(
        mfa.personal,
        "get_settings",
        lambda: SimpleNamespace(
            personal_mfa_obligatorio=True, workos_client_id="client"
        ),
    )
    monkeypatch.setattr("app.modules.auth.acceso_personal.vigente", lambda *_: True)
    u = Usuario("user", "sid", "org", "", "", ("CAJERO",), ())
    cookie = Session.seal_data({"access_token": "prueba"}, clave)
    if metodo:
        cookie = mfa.marcar(cookie, None if metodo == "Passkey" else metodo)
    assert mfa.personal.verificar(u, cookie) is (metodo in {"Passkey", 71})
