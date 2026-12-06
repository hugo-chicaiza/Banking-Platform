import json
import logging
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.config.logs import trace_id_actual
from app.core.database.db import cooperativa
from app.core.security import audit
from app.main import app
from app.modules.contabilidad import corte_workos, importaciones
from tests.sesion import simular_sesion, usuario_con_roles

BASE = "/api/v1/contabilidad"
TRACE = "seguridad-lab.contabilidad-01"
MARCADOR = "dato-ficticio-que-no-debe-registrarse"


@pytest.fixture
def cliente():
    conn = MagicMock()
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    try:
        yield TestClient(app), conn
    finally:
        app.dependency_overrides.clear()


def test_csv_correlacion_en_bandeja_y_log(cliente, monkeypatch, caplog):
    http, conn = cliente
    conn.execute.return_value.scalar_one.return_value = 17
    monkeypatch.setattr(importaciones, "_limite_filas", lambda _: 5000)
    monkeypatch.setattr(importaciones, "revisar_catalogo", lambda _, filas: filas)
    monkeypatch.setattr(
        importaciones,
        "leer_csv",
        lambda *_: [{"resultado": "Igual", "NombreCuenta": MARCADOR}],
    )
    monkeypatch.setattr(importaciones, "obtener", lambda *_: {"IdImportacion": 17})

    with caplog.at_level(logging.INFO):
        respuesta = http.post(
            f"{BASE}/cuentas/importaciones",
            content=MARCADOR,
            headers={
                "Content-Type": "text/csv",
                "X-Nombre-Archivo": f"{MARCADOR}.csv",
                "X-Request-Id": TRACE,
            },
        )

    assert respuesta.status_code == 201
    assert respuesta.headers["X-Request-Id"] == TRACE
    inserciones = [
        args[1]
        for args, _ in conn.execute.call_args_list
        if "INSERT Auditoria.EventoPendiente" in str(args[0])
    ]
    assert len(inserciones) == 1
    evento = json.loads(inserciones[0]["contenido"])
    assert evento["codigo"] == "CON_CATALOGO_CARGADO"
    assert evento["correlacion"] == TRACE
    assert evento["idObjetivo"] == "17"
    assert evento["cambios"] == {"filas": 1}
    assert MARCADOR not in inserciones[0]["contenido"]
    assert MARCADOR not in caplog.text
    accesos = [r for r in caplog.records if r.name == "app.peticiones"]
    assert len(accesos) == 1
    assert accesos[0].trace_id == TRACE
    conn.begin.return_value.__exit__.assert_called_once_with(None, None, None)


def test_fallo_de_bandeja_revierte_y_audita_con_la_misma_traza(
    cliente, monkeypatch, caplog
):
    http, conn = cliente
    monkeypatch.setattr(
        importaciones,
        "obtener",
        lambda *_: {"AplicadoPor": None, "FilasError": 0, "revision": []},
    )
    monkeypatch.setattr(importaciones, "revisar_catalogo", lambda _, filas: filas)

    def ejecutar(sql, parametros):
        if "INSERT Auditoria.EventoPendiente" in str(sql):
            raise SQLAlchemyError(MARCADOR)

    conn.execute.side_effect = ejecutar
    almacen = MagicMock()
    # Estas pruebas miran el INSERT; completar usuario y agencia tiene las suyas
    monkeypatch.setattr(
        audit,
        "completar",
        lambda _c, usuario, _s, agencia, _sesion=None: (usuario, agencia),
    )
    monkeypatch.setattr(
        audit, "_persistir", lambda evento: audit._insertar(almacen, evento)
    )

    with caplog.at_level(logging.INFO):
        respuesta = http.post(
            f"{BASE}/cuentas/importaciones/17/aplicar",
            headers={"X-Request-Id": TRACE},
        )

    assert respuesta.status_code == 500
    assert respuesta.json()["traceId"] == respuesta.headers["X-Request-Id"] == TRACE
    assert respuesta.json()["code"] == "ERROR_INTERNO"
    assert conn.begin.return_value.__exit__.call_args.args[0] is SQLAlchemyError
    almacen.execute.assert_called_once()
    registro = almacen.execute.call_args.args[1]
    assert registro["correlacion"] == TRACE
    assert registro["accion"] == "CON_CATALOGO_IMPORTADO"
    assert registro["resultado"] == "Fallido"
    assert MARCADOR not in repr(registro) + caplog.text + respuesta.text
    assert {
        r.trace_id
        for r in caplog.records
        if r.name in {"app.peticiones", "app.core.api.errors"}
    } == {TRACE}


