"""Un cambio de rol o un bloqueo invalida las sesiones para todas las instancias."""

import hashlib
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

from app.core.security import auth as security
from app.modules.auth import service


@pytest.fixture
def entorno(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    orden: list[tuple[str, object]] = []
    monkeypatch.setattr(service, "get_organizacion_id", lambda: "org_1")
    gestion = MagicMock()
    gestion.list_sessions.return_value = [
        SimpleNamespace(id="session_a", status="active", organization_id="org_1"),
        SimpleNamespace(id="session_b", status="active", organization_id="org_1"),
        SimpleNamespace(id="externa", status="active", organization_id="org_2"),
        SimpleNamespace(id="session_vieja", status="revoked"),
    ]
    gestion.revoke_session.side_effect = lambda session_id: orden.append(
        ("workos", session_id)
    )
    motor = MagicMock()
    motor.begin.return_value = nullcontext(MagicMock())
    monkeypatch.setattr(
        service, "get_workos", lambda: SimpleNamespace(user_management=gestion)
    )
    monkeypatch.setattr(service, "get_engine", lambda _: motor)
    monkeypatch.setattr(
        service.repository,
        "invalidar_sesion",
        lambda _conn, huella, motivo: orden.append((motivo, huella)),
    )
    local = MagicMock()
    monkeypatch.setattr(service, "revocar_sesion_local", local)
    return SimpleNamespace(orden=orden, gestion=gestion, motor=motor, local=local)


def test_guarda_cada_sesion_activa_antes_de_cerrarla(
    entorno: SimpleNamespace,
) -> None:
    service._revocar_sesiones("user_qa")

    huellas = [hashlib.sha256(s.encode()).digest() for s in ("session_a", "session_b")]
    assert entorno.orden == [
        ("Administrador", huellas[0]),
        ("Administrador", huellas[1]),
        ("workos", "session_a"),
        ("workos", "session_b"),
    ]
    assert entorno.local.call_count == 2


def test_si_la_base_falla_no_da_la_revocacion_por_hecha(
    entorno: SimpleNamespace,
) -> None:
    entorno.motor.begin.side_effect = OperationalError("x", {}, Exception())

    with pytest.raises(HTTPException) as error:
        service._revocar_sesiones("user_qa")

    assert error.value.status_code == 503
    entorno.gestion.revoke_session.assert_not_called()
    entorno.local.assert_not_called()


def test_al_bloquear_guarda_las_sesiones_antes_de_desactivar(
    entorno: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def desactivar(_membresia: str) -> None:
        # WorkOS cierra las sesiones al desactivar la membresía
        entorno.orden.append(("desactivar", None))
        for sesion in entorno.gestion.list_sessions.return_value:
            sesion.status = "revoked"

    entorno.gestion.deactivate_organization_membership.side_effect = desactivar
    monkeypatch.setattr(
        service, "_membresia", lambda _: SimpleNamespace(id="om", status="active")
    )
    cambios: Any = SimpleNamespace(nombres=None, apellidos=None)
    fila: Any = {}

    service._sincronizar_vinculado("user_qa", fila, "Inactivo", None, cambios, [])

    assert [paso for paso, _ in entorno.orden] == [
        "Administrador",
        "Administrador",
        "workos",
        "workos",
        "desactivar",
    ]


@pytest.mark.parametrize("revocada", [True, False])
def test_una_sesion_revocada_no_repone_los_roles(
    monkeypatch: pytest.MonkeyPatch, revocada: bool
) -> None:
    conn = MagicMock()
    conn.execute.return_value.first.return_value = SimpleNamespace(
        UsuarioID=7, RolesWorkOS="CAJERO"
    )
    motor = MagicMock()
    motor.begin.return_value = nullcontext(conn)
    monkeypatch.setattr(security, "get_engine", lambda _: motor)
    monkeypatch.setattr(
        security,
        "get_settings",
        lambda: SimpleNamespace(
            e104_permiso_aprobar_roles="", e104_recuperar_correo=False
        ),
    )
    monkeypatch.setattr(security, "sesion_invalidada", lambda *_, **__: revocada)

    interno = security._id_interno_db("user_qa", "ADMIN", sid="session_a")

    escrituras = [c for c in conn.execute.call_args_list if "UPDATE " in str(c.args[0])]
    assert interno == (None if revocada else 7)
    assert len(escrituras) == (0 if revocada else 1)
