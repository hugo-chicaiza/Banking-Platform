"""E7-10 · Pago en efectivo de la redención (unitarias; el flujo SQL está en
tests/integration/test_e710_sql_local.py)."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock, call

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.database.db import cooperativa
from app.core.security.auth import id_usuario_auditoria, usuario_actual
from app.main import app
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.registro import Objetivo
from app.modules.caja import aprobacion_monetaria, redenciones, service
from app.modules.caja.schemas import (
    Comprobante,
    RetiroVentanilla,
    TransferenciaVentanilla,
)
from app.modules.cuentas.aportes import PagoRedencion
from app.modules.transacciones import comprobantes, contabilidad_ventanilla, nucleo
from app.modules.transacciones.dependencias import DatosAsiento
from tests.sesion import usuario_con_roles

CUERPO = {
    "idCuenta": 3,
    "monto": "90.00",
    "registroUnico": "E710QA000101",
    "idClientePresentante": 19,
    "idRedencion": 41,
}
PAGO = PagoRedencion(41, 3, 19, 8, 2026, False, Decimal("90.00"))


def _detalle(error: HTTPException) -> dict:
    detalle = error.detail
    assert isinstance(detalle, dict)
    return detalle


def _adaptador(**cambios: object) -> redenciones.AdaptadorPagoRedencion:
    adaptador = redenciones.AdaptadorPagoRedencion(
        MagicMock(),
        usuario_con_roles("CAJERO"),
        7,
        55,
        RetiroVentanilla.model_validate(CUERPO | cambios),
        redenciones.TIPO,
        b"",
        "10.0.0.1",
    )
    adaptador.agencia = "001"
    return adaptador


@pytest.fixture
def e609(monkeypatch):
    monkeypatch.setattr(service.AdaptadorVentanilla, "validar", MagicMock())
    monkeypatch.setattr(
        redenciones,
        "obtener_por_id",
        MagicMock(return_value={"fecha": date(2026, 12, 11)}),
    )
    preparar = MagicMock(return_value=PAGO)
    monkeypatch.setattr(redenciones.certificados, "preparar_pago", preparar)
    return preparar


def _peticion() -> nucleo.Peticion:
    peticion = nucleo.Peticion(
        usuario_con_roles("CAJERO"), 7, "10.0.0.1", "E710QA000101", b""
    )
    peticion.id_fecha_contable = 20261211
    return peticion


def test_paga_solo_la_redencion_y_el_monto_autorizados(e609):
    conn = MagicMock()
    adaptador = _adaptador()
    adaptador.validar(conn, _peticion(), False)
    e609.assert_called_once_with(conn, 3, "001", date(2026, 12, 11))
    assert adaptador.pago == PAGO

    with pytest.raises(HTTPException) as error:
        _adaptador(idRedencion=42).validar(conn, _peticion(), False)
    assert _detalle(error.value)["code"] == "REDENCION_NO_COINCIDE"

    with pytest.raises(HTTPException) as error:
        _adaptador(monto="50.00").validar(conn, _peticion(), False)
    assert error.value.status_code == 422
    assert _detalle(error.value)["code"] == "MONTO_REDENCION_DISTINTO"
    assert _detalle(error.value)["bloqueos"] == ["Monto autorizado: USD 90.00"]

    with pytest.raises(HTTPException) as error:
        _adaptador().validar(conn, _peticion(), True)
    assert _detalle(error.value)["code"] == "CONFIGURACION_INCOMPLETA"


def test_rechazos_de_negocio_quedan_registrados():
    codigos = redenciones.AdaptadorPagoRedencion.codigos_rechazo
    assert {
        "REDENCION_NO_APROBADA",
        "REDENCION_NO_COINCIDE",
        "REDENCION_SIN_MONTO_AUTORIZADO",
        "MONTO_REDENCION_DISTINTO",
    } <= codigos
    assert redenciones.AdaptadorPagoRedencion.motivos_tolerados == frozenset(
        {"CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO"}
    )
    adaptador = _adaptador()
    assert not adaptador.ingreso
    assert adaptador.evento(redenciones.TIPO) == "CAJ_PAGO_REDENCION"
    assert service.FUNCION_VENTANILLA[redenciones.TIPO] == "FUNCION_CAJA_PAGO_REDENCION"


def test_confirma_el_pago_despues_del_efectivo(monkeypatch):
    orden = MagicMock()
    monkeypatch.setattr(
        service.AdaptadorVentanilla, "registrar_efectivo", orden.efectivo
    )
    monkeypatch.setattr(redenciones.certificados, "confirmar_pago", orden.confirmar)
    adaptador = _adaptador()
    conn, peticion = MagicMock(), _peticion()
    with pytest.raises(RuntimeError):
        adaptador.registrar_efectivo(conn, peticion, redenciones.TIPO, False, 70, 5)
    orden.confirmar.assert_not_called()

    orden.reset_mock()
    adaptador.pago = PAGO
    adaptador.registrar_efectivo(conn, peticion, redenciones.TIPO, False, 70, 5)
    assert orden.mock_calls == [
        call.efectivo(conn, peticion, redenciones.TIPO, False, 70, 5),
        call.confirmar(conn, PAGO, 70),
    ]


def test_redencion_contabiliza_con_su_familia_y_sale_como_retiro(monkeypatch):
    plantilla = MagicMock(return_value=6)
    monkeypatch.setattr(
        contabilidad_ventanilla, "contabilizar_por_plantilla", plantilla
    )
    deps = contabilidad_ventanilla.dependencias_pago_redencion(
        contabilidad_ventanilla.DependenciasNoConfiguradas()
    )
    assert isinstance(deps, contabilidad_ventanilla.DependenciasPagoRedencion)
    assert contabilidad_ventanilla._CATALOGO[redenciones.TIPO] == (
        "RETIRO",
        "APORTE_REDENCION_CAJA",
    )
    datos = MagicMock(spec=DatosAsiento)
    datos.tipo_transaccion, datos.tipo_operacion = redenciones.TIPO, "Normal"
    conn = MagicMock()
    assert deps.contabilizar(conn, datos) == 6
    plantilla.assert_called_once_with(conn, datos, "APORTE_REDENCION_CAJA")


def test_retiro_con_id_redencion_usa_el_adaptador_de_redencion(monkeypatch):
    conn = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    monkeypatch.setitem(app.dependency_overrides, id_usuario_auditoria, lambda: 1)
    monkeypatch.setitem(
        app.dependency_overrides, usuario_actual, lambda: usuario_con_roles("CAJERO")
    )
    comprobante = Comprobante(
        id_transaccion=90,
        numero_comprobante="VEN-90",
        tipo_transaccion=redenciones.TIPO,
        estado="Completada",
        codigo_respuesta="00",
        monto=Decimal(90),
        comision=Decimal(0),
        fecha_hora_sistema=datetime(2026, 12, 11, 10),
    )
    productor = MagicMock(return_value=(comprobante, False))
    monkeypatch.setattr(service, "operacion_ventanilla", productor)
    client = TestClient(app)
    ruta = "/api/v1/caja/jornadas/55/retiros"

    assert client.post(ruta, json=CUERPO).status_code == 201
    args, kwargs = productor.call_args
    assert args[7] == redenciones.TIPO
    assert kwargs["clase"] is redenciones.AdaptadorPagoRedencion
    assert isinstance(args[6], contabilidad_ventanilla.DependenciasPagoRedencion)

    sin_redencion = {k: v for k, v in CUERPO.items() if k != "idRedencion"}
    assert client.post(ruta, json=sin_redencion).status_code == 201
    args, kwargs = productor.call_args
    assert args[7] == "Retiro"
    assert kwargs["clase"] is None
    assert isinstance(args[6], contabilidad_ventanilla.DependenciasRetiro)


def test_la_transferencia_no_paga_redenciones():
    datos = {
        "idCuenta": 3,
        "monto": "10.00",
        "registroUnico": "E710QA000102",
        "idClientePresentante": 19,
        "numeroCuentaDestino": "AH000004",
    }
    assert TransferenciaVentanilla.model_validate(datos).id_redencion is None
    with pytest.raises(ValidationError, match="no paga redenciones"):
        TransferenciaVentanilla.model_validate(datos | {"idRedencion": 41})
    esquema = TransferenciaVentanilla.model_json_schema(by_alias=True)
    assert "idRedencion" not in esquema["properties"]
    assert (
        "idRedencion" in RetiroVentanilla.model_json_schema(by_alias=True)["properties"]
    )


def test_redencion_aprobada_se_aplica_con_su_productor(monkeypatch):
    usuario = replace(usuario_con_roles("CAJERO"), id_organizacion="org_e710")
    datos = RetiroVentanilla.model_validate(CUERPO)
    contenido = aprobacion_monetaria._contenido(usuario, datos, redenciones.TIPO, 1, "")
    actor = identidad.Actor(
        usuario.id_usuario, "org_e710", "Cajero", 1, ("CAJERO",), frozenset(), ("001",)
    )
    monkeypatch.setattr(identidad, "vigente", lambda *_: actor)
    productor = MagicMock()
    monkeypatch.setattr(redenciones, "pagar", productor)
    ventanilla = MagicMock()
    monkeypatch.setattr(service, "operacion_ventanilla", ventanilla)
    objetivo = Objetivo("OperacionVentanilla", "55:E710QA000101", "001")

    aprobacion_monetaria.Monetaria().aplicar(
        MagicMock(), objetivo, contenido, actor.sujeto, 72
    )

    ventanilla.assert_not_called()
    args, kwargs = productor.call_args
    assert args[2:5] == (1, 55, datos)
    assert isinstance(args[6], contabilidad_ventanilla.DependenciasPagoRedencion)
    assert kwargs == {"id_solicitud_aprobada": 72}


def test_comprobante_reimprime_el_pago_de_redencion():
    assert (
        comprobantes._OPERACIONES[redenciones.TIPO]
        == "Pago de redención de certificados"
    )
    assert redenciones.TIPO not in service.INGRESOS_VENTANILLA
