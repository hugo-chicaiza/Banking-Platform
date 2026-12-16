from typing import cast

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.security.auth import ROLES
from app.modules.auth import politica_roles
from app.modules.auth.politica_roles import PoliticaRoles


def politica():
    return PoliticaRoles(
        niveles={rol: 4 if rol == "AUDITOR" else 3 for rol in ROLES},
        privilegiados={"CONTADOR"},
        incompatibles=[("CAJERO", "CONTADOR")],
    )


@pytest.mark.parametrize(
    ("actuales", "nuevos", "codigo"),
    [
        (["CAJERO"], ["AUDITOR"], "NIVEL_INSUFICIENTE"),
        (["AUDITOR"], ["CAJERO"], "NIVEL_INSUFICIENTE"),
        (["CAJERO"], ["CAJERO", "CONTADOR"], "ROLES_INCOMPATIBLES"),
    ],
)
def test_rechaza_cambios_fuera_de_la_politica(actuales, nuevos, codigo):
    with pytest.raises(HTTPException) as exc:
        politica().requiere_aprobacion(["ADMIN"], actuales, nuevos)
    assert exc.value.status_code == 422
    assert cast(dict[str, str], exc.value.detail)["code"] == codigo


def test_solo_la_adicion_configurada_requiere_aprobacion():
    assert politica().requiere_aprobacion(["ADMIN"], ["ASESOR"], ["CONTADOR"])
    assert not politica().requiere_aprobacion(["ADMIN"], ["CONTADOR"], ["ASESOR"])


def test_rechaza_politica_parcial():
    with pytest.raises(ValidationError, match="cubrir todos"):
        PoliticaRoles(niveles={"ADMIN": 3}, privilegiados=set(), incompatibles=[])


@pytest.mark.parametrize(
    "pares", [[("CAJERO", "CAJERO")], [("CAJERO", "AUDITOR"), ("AUDITOR", "CAJERO")]]
)
def test_rechaza_pares_duplicados_o_reflexivos(pares):
    with pytest.raises(ValidationError, match="roles distintos"):
        PoliticaRoles(
            niveles={rol: 1 for rol in ROLES}, privilegiados=set(), incompatibles=pares
        )


def test_rechaza_un_rol_actual_fuera_del_catalogo():
    with pytest.raises(HTTPException) as exc:
        politica().requiere_aprobacion(["ADMIN"], ["ANTERIOR"], ["CAJERO"])
    assert exc.value.status_code == 409
    assert cast(dict[str, str], exc.value.detail)["code"] == "ROLES_DESINCRONIZADOS"


def test_nivel_auditado_usa_roles_vigentes_y_no_infiere_sin_configuracion(monkeypatch):
    from types import SimpleNamespace

    ajustes = SimpleNamespace(e104_politica_roles=politica().model_dump_json())
    monkeypatch.setattr(politica_roles, "get_settings", lambda: ajustes)

    assert politica_roles.nivel_auditado(("ASESOR", "AUDITOR")) == 4
    assert politica_roles.nivel_auditado(("sin-nivel",)) is None
    ajustes.e104_politica_roles = None
    assert politica_roles.nivel_auditado(("AUDITOR",)) is None


def test_configuracion_global(monkeypatch):
    import json
    from unittest.mock import MagicMock

    from app.core.config.settings import get_settings
    from app.core.database import db
    from app.modules.parametros import general

    cfg = get_settings().model_copy(update={"cooperativa_db_server": "lab"})
    monkeypatch.setattr(politica_roles, "get_settings", lambda: cfg)
    monkeypatch.setattr(db, "get_engine", lambda _: MagicMock())
    datos = {
        "activa": True,
        "permiso": "qa:roles",
        "politica": politica().model_dump(mode="json"),
        "recuperar_correo": False,
    }
    monkeypatch.setattr(general, "valor", lambda *_: json.dumps(datos))
    assert cfg.e104_politica_roles_activa
    datos["permiso"] = ""
    with pytest.raises(HTTPException):
        politica_roles.institucional()
