"""Criterios E6-09 y límites de autorización del productor de redenciones."""

from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Connection

from app.core.database.db import cooperativa
from app.core.security.auth import usuario_actual
from app.main import app
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.cuentas import aportes, aportes_pago
from app.modules.cuentas import aportes_repository as repo
from tests.sesion import usuario_con_roles

FECHA = date(2026, 12, 8)
OBJETIVO = Objetivo("Cuenta", "501", "001")


def _detalle(error: HTTPException) -> dict:
    detalle = error.detail
    assert isinstance(detalle, dict)
    return detalle


@pytest.fixture
def conn():
    return Mock(spec=Connection)


@pytest.fixture
def cuenta(monkeypatch):
    datos = {
        "IdCuenta": 501,
        "IdCliente": 100,
        "Estado": "Activa",
        "EstadoCliente": "Activo",
        "ProductoActivo": True,
        "Saldo": Decimal("100.00"),
        "SaldoRetenido": Decimal("0.00"),
        "MontoAperturaAplicado": Decimal("20.00"),
        "TipoCliente": "Natural",
        "IdSubProducto": 9,
    }
    monkeypatch.setattr(repo, "cuenta", Mock(return_value=datos))
    monkeypatch.setattr(repo, "redencion", Mock(return_value=None))
    monkeypatch.setattr(repo, "retenciones_activas", Mock(return_value=False))
    monkeypatch.setattr(aportes, "fecha_contable", Mock(return_value=FECHA))
    monkeypatch.setattr(aportes, "_deudas", Mock(return_value=Decimal(0)))
    monkeypatch.setattr(
        aportes.general,
        "valor",
        Mock(return_value=[]),
    )
    return datos


def test_tope_usa_cierre_mensual_institucional(conn, cuenta, monkeypatch):
    monkeypatch.setattr(repo, "cierre_anterior", Mock(return_value=(2026, 11)))
    balance = Mock(
        return_value={
            "cuentas": [
                {"codigo_cuenta": "3103", "saldo_final": Decimal("3000.00")},
            ]
        }
    )
    monkeypatch.setattr(aportes.libros, "balance_comprobacion", balance)
    monkeypatch.setattr(aportes.general, "valor", Mock(return_value=Decimal(5)))
    aportes.validar_aporte(conn, 501, "001", Decimal("50.00"), FECHA)
    with pytest.raises(HTTPException) as error:
        aportes.validar_aporte(conn, 501, "001", Decimal("50.01"), FECHA)
    assert error.value.status_code == 422
    assert _detalle(error.value)["code"] == "TOPE_APORTES_EXCEDIDO"
    assert _detalle(error.value)["bloqueos"] == ["Monto permitido: USD 50.00"]
    balance.assert_called_with(conn, date(2026, 11, 1), date(2026, 11, 30), None, 4)


def test_primer_aporte_debe_alcanzar_minimo(conn, cuenta, monkeypatch):
    cuenta["Estado"] = "PendienteDeposito"
    cuenta["Saldo"] = Decimal("0.00")
    monkeypatch.setattr(aportes, "_tope", Mock(return_value=Decimal("150.00")))
    with pytest.raises(HTTPException) as error:
        aportes.validar_aporte(conn, 501, "001", Decimal("19.99"), FECHA)
    assert _detalle(error.value)["code"] == "MONTO_BAJO_APERTURA"
    aportes.validar_aporte(conn, 501, "001", Decimal("20.00"), FECHA)


def test_liquidacion_rechaza_productos_vinculados(conn, cuenta, monkeypatch):
    monkeypatch.setattr(aportes.general, "valor", Mock(return_value=["CRE001"]))
    vinculados = Mock(return_value=True)
    monkeypatch.setattr(repo, "producto_vinculado", vinculados)
    with pytest.raises(HTTPException) as error:
        aportes.AprobarLiquidacion().preparar(
            conn, OBJETIVO, {"causa": "Exclusion"}, FECHA
        )
    assert error.value.status_code == 409
    assert _detalle(error.value)["code"] == "CLIENTE_CON_PRODUCTOS"
    vinculados.assert_called_once_with(conn, 100, ["CRE001"])


def test_aprobacion_guarda_neto_en_servidor(conn, cuenta, monkeypatch):
    monkeypatch.setattr(aportes, "_deudas", Mock(return_value=Decimal("10.00")))
    guardar = Mock()
    monkeypatch.setattr(repo, "guardar_redencion", guardar)
    operacion = registro_inicial().obtener(aportes.CODIGO, "Cuenta")
    assert operacion.permiso_aprobacion == "cuentas:aprobar"
    assert not operacion.solicitud_directa
    propuesta = {"causa": "Exclusion"}
    plan = operacion.manejador.preparar(conn, OBJETIVO, propuesta, FECHA)
    assert plan.despues["montoNeto"] == "90.00"
    operacion.manejador.aplicar(conn, OBJETIVO, propuesta, "asesor", 9)
    guardar.assert_called_once_with(
        conn, 501, 9, "Exclusion", Decimal("100.00"), Decimal("10.00"), FECHA
    )


