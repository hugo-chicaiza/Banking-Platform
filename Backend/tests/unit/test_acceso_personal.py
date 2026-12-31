from typing import cast
from unittest.mock import Mock

import pytest

from app.modules.auth import acceso_personal as acceso
from app.modules.auth import sesiones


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

    monkeypatch.setattr(acceso.politica, "leer", lambda *claves: (None,) * len(claves))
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
        lambda: SimpleNamespace(workos_organization_id="org_1"),
    )
    monkeypatch.setattr(acceso, "get_workos", MagicMock())
    return conn


# REQ asvs 7.4.2
def test_inactividad_y_acceso(motor):
    from datetime import UTC, datetime

    from app.core.security.auth import Usuario
    from app.core.tareas import registro

    u = Usuario("user_1", "sid", "org_1", "", "", ("ADMIN",), ())
    hasta = datetime(2026, 12, 31, 4, 30)
    # Roles guardados y fin del bloqueo → ingreso permitido y vencimiento informado
    for roles, bloqueo, permitido, avisado in [
        ("ADMIN", None, True, None),
        ("CAJERO", None, False, None),
        ("ADMIN", hasta, False, hasta.replace(tzinfo=UTC)),
        ("CAJERO", hasta, False, None),
        (None, hasta, False, None),
    ]:
        motor.execute.return_value.mappings.return_value.first.return_value = {
            "RolesWorkOS": roles,
            "BloqueadoHasta": bloqueo,
        }
        assert acceso.vigente(u, 100) is permitido
        assert acceso.bloqueo_temporal(u, 100) == avisado
    motor.execute.return_value.mappings.return_value.first.return_value = None
    assert not acceso.vigente(u, 100)
    assert acceso.bloqueo_temporal(u, 100) is None
    motor.scalar.side_effect = [7, None]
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
