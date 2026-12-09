from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.modules.creditos import refinanciacion as revision
from app.modules.creditos import refinanciacion_api
from tests.sesion import simular_sesion, usuario_con_roles

FECHA = date(2026, 12, 9)


def _conexion(situacion):
    conn = Mock()
    credito = SimpleNamespace(
        IdCliente=4,
        IdSolicitud=12,
        Estado="Vigente",
        FechaDesembolso=FECHA,
        IdSituacion=7,
        IdTipoCredito=2,
        IdSubProducto=5,
        SistemaAmortizacion="FRANCES",
    )
    conn.execute.side_effect = [
        Mock(**{"one_or_none.return_value": credito}),
        Mock(**{"one_or_none.return_value": situacion}),
    ]
    return conn


@pytest.mark.parametrize("situacion", [None, 7, 9])
def test_no_reutiliza_evaluacion_original_ni_la_ultima_revision(situacion):
    datos = SimpleNamespace(IdSituacion=situacion) if situacion is not None else None
    with pytest.raises(HTTPException, match="SITUACION_FINANCIERA_NUEVA_REQUERIDA"):
        revision.cotizar(
            _conexion(datos),
            credito=1,
            agencia="001",
            fecha=FECHA,
            tipo=revision.TipoRevision.REFINANCIACION,
            plazo=6,
            capitalizar_interes=False,
            ultima_situacion=9,
        )


@pytest.mark.parametrize("capitalizar", [False, True])
def test_usa_interes_vencido_y_evalua_cuota_maxima(monkeypatch, capitalizar):
    situacion = SimpleNamespace(IdSituacion=10, CapacidadPago=Decimal(600))
    liquidacion = SimpleNamespace(
        total_exigible_vencido=Decimal(35),
        capital_pendiente=Decimal(100),
        interes_vencido=Decimal(5),
    )
    simular = Mock(
        return_value=SimpleNamespace(
            plan=[
                SimpleNamespace(valor=Decimal(10)),
                SimpleNamespace(valor=Decimal(20)),
            ]
        )
    )
    validar = Mock()
    monkeypatch.setattr(revision, "_validar_maximo", Mock())
    monkeypatch.setattr(
        revision, "calcular_liquidacion", Mock(return_value=liquidacion)
    )
    monkeypatch.setattr(revision.service, "simular", simular)
    monkeypatch.setattr(
        revision.pagos,
        "_cuotas_exigibles",
        Mock(
            return_value=[
                SimpleNamespace(vencimiento=date(2026, 12, 8), total=Decimal(35))
            ]
        ),
    )
    monkeypatch.setattr(revision.resolucion, "_validar_capacidad", validar)
    conn = _conexion(situacion)
    propuesta = revision.cotizar(
        conn,
        credito=1,
        agencia="001",
        fecha=FECHA,
        tipo=revision.TipoRevision.REESTRUCTURACION,
        plazo=6,
        capitalizar_interes=capitalizar,
    )
    interes = Decimal(5 if capitalizar else 0)
    assert propuesta.interes_capitalizado == interes
    assert simular.call_args.args[1].monto == Decimal(100) + interes
    validar.assert_called_once_with(conn, Decimal(20), Decimal(600), FECHA)


def test_rechaza_cuando_alcanza_maximo_configurado(monkeypatch):
    conn = Mock()
    conn.execute.return_value.scalar_one.return_value = 2
    monkeypatch.setattr(revision, "valor", Mock(return_value=2))
    with pytest.raises(HTTPException, match="MAX_REFINANCIACIONES_ALCANZADO"):
        revision._validar_maximo(conn, 12, FECHA)
    assert conn.execute.call_args.args[1] == {"solicitud": 12}


def test_cotizacion_exige_permiso_explicito():
    app = FastAPI()
    app.include_router(refinanciacion_api.router)
    asesor = replace(usuario_con_roles("ASESOR"), id_agencia="001")
    simular_sesion(app, asesor)
    with TestClient(app) as cliente:
        respuesta = cliente.post(
            "/creditos/7/refinanciaciones/cotizacion",
            json={"tipo": "Refinanciacion", "plazoMeses": 12},
        )
    assert respuesta.status_code == 403
