from dataclasses import replace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.contratos import Aprobacion
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio
from app.modules.contabilidad import corte_workos

op = corte_workos.OPERACION_CORTE
actor = Actor(
    "a",
    "org",
    "A",
    11,
    ("CONTADOR",),
    frozenset({"con-reclasificacion-preparar", "con-reclasificacion-aprobar"}),
    (),
)


@pytest.mark.parametrize(
    "roles,permiso,aceptado",
    [
        (("ADMIN",), True, False),
        (("CONTADOR",), False, False),
        (("CONTADOR",), True, True),
        (("ADMIN", "CONTADOR"), True, True),
    ],
)
def test_rol_y_permiso(roles, permiso, aceptado):
    usuario = replace(
        actor, roles=roles, permisos=actor.permisos if permiso else frozenset()
    )
    assert op.permite_aprobar(usuario) == aceptado
    objetivo = Objetivo(op.tipo_objetivo, str(uuid4()), None)
    if aceptado:
        Servicio.puede_solicitar(usuario, op, objetivo)
    else:
        with pytest.raises(HTTPException):
            Servicio.puede_solicitar(usuario, op, objetivo)


@pytest.mark.parametrize("sujeto,interno", [("a", 12), ("b", 11)])
def test_autoaprobacion_bloqueada(monkeypatch, sujeto, interno):
    servicio = Servicio(MagicMock(), MagicMock(), registro_inicial())
    monkeypatch.setattr(
        "app.modules.aprobaciones.servicio.repo.obtener",
        lambda *_: {
            "IdAgencia": None,
            "SolicitadoPor": sujeto,
            "IdInternoSolicitante": interno,
        },
    )
    monkeypatch.setattr(servicio, "_intento_propio", MagicMock())
    with pytest.raises(HTTPException) as error:
        servicio.aprobar(actor, 1, "ok", ContextoAuditoria(), hash_plan="A" * 64)
    assert error.value.status_code == 403


def test_contrato_central():
    assert not op.solicitud_directa
    assert op.solicitud_correlacionada
    with pytest.raises(ValidationError):
        Aprobacion.model_validate({"hashPlan": "A" * 64, "aprobador": 11})
    with pytest.raises(ValidationError):
        Aprobacion.model_validate({"hashPlan": "123"})


def test_motor_privado_msi(monkeypatch):
    from pydantic import SecretStr

    from app.core.config.settings import get_settings

    cliente = str(uuid4())
    cfg = get_settings().model_copy(
        update={
            "e201_servicio_sql_user": "msi:" + cliente,
            "e201_servicio_sql_password": SecretStr(""),
            "azure_client_id": "",
        }
    )
    monkeypatch.setattr(corte_workos, "get_settings", lambda: cfg)
    monkeypatch.setattr(corte_workos, "create_engine", lambda url, **kw: url)
    corte_workos.motor_corte.cache_clear()
    url = corte_workos.motor_corte()
    corte_workos.motor_corte.cache_clear()
    from typing import Any, cast

    cadena = str(cast(Any, url).query["odbc_connect"])
    assert cliente in cadena and "ActiveDirectoryMsi" in cadena and "PWD=" not in cadena
    monkeypatch.setattr(
        corte_workos,
        "get_settings",
        lambda: cfg.model_copy(update={"azure_client_id": cliente}),
    )
    with pytest.raises(HTTPException):
        corte_workos.motor_corte()
