"""El retiro conserva los otros roles y exige confirmación del proveedor."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.security.auth import Usuario
from app.modules.auth import retiro_certificacion as retiro


@pytest.fixture
def workos(monkeypatch):
    service = retiro.service
    roles = {"org-cajero", "org-asesor"}
    miembro = SimpleNamespace(id="membresia", status="active")
    gestion = Mock()
    monkeypatch.setattr(
        service, "get_workos", lambda: SimpleNamespace(user_management=gestion)
    )
    monkeypatch.setattr(
        service,
        "_cargar",
        lambda *_args, **_kwargs: {
            "Estado": "Activo",
            "KeyUsuario": "user_qa",
            "RolesWorkOS": "CAJERO,ASESOR",
            "AgenciaID": 2,
        },
    )
    monkeypatch.setattr(service, "_membresia", lambda _: miembro)
    monkeypatch.setattr(service, "_slugs", lambda _: set(roles))
    monkeypatch.setattr(service, "impedir_edicion_durante_recuperacion", Mock())
    revocar = Mock()
    monkeypatch.setattr(service, "_revocar_sesiones", revocar)
    monkeypatch.setattr(
        retiro.caja, "jornada_abierta_de_usuario", Mock(return_value=False)
    )
    monkeypatch.setattr(retiro.politica_roles, "para_operaciones", lambda: None)
    monkeypatch.setattr(retiro.agencias_repository, "asignaciones", lambda *_: ["002"])
    monkeypatch.setattr(retiro.segregacion, "validar_asignacion", Mock())
    guardar = Mock()
    monkeypatch.setattr(retiro.repository, "actualizar_rol", guardar)
    return gestion, roles, revocar, guardar


RESPONSABLE = Usuario(
    "jefa_qa", "sesion_qa", None, "Jefa QA", "jefa@example.invalid", ("SUPERVISOR",), ()
)


def test_retiro_actualiza_proveedor_antes_de_revocar_sus_sesiones(workos):
    gestion, roles, revocar, guardar = workos
    orden = Mock()
    orden.attach_mock(gestion.update_organization_membership, "actualizar")
    orden.attach_mock(revocar, "revocar")

    def cambiar(*, role_slug, **_):
        roles.clear()
        roles.add(role_slug)

    gestion.update_organization_membership.side_effect = cambiar
    conn = Mock(spec=Connection)
    with retiro.compensar_si_falla() as compensar:
        retiro.aplicar(conn, conn, 30, "CAJERO", RESPONSABLE, compensar)

    assert roles == {"org-asesor"}
    assert [llamada[0] for llamada in orden.mock_calls] == ["actualizar", "revocar"]
    guardar.assert_called_once_with(conn, 30, "ASESOR")
    gestion.delete_organization_membership.assert_not_called()


def test_retiro_no_guarda_si_no_se_confirma_el_cambio(workos):
    gestion, roles, revocar, guardar = workos
    conn = Mock(spec=Connection)
    with (
        pytest.raises(HTTPException) as problema,
        retiro.compensar_si_falla() as compensar,
    ):
        retiro.aplicar(conn, conn, 30, "CAJERO", RESPONSABLE, compensar)

    assert problema.value.status_code == 503
    guardar.assert_not_called()
    revocar.assert_not_called()
    assert roles == {"org-cajero", "org-asesor"}
    assert gestion.update_organization_membership.call_count == 2
