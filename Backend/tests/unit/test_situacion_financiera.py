from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import cast
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.main import app
from app.modules.creditos import situacion
from tests.sesion import simular_sesion, usuario_con_roles

RUTA = "/api/v1/creditos/clientes/13/situacion-financiera"
CABECERA = {"Idempotency-Key": str(uuid4())}
ENTRADA = {
    "relacionLaboral": "DEPENDIENTE",
    "antiguedadLaboralMeses": 12,
    "ingresoMensual": "1000.00",
    "gastoMensual": "400.00",
    "cuotaDeudaExterna": "100.00",
}


@pytest.fixture
def recurso(monkeypatch):
    conn = MagicMock()
    registro = MagicMock()
    fecha = date(2026, 11, 29)
    datos = situacion.SituacionCreate.model_validate(ENTRADA).model_dump()
    fila = {
        **datos,
        "id_situacion": 7,
        "id_cliente": 13,
        "capacidad_pago": Decimal("500.00"),
        "fecha_declaracion": datetime(2026, 11, 29, 10),
        "vigente_hasta": date(2027, 5, 29),
        "enmascarada": False,
    }

    def ejecutar(sql, params):
        respuesta = MagicMock()
        if sql in (situacion._CLIENTE, situacion._CLIENTE_ESCRITURA):
            respuesta.scalar_one_or_none.return_value = (
                "Activo" if params["agencia"] == "001" else None
            )
        elif sql is situacion._REINTENTO:
            respuesta.mappings.return_value.one_or_none.return_value = None
        elif sql is situacion._VIGENTE:
            valores = fila.copy()
            if not params["ver"]:
                valores.update(dict.fromkeys([*datos, "capacidad_pago"]))
                valores["enmascarada"] = True
            respuesta.mappings.return_value.one_or_none.return_value = valores
        return respuesta

    conn.execute.side_effect = ejecutar
    contexto = MagicMock()
    contexto.return_value.__enter__.return_value = registro
    monkeypatch.setattr(situacion, "auditar", contexto)
    monkeypatch.setattr(situacion, "hoy", lambda: fecha)
    monkeypatch.setattr(situacion.general, "valor", lambda *_: 6)
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(
        app,
        replace(
            usuario_con_roles("ASESOR"),
            permisos=("cre-evaluacion", "cre-ver-financiero"),
        ),
    )
    try:
        yield TestClient(app), conn, registro
    finally:
        app.dependency_overrides.clear()


def test_registra_situacion_con_capacidad_y_auditoria(recurso):
    cliente, conn, registro = recurso
    respuesta = cliente.post(RUTA, json=ENTRADA, headers=CABECERA)
    assert respuesta.status_code == 201
    assert respuesta.headers["cache-control"] == "no-store"
    assert respuesta.json()["capacidadPago"] == "500.00"
    assert [llamada.args[0] for llamada in conn.execute.call_args_list] == [
        situacion._CLIENTE_ESCRITURA,
        situacion._REINTENTO,
        situacion._CERRAR,
        situacion._INSERTAR,
        situacion._VIGENTE,
    ]
    registro.confirmar.assert_called_once_with(conn, cambios={"reintento": False})


@pytest.mark.parametrize(
    "extra", [{"capacidadPago": "500.00"}, {"ingresoMensual": "-1.00"}]
)
def test_payload_invalido_no_escribe(recurso, extra):
    cliente, conn, _ = recurso
    respuesta = cliente.post(RUTA, json={**ENTRADA, **extra}, headers=CABECERA)
    assert respuesta.status_code == 400
    conn.execute.assert_not_called()


def test_enmascara_y_audita_lectura(recurso):
    cliente, conn, registro = recurso
    simular_sesion(app, usuario_con_roles("ASESOR"))
    respuesta = cliente.get(f"{RUTA}/vigente")
    assert respuesta.status_code == 200
    assert respuesta.headers["cache-control"] == "no-store"
    assert respuesta.json()["enmascarada"] is True
    for campo in (
        "ingresoMensual",
        "gastoMensual",
        "cuotaDeudaExterna",
        "capacidadPago",
    ):
        assert respuesta.json()[campo] is None
    registro.confirmar.assert_called_once_with(conn, cambios={"enmascarada": True})


def test_agencia_ajena_no_expone_datos(recurso):
    cliente, conn, registro = recurso
    simular_sesion(app, replace(usuario_con_roles("ASESOR"), id_agencia="002"))
    respuesta = cliente.get(f"{RUTA}/vigente")
    assert respuesta.status_code == 404
    conn.execute.assert_called_once_with(
        situacion._CLIENTE, {"cliente": 13, "agencia": "002"}
    )
    registro.confirmar.assert_not_called()


def test_no_escribe_sin_permiso_efectivo(recurso):
    cliente, conn, _ = recurso
    simular_sesion(app, replace(usuario_con_roles("ASESOR"), permisos=()))
    assert cliente.post(RUTA, json=ENTRADA, headers=CABECERA).status_code == 403
    conn.execute.assert_not_called()


def test_reintento_no_crea_version(recurso, monkeypatch):
    cliente, conn, registro = recurso
    monkeypatch.setattr(situacion, "_reintento", lambda *_: True)
    respuesta = cliente.post(RUTA, json=ENTRADA, headers=CABECERA)
    assert respuesta.status_code == 201
    assert [llamada.args[0] for llamada in conn.execute.call_args_list] == [
        situacion._CLIENTE_ESCRITURA,
        situacion._VIGENTE,
    ]
    registro.confirmar.assert_called_once_with(conn, cambios={"reintento": True})


def test_rechaza_peticion_sin_clave(recurso):
    cliente, conn, _ = recurso
    assert cliente.post(RUTA, json=ENTRADA).status_code == 400
    conn.execute.assert_not_called()


@pytest.mark.parametrize(
    ("modificaciones", "codigo"),
    [
        ({"actor": 2}, "IDEMPOTENCIA_CONFLICTIVA"),
        ({"gasto_mensual": Decimal("900.00")}, "IDEMPOTENCIA_CONFLICTIVA"),
        ({"es_vigente": False}, "DECLARACION_YA_REEMPLAZADA"),
        ({"vigente_hasta": date(2026, 11, 28)}, "DECLARACION_YA_REEMPLAZADA"),
    ],
)
def test_rechaza_reutilizar_clave_de_otra_declaracion(modificaciones, codigo):
    from fastapi import HTTPException

    conn = MagicMock()
    datos = situacion.SituacionCreate.model_validate(ENTRADA)
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        **datos.model_dump(),
        "actor": 1,
        "es_vigente": True,
        "vigente_hasta": date(2027, 5, 29),
        **modificaciones,
    }
    with pytest.raises(HTTPException) as error:
        situacion._reintento(
            conn, 13, CABECERA["Idempotency-Key"], 1, date(2026, 11, 29), datos
        )
    assert error.value.status_code == 409
    detalle = cast(dict[str, str], error.value.detail)
    assert detalle["code"] == codigo
