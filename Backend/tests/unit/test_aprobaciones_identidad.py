"""Los permisos se vuelven a leer, sin confiar en los roles de un token anterior."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones import identidad


@pytest.fixture
def cliente(monkeypatch):
    cliente = MagicMock()
    miembro = SimpleNamespace(
        roles=[{"slug": "org-supervisor"}], role={"slug": "org-supervisor"}
    )
    cliente.user_management.list_organization_memberships.return_value = [miembro]
    cliente.authorization.get_organization_role.return_value = SimpleNamespace(
        permissions=["parametros:aprobar"]
    )
    monkeypatch.setattr(identidad, "get_organizacion_id", lambda: "org_fixture_e008")
    monkeypatch.setattr(identidad, "get_workos", lambda: cliente)
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.all.return_value = [
        {
            "UsuarioID": 900801,
            "Estado": "Activo",
            "Nombres": "Responsable",
            "Apellidos": "QA",
        }
    ]
    conn.scalars.return_value = ["001"]
    motor = MagicMock()
    motor.connect.return_value.__enter__.return_value = conn
    monkeypatch.setattr(identidad, "motor", lambda _: motor)
    return cliente


def test_revalidar_permiso_en_cada_llamada_sin_cache(cliente):
    primero = identidad.vigente("user_fixture_e008", "org_fixture_e008")
    cliente.authorization.get_organization_role.return_value = SimpleNamespace(
        permissions=[]
    )
    segundo = identidad.vigente("user_fixture_e008", "org_fixture_e008")
    assert "parametros:aprobar" in primero.permisos
    assert "parametros:aprobar" not in segundo.permisos
    assert cliente.authorization.get_organization_role.call_count == 2


def test_no_aprobacion_implicita_para_admin(cliente):
    cliente.user_management.list_organization_memberships.return_value = [
        SimpleNamespace(roles=None, role={"slug": "org-admin"})
    ]
    cliente.authorization.get_organization_role.return_value = SimpleNamespace(
        permissions=[]
    )
    actor = identidad.vigente("user_fixture_e008", "org_fixture_e008")
    assert actor.global_admin and not actor.permisos


def test_organizacion_ajena_se_rechaza_antes_del_sdk(cliente):
    with pytest.raises(HTTPException, match="ORGANIZACION_NO_AUTORIZADA"):
        identidad.vigente("user_fixture_e008", "org_otro_fixture")
    cliente.user_management.list_organization_memberships.assert_not_called()


def test_membresia_inactiva_no_se_acepta(cliente):
    cliente.user_management.list_organization_memberships.return_value = []
    with pytest.raises(HTTPException, match="ACTOR_NO_ACTIVO"):
        identidad.vigente("user_fixture_e008", "org_fixture_e008")


def test_scope_asignado_no_se_amplia_por_permiso(cliente):
    actor = identidad.vigente("user_fixture_e008", "org_fixture_e008")
    actor.alcance("001")
    with pytest.raises(HTTPException) as error:
        actor.alcance("002")
    assert error.value.status_code == 404


def test_estado_del_historial_no_modifica_el_conteo_de_pendientes(monkeypatch):
    from app.modules.aprobaciones import lecturas

    cola = MagicMock()
    seg = cola.seguridad.connect.return_value.__enter__.return_value
    seg.execute.return_value.mappings.return_value.all.return_value = []
    seg.execute.return_value.mappings.return_value.first.side_effect = [
        {"TotalFiltrado": 5},
        {"TotalFiltrado": 2},
    ]
    actor = MagicMock(
        organizacion="org_fixture_e008",
        sujeto="user_fixture_e008",
        global_admin=False,
        agencias=("001",),
        roles=("AUDITOR",),
        permisos=(),
    )
    monkeypatch.setattr(lecturas.general, "valor", lambda *_: 12)

    historial = lecturas.listar(cola, actor, "resueltas", 2, 20, "001", "Rechazada")

    pagina, total, pendientes = seg.execute.call_args_list
    assert "Estado=:estado" in str(pagina.args[0])
    assert pagina.args[1]["agencia"] == "001"
    assert pagina.args[1]["estado"] == total.args[1]["estado"] == "Rechazada"
    assert pagina.args[1]["offset"] == 20
    assert pendientes.args[1]["bandeja"] == "pendientes"
    assert pendientes.args[1]["estado"] is None
    assert (historial.total, historial.pendientes_para_mi) == (5, 2)


def _actor(roles, permisos=()):
    return identidad.Actor(
        "u", "o", None, 1, tuple(roles), frozenset(permisos), ("001",)
    )


def test_admin_respeta_permisos_sensibles():
    from app.modules.aprobaciones.manejadores import registro_inicial

    operaciones = registro_inicial().operaciones()
    assert operaciones
    admin = _actor(["ADMIN"])
    sensibles = {
        "SEG-EXPORTAR",
        "CTA-RETENCION",
        "CTA-LIBERACION",
        "RET-EJECUTAR",
        "CON-PLANTILLA",
        "CON-CORTE-E201",
        "SEG-USUARIO-ROLES",
        "SEG-USUARIO-ALTA",
        "SEG-MFA-EXCEPCION",
        "SEG-DIRECTORIO",
        "PAR-EDITAR",
        "PAR-CANCELAR",
    }
    assert {"CTA-RETENCION", "CTA-LIBERACION", "RET-EJECUTAR", "PAR-EDITAR"} <= {
        op.codigo for op in operaciones
    }
    for op in operaciones:
        # Las de catálogo común piden además la concesión de plataforma (aquí, ninguna)
        esperado = op.codigo not in sensibles and not op.solo_plataforma
        assert op.permite_aprobar(admin) == esperado
        if op.codigo in sensibles:
            autorizado = _actor(["ADMIN"], [op.permiso_aprobacion])
            assert op.permite_aprobar(autorizado) == (op.codigo != "CON-CORTE-E201")
    # Quien no es ADMIN sigue sujeto a su rol o permiso.
    cajero = _actor(["CAJERO"])
    assert not any(op.permite_aprobar(cajero) for op in operaciones)


def test_tarjeta_admite_admin_como_aprobador():
    from app.modules.tarjetas.aprobacion import OPERACION

    assert OPERACION.roles_aprobacion is not None
    assert "ADMIN" in OPERACION.roles_aprobacion
    assert OPERACION.permite_aprobar(_actor(["SUPERVISOR"]))