def test_corte_audita_id_sin_comentario_ni_hash(cliente, monkeypatch, caplog):
    http, _ = cliente
    id_plan = "e92154e2-cd62-49a6-8fbd-c707dd06386b"
    hash_plan = "a" * 64

    def fallar(*_args, **kwargs):
        assert kwargs["correlacion"] == TRACE
        raise problema(409, "PLAN_NO_APROBABLE", "El plan ya fue aprobado.")

    operar = MagicMock(side_effect=[{"ok": True}])
    monkeypatch.setattr(corte_workos, "operar", operar)
    almacen = MagicMock()
    # Estas pruebas miran el INSERT; completar usuario y agencia tiene las suyas
    monkeypatch.setattr(
        audit,
        "completar",
        lambda _c, usuario, _s, agencia, _sesion=None: (usuario, agencia),
    )
    monkeypatch.setattr(
        audit, "_persistir", lambda evento: audit._insertar(almacen, evento)
    )

    with caplog.at_level(logging.INFO):
        respuesta = http.post(
            f"{BASE}/cortes-e201/{id_plan}/aprobaciones",
            json={"hashPlan": hash_plan, "comentario": MARCADOR},
            headers={"X-Request-Id": TRACE},
        )

    assert respuesta.status_code == 200
    assert respuesta.headers["X-Request-Id"] == TRACE
    assert operar.call_args.kwargs["correlacion"] == TRACE
    almacen.execute.assert_not_called()

    monkeypatch.setattr(corte_workos, "operar", fallar)
    respuesta = http.post(
        f"{BASE}/cortes-e201/{id_plan}/aprobaciones",
        json={"hashPlan": hash_plan, "comentario": MARCADOR},
        headers={"X-Request-Id": TRACE},
    )
    assert respuesta.status_code == 409
    assert respuesta.json()["traceId"] == TRACE
    almacen.execute.assert_called_once()
    registro = almacen.execute.call_args.args[1]
    assert registro["accion"] == "CON_CORTE_APROBADO"
    assert registro["resultado"] == "Fallido"
    assert registro["id_registro"] == id_plan
    assert registro["correlacion"] == TRACE
    assert all(
        valor not in repr(registro) + caplog.text for valor in (MARCADOR, hash_plan)
    )


@pytest.mark.parametrize("cabecera", [None, "id con espacios", "sk_test_000000000000"])
def test_fecha_valor_invalido_no_aparece_en_log(cliente, caplog, cabecera):
    http, _ = cliente
    with caplog.at_level(logging.INFO):
        respuesta = http.get(
            f"{BASE}/fechas-contables/{MARCADOR}",
            params={"q": MARCADOR},
            headers={"X-Request-Id": cabecera} if cabecera else {},
        )

    assert respuesta.status_code == 400
    traza = respuesta.headers["X-Request-Id"]
    UUID(traza)
    assert respuesta.json()["traceId"] == traza
    assert respuesta.json()["code"] == "FECHA_INVALIDA"
    assert MARCADOR not in caplog.text + respuesta.text
    if cabecera:
        assert cabecera not in caplog.text + respuesta.text
    assert trace_id_actual.get() == "-"
    accesos = [r for r in caplog.records if r.name == "app.peticiones"]
    assert len(accesos) == 1
    assert accesos[0].trace_id == traza
    assert f"{BASE}/fechas-contables/{{fecha}}" in accesos[0].getMessage()


@pytest.mark.parametrize(
    ("metodo", "ruta", "status"),
    [
        ("GET", f"{BASE}/ruta-no-existente", 404),
        ("PUT", "/api/v1/caja/jornadas/10/cierre", 405),
    ],
)
def test_error_de_enrutamiento_correlacionado(cliente, metodo, ruta, status):
    http, _ = cliente
    respuesta = http.request(metodo, ruta, headers={"X-Request-Id": TRACE})
    assert respuesta.status_code == status
    assert respuesta.json()["traceId"] == respuesta.headers["X-Request-Id"] == TRACE
    assert respuesta.json()["code"] == f"HTTP_{status}"
    if status == 405:
        assert "POST" in respuesta.headers["Allow"]