def test_pago_voluntario_requiere_asamblea(conn, cuenta, monkeypatch):
    monkeypatch.setattr(repo, "bloquear_anio", Mock())
    monkeypatch.setattr(
        repo, "redencion", Mock(return_value={"Causa": "RetiroVoluntario"})
    )
    monkeypatch.setattr(repo, "fecha_asamblea", Mock(return_value=None))
    with pytest.raises(HTTPException) as error:
        aportes.preparar_pago(conn, 501, "001", FECHA)
    assert error.value.status_code == 409
    assert _detalle(error.value)["code"] == "BALANCES_NO_APROBADOS"


def test_asignacion_reparte_el_remanente_anual(conn, monkeypatch):
    monkeypatch.setattr(repo, "bloquear_anio", Mock())
    monkeypatch.setattr(repo, "fecha_asamblea", Mock(return_value=FECHA))
    monkeypatch.setattr(
        repo,
        "asignaciones_pendientes",
        Mock(
            return_value=[
                {"IdRedencion": 1, "Pendiente": Decimal("100.00")},
                {"IdRedencion": 2, "Pendiente": Decimal("300.00")},
            ]
        ),
    )
    monkeypatch.setattr(repo, "total_anual", Mock(return_value=Decimal("100.00")))
    monkeypatch.setattr(aportes, "_tope", Mock(return_value=Decimal("300.00")))
    monkeypatch.setattr(aportes.general, "valor", Mock(return_value=True))
    guardar = Mock()
    monkeypatch.setattr(repo, "guardar_asignaciones", guardar)
    respuesta = aportes.asignar_redenciones(conn, FECHA)
    assert respuesta.asignado == Decimal("200.00")
    guardar.assert_called_once_with(
        conn,
        [
            {"redencion": 1, "anio": 2026, "monto": Decimal("50.00")},
            {"redencion": 2, "anio": 2026, "monto": Decimal("150.00")},
        ],
    )


def test_fallecimiento_autoriza_todo_lo_pendiente(conn, cuenta, monkeypatch):
    monkeypatch.setattr(repo, "bloquear_anio", Mock())
    monkeypatch.setattr(
        repo,
        "redencion",
        Mock(
            return_value={
                "IdRedencion": 17,
                "Causa": "Fallecimiento",
                "MontoNeto": Decimal("100.00"),
                "MontoPagado": Decimal(0),
                "MontoDeudas": Decimal(0),
            }
        ),
    )
    pago = aportes.preparar_pago(conn, 501, "001", FECHA)
    assert pago.monto == Decimal("100.00")
    assert not pago.sujeto_a_tope


def test_montos_y_agencia_no_son_campos_editables():
    with pytest.raises(ValidationError):
        aportes.SolicitarLiquidacion.model_validate(
            {"causa": "Exclusion", "montoNeto": 1}
        )
    with pytest.raises(ValidationError):
        aportes_pago.RedimirEnAhorro.model_validate({"idCuentaDestino": "12"})
    with pytest.raises(ValidationError):
        aportes.RegistrarAsamblea.model_validate(
            {"anioEjercicio": 2025, "fechaAprobacion": 1234}
        )


@pytest.mark.parametrize("rol", ["AUDITOR", "CAJERO"])
def test_endpoint_escritura_rechaza_roles_sin_acceso(rol, conn, monkeypatch):
    monkeypatch.setitem(
        app.dependency_overrides, usuario_actual, lambda: usuario_con_roles(rol)
    )
    monkeypatch.setitem(app.dependency_overrides, cooperativa, lambda: conn)
    resultado = TestClient(app).post(
        "/api/v1/cuentas/501/liquidacion-aportes", json={"causa": "Exclusion"}
    )
    assert resultado.status_code == 403


def test_repositorio_acota_la_cuenta_a_la_agencia(conn):
    conn.execute.return_value.mappings.return_value.first.return_value = None
    with pytest.raises(HTTPException) as error:
        repo.cuenta(conn, 501, "002")
    assert error.value.status_code == 404
    sql, parametros = conn.execute.call_args.args
    assert "c.IdAgencia=:agencia" in str(sql)
    assert parametros == {"cuenta": 501, "agencia": "002"}


def test_reintento_recupera_el_abono_sin_nuevo_pago(conn, monkeypatch):
    from app.core.security.operador import RegistroAuditado
    from app.modules.transacciones.contabilidad_ventanilla import ConfiguracionCanal

    conn.execute.return_value.scalar_one_or_none.return_value = 7
    monkeypatch.setattr(
        aportes_pago,
        "configuracion_canal",
        Mock(
            return_value=ConfiguracionCanal("400000", aportes_pago.PLANTILLA, "", "RED")
        ),
    )
    monkeypatch.setattr(
        aportes_pago.repository,
        "buscar_por_clave",
        Mock(
            return_value={
                "TipoTransaccion": aportes_pago.TIPO,
                "IdCuenta": 501,
                "IdAgencia": "001",
                "IdTransaccion": 9,
            }
        ),
    )
    recuperar = Mock(return_value='{"numeroComprobante":"RED-001","monto":"100.00"}')
    monkeypatch.setattr(aportes_pago.idempotencia, "recuperar", recuperar)
    preparar = Mock()
    monkeypatch.setattr(aportes, "preparar_pago", preparar)
    resultado = aportes_pago.pagar_en_ahorro(
        conn, 501, 502, "001", 10, "clave_abc", "", RegistroAuditado()
    )
    assert resultado.numero_comprobante == "RED-001"
    preparar.assert_not_called()
    assert recuperar.call_args.args[:2] == (conn, 9)
