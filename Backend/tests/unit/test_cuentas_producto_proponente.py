"""Quién puede proponer asignaciones de cuentas por producto (CON-MAPEO)."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.contabilidad import cuentas_producto_api as api


@pytest.mark.parametrize(
    "roles,permisos,permitido",
    [
        (("CONTADOR",), {"con-cuenta-editar"}, True),
        (("ADMIN",), {"con-cuenta-editar"}, True),
        (("SUPERVISOR",), {"con-cuenta-editar"}, True),
        # El rol solo no basta: hace falta el permiso efectivo
        (("ADMIN",), set(), False),
        # Y el permiso solo tampoco: el rol debe ejecutar CON-MAPEO
        (("AUDITOR",), {"con-cuenta-editar"}, False),
    ],
)
def test_proponente_exige_permiso_y_rol_de_la_operacion(roles, permisos, permitido):
    usuario = MagicMock()
    actor = MagicMock(roles=roles, permisos=permisos)
    if permitido:
        assert api.proponente(usuario, actor) is usuario
    else:
        with pytest.raises(HTTPException) as e:
            api.proponente(usuario, actor)
        assert e.value.status_code == 403
