"""Regresiones de asignación y separación de jefaturas en SEG-I05."""

from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

from app.modules.seguridad import certificacion


@pytest.fixture
def agencias(monkeypatch):
    repo = certificacion.agencias_repository
    monkeypatch.setattr(
        repo,
        "agencias",
        lambda _conn: [
            {"id_agencia": "001", "estado": "A", "tipo_agencia": "Matriz"},
            {"id_agencia": "002", "estado": "A", "tipo_agencia": "Sucursal"},
            {"id_agencia": "003", "estado": "A", "tipo_agencia": "Sucursal"},
            {"id_agencia": "004", "estado": "I", "tipo_agencia": "Sucursal"},
        ],
    )
    principal = {10: "001", 20: "002", 30: "003", 40: "004"}
    monkeypatch.setattr(
        repo, "principal_institucional", lambda _conn, persona: principal.get(persona)
    )
    supervisores = Mock(
        side_effect=lambda *args, **kwargs: [10] if kwargs["solo_principal"] else [11]
    )
    monkeypatch.setattr(repo, "supervisores_vigentes", supervisores)
    return supervisores


def test_supervisor_cubre_dos_sucursales_y_matriz_certifica_al_supervisor(agencias):
    conn = Mock(spec=Connection)
    ids = (20, 30, 11)
    personas = [certificacion.PersonaCampana(usuario_id=id_) for id_ in ids]
    roles = {20: ("CAJERO",), 30: ("ASESOR",), 11: ("SUPERVISOR",)}

    assert certificacion._resolver_jefaturas(conn, 1, personas, roles) == {
        20: 11,
        30: 11,
        11: 10,
    }
    agencias.assert_any_call(conn, 1, "001", solo_principal=True)
    agencias.assert_any_call(conn, 1, "002", solo_principal=False)
    agencias.assert_any_call(conn, 1, "003", solo_principal=False)


@pytest.mark.parametrize(
    ("persona", "rol", "candidatos"),
    [(10, "SUPERVISOR", [10]), (20, "CAJERO", [11, 12]), (40, "AUDITOR", [11])],
)
def test_jefatura_ambigua_inactiva_o_propia_requiere_responsable_explicito(
    agencias, persona, rol, candidatos
):
    conn = Mock(spec=Connection)
    agencias.side_effect = None
    agencias.return_value = candidatos
    roles = {persona: (rol,)}

    with pytest.raises(HTTPException) as error:
        certificacion._resolver_jefaturas(
            conn, 1, [certificacion.PersonaCampana(usuario_id=persona)], roles
        )
    detalle = cast(object, error.value.detail)
    assert isinstance(detalle, dict)
    assert detalle["code"] == "CERTIFICACION_RESPONSABLE_REQUERIDO"

    entrada = certificacion.PersonaCampana(usuario_id=persona, responsable_id=50)
    assert certificacion._resolver_jefaturas(conn, 1, [entrada], roles) == {persona: 50}
