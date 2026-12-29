from dataclasses import replace
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.security.auth import usuario_actual
from app.main import app
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.contratos import Aprobacion
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio
from app.modules.auth import agencias
from app.modules.contabilidad import corte_workos
from tests.sesion import usuario_con_roles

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


@pytest.mark.parametrize("matriz", [True, False])
def test_admin_sin_contador_consulta_corte_solo_en_matriz(
    monkeypatch, matriz, eventos_auditados
):
    administrador = replace(actor, roles=("ADMIN",), permisos=frozenset())
    usuario = replace(usuario_con_roles("ADMIN"), permisos=())
    monkeypatch.setitem(app.dependency_overrides, usuario_actual, lambda: usuario)
    monkeypatch.setitem(
        app.dependency_overrides, corte_workos.cola_api.actual, lambda: administrador
    )
    monkeypatch.setitem(
        app.dependency_overrides, corte_workos.cola_api.servicio, lambda: MagicMock()
    )
    monkeypatch.setattr(agencias, "es_matriz_activa", lambda _: matriz)
    motor = MagicMock()
    monkeypatch.setattr(corte_workos, "motor_corte", lambda: motor)
    monkeypatch.setattr(corte_workos, "_consultar_contexto", lambda *_: {})
    monkeypatch.setattr(
        corte_workos,
        "_desglosar",
        lambda _: {
            "idAgencia": "001",
            "idFechaContable": 1,
            "fechaContable": "2026-12-18",
            "fechaCaptura": "2026-12-18T09:00:00",
            "libro110105": "0",
            "libro210135": "0",
            "lineasSinMapeo": 0,
            "auxiliares": [],
            "custodios": [],
        },
    )
    id_plan = uuid4()
    leer = MagicMock(
        return_value=corte_workos.Manifiesto(
            id_plan=id_plan,
            contenido="{}",
            hash_plan="A" * 64,
            version_objetivo="01",
        )
    )
    monkeypatch.setattr(corte_workos, "operar", leer)
    ruta = "/api/v1/contabilidad/cortes-e201"
    cliente = TestClient(app)
    assert cliente.get(f"{ruta}/contexto").status_code == (200 if matriz else 403)
    respuesta = cliente.get(f"{ruta}/{id_plan}")
    assert respuesta.status_code == (200 if matriz else 403)
    if matriz:
        assert respuesta.json()["hashPlan"] == "A" * 64
        leer.assert_called_once_with("VER", usuario, id_plan, administrador)
        assert any(
            e.accion == "APR_HISTORIAL_CONSULTA" and e.id_registro == str(id_plan)
            for e in eventos_auditados
        )
    else:
        leer.assert_not_called()
        motor.connect.assert_not_called()


def test_admin_con_permiso_explicito_no_prepara_sin_contador(monkeypatch):
    administrador = replace(actor, roles=("ADMIN",))
    usuario = replace(usuario_con_roles("ADMIN"), permisos=tuple(actor.permisos))
    servicio = Servicio(MagicMock(), MagicMock(), registro_inicial())
    monkeypatch.setitem(app.dependency_overrides, usuario_actual, lambda: usuario)
    monkeypatch.setitem(
        app.dependency_overrides, corte_workos.cola_api.actual, lambda: administrador
    )
    monkeypatch.setitem(
        app.dependency_overrides, corte_workos.cola_api.servicio, lambda: servicio
    )
    monkeypatch.setattr(agencias, "es_matriz_activa", lambda _: True)
    congelar = MagicMock()
    monkeypatch.setattr(corte_workos, "_congelar", congelar)
    respuesta = TestClient(app).post(
        "/api/v1/contabilidad/cortes-e201",
        headers={"Idempotency-Key": "admin-qa-01"},
        json={"controlesFisicos": [], "evidenciaConciliacion": "MAYOR-QA"},
    )
    assert respuesta.status_code == 403
    congelar.assert_not_called()


def test_supervision_admin_lee_cortes_aprobados_sin_sumarlos_a_su_bandeja(monkeypatch):
    from app.modules.aprobaciones import lecturas

    seguridad, cooperativa = MagicMock(), MagicMock()
    seg = seguridad.connect.return_value.__enter__.return_value
    seg.execute.return_value.mappings.return_value.all.return_value = []
    seg.execute.return_value.mappings.return_value.first.return_value = None
    administrador = replace(actor, roles=("ADMIN",), permisos=frozenset())
    servicio = Servicio(seguridad, cooperativa, registro_inicial())
    monkeypatch.setattr(lecturas.general, "valor", lambda *_: 3)
    lecturas.listar(servicio, administrador, "aprobadas", 1, 20, ver_corte=True)
    # La primera consulta es la de encargos vigentes (PAR-I06)
    listado, pendientes = [
        llamada.args[1]
        for llamada in seg.execute.call_args_list
        if "bandeja" in llamada.args[1]
    ]
    assert op.codigo in listado["codigos"]
    assert op.codigo not in pendientes["codigos"]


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
    con_contexto: list[object] = []
    monkeypatch.setattr(corte_workos, "instalar_contexto", con_contexto.append)
    corte_workos.motor_corte.cache_clear()
    url = corte_workos.motor_corte()
    corte_workos.motor_corte.cache_clear()
    assert con_contexto == [url]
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


def test_manifiesto_institucional_usa_saldos_del_sistema_y_controles_fisicos():
    contexto = corte_workos.ContextoPreparacion.model_validate(
        {
            "idAgencia": "001",
            "idFechaContable": 20,
            "fechaContable": "2026-12-17",
            "fechaCaptura": "2026-12-17T12:00:00",
            "libro110105": "50.00",
            "libro210135": "30.00",
            "lineasSinMapeo": 0,
            "auxiliares": [
                {
                    "codigoAuxiliar": codigo,
                    "saldoContable": "0",
                    "saldoOperativo": saldo,
                    "saldoOrigenMapeado": saldo if codigo.startswith("21") else None,
                }
                for codigo, saldo in (
                    ("11010505", "50"),
                    ("11010510", "0"),
                    ("11010515", "0"),
                    ("21013505", "10"),
                    ("21013510", "20"),
                )
            ],
            "custodios": [
                {
                    "codigoAuxiliar": "11010505",
                    "idCustodio": "BOVEDA:1",
                    "nombre": "Bóveda General",
                    "saldoOperativo": "50",
                }
            ],
        }
    )
    datos = corte_workos.PreparacionCorte.model_validate(
        {
            "controlesFisicos": [
                {
                    "codigoAuxiliar": "11010505",
                    "idCustodio": "BOVEDA:1",
                    "monto": "50.00",
                    "fuente": "Arqueo",
                    "evidencia": "ACTA-01",
                }
            ],
            "evidenciaConciliacion": "MAYOR-001",
        }
    )
    manifiesto = corte_workos._contenido_institucional(datos, contexto)
    assert UUID(manifiesto["IdCorte"]).version == 4
    assert manifiesto["FechaCorte"] == "2026-12-17"
    assert manifiesto["Controles"][0]["Evidencia"] == "ACTA-01"
    assert Decimal(manifiesto["DiferenciasControlFisico"]["11010505"]) == 0
    assert Decimal(manifiesto["ConciliacionAhorro"]["OperativoPN"]) == 10
    assert Decimal(manifiesto["ConciliacionAhorro"]["OperativoPJ"]) == 20
    contexto.lineas_sin_mapeo = 1
    with pytest.raises(HTTPException, match="CORTE_NO_CONCILIADO"):
        corte_workos._contenido_institucional(datos, contexto)
