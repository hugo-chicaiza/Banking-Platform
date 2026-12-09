from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos import garantias_cancelacion, pagos
from app.modules.creditos.cartera_cancelacion import auxiliares_para_cancelacion
from app.modules.creditos.liquidacion import LiquidacionFecha


@pytest.mark.parametrize(("capital_pendiente", "conciliado"), [(89, False), (90, True)])
def test_cancelacion_concilia_auxiliares_del_desembolso_y_pagos(
    capital_pendiente: int, conciliado: bool
):
    conn = Mock()
    conn.execute.side_effect = [
        Mock(
            all=lambda: [
                SimpleNamespace(IdCuentaContable=1, Capital=Decimal(25)),
                SimpleNamespace(IdCuentaContable=2, Capital=Decimal(75)),
            ]
        ),
        Mock(all=lambda: [SimpleNamespace(IdTransaccion=50, Capital=Decimal(10))]),
        Mock(
            all=lambda: [
                SimpleNamespace(IdCuentaContable=1, Capital=Decimal(10)),
                SimpleNamespace(IdCuentaContable=3, Capital=Decimal(2)),
            ]
        ),
    ]

    if not conciliado:
        with pytest.raises(HTTPException) as error:
            auxiliares_para_cancelacion(conn, 35, Decimal(capital_pendiente))
        detalle = cast(object, error.value.detail)
        assert isinstance(detalle, dict)
        assert detalle["code"] == "CARTERA_CANCELACION_NO_CONCILIADA"
        return

    assert auxiliares_para_cancelacion(conn, 35, Decimal(capital_pendiente)) == {
        1: Decimal(15),
        2: Decimal(75),
    }


@pytest.mark.parametrize("capital_proyectado", [90, 91])
def test_cancelacion_usa_capital_futuro_sin_cobrar_rubros_futuros(
    monkeypatch, capital_proyectado
):
    corte = date(2026, 12, 8)
    d = Decimal
    vencida = pagos.CuotaPendiente(
        1,
        1,
        date(2026, 12, 7),
        d(10),
        d(3),
        d(1),
        d(2),
        (pagos.MoraPendiente(1, 1, d(1)),),
    )
    monkeypatch.setattr(pagos, "_cuotas_exigibles", lambda *_: (vencida,))
    conn = Mock()
    conn.execute.return_value.mappings.return_value = [
        {
            "IdCuota": 2,
            "Numero": 2,
            "Vencimiento": date(2027, 1, 7),
            "Capital": d(capital_proyectado),
        }
    ]
    liquidacion = LiquidacionFecha(
        id_credito=7,
        fecha_corte=corte,
        capital_pendiente=d(100),
        principal_vencido=d(10),
        interes_vencido=d(3),
        seguros_vencidos=d(1),
        impuestos_vencidos=d(2),
        mora_pendiente=d(1),
        total_exigible_vencido=d(17),
        interes_ordinario_no_vencido=d(1),
        total_cancelacion=d(108),
    )
    if capital_proyectado != 90:
        with pytest.raises(HTTPException) as error:
            pagos.distribuir_cancelacion(conn, liquidacion)
        assert error.value.status_code == 409
        return

    exigible, futuro = pagos.distribuir_cancelacion(conn, liquidacion)
    assert exigible.total == d(17)
    assert futuro.capital == d(90)
    assert futuro.interes == d(1)
    assert futuro.seguros == futuro.impuestos == 0
    assert exigible.total + futuro.total == liquidacion.total_cancelacion


def test_adaptador_cancelacion_rechaza_cotizacion_desactualizada(monkeypatch):
    from datetime import datetime

    conn = Mock()
    deps = Mock(pago=None)
    peticion = Mock(fecha_hora=datetime(2026, 12, 8), id_fecha_contable=1)
    monkeypatch.setattr(
        pagos.contabilidad_repo,
        "obtener_por_id",
        lambda *_: {"fecha": date(2026, 12, 8)},
    )
    monkeypatch.setattr(
        pagos,
        "preparar_cancelacion_total",
        lambda *_a, **_k: (None, Mock(monto=Decimal(108))),
    )
    adaptador = pagos.AdaptadorPago(
        deps, 7, 8, "001", Decimal(109), 4, cancelacion=True
    )

    with pytest.raises(HTTPException) as error:
        adaptador.validar(conn, peticion, ingreso=False)
    assert error.value.status_code == 409
    detalle = cast(object, error.value.detail)
    assert isinstance(detalle, dict)
    assert detalle["code"] == "COTIZACION_DESACTUALIZADA"
    assert deps.pago is None


def test_restitucion_usa_vinculo_exacto_del_garante():
    conn = Mock()
    conn.execute.side_effect = [
        Mock(all=lambda: [("CancelacionLiberaGarante", "900:13")]),
        Mock(rowcount=1),
    ]
    datos = {"IdSolicitud": 44, "IdRetencionGarantia": None, "GarantesLiberados": True}

    liberadas = garantias_cancelacion.preparar_restitucion(conn, 7, datos, 900)
    garantias_cancelacion.restituir(conn, liberadas, 901, 5)

    consulta, parametros = conn.execute.call_args.args
    assert "IdCreditoGarante=:garante" in str(consulta)
    assert parametros == {"solicitud": 44, "garante": 13}


def test_restitucion_rechaza_garantia_sin_evidencia_de_liberacion():
    conn = Mock()
    conn.execute.return_value.all.return_value = []
    datos = {"IdSolicitud": 44, "IdRetencionGarantia": None, "GarantesLiberados": True}

    with pytest.raises(HTTPException) as error:
        garantias_cancelacion.preparar_restitucion(conn, 7, datos, 900)

    assert error.value.status_code == 409
    assert conn.execute.call_count == 1


def test_garantia_rechaza_retencion_de_otra_solicitud(monkeypatch):
    conn = Mock()
    monkeypatch.setattr(
        garantias_cancelacion.retenciones, "cuenta", lambda *_: {"IdCuenta": 8}
    )
    monkeypatch.setattr(
        garantias_cancelacion.retenciones,
        "retencion",
        lambda *_: {
            "Origen": "Modulo",
            "ModuloOrigen": "Credito",
            "TipoRetencion": "GarantiaCredito",
            "ClaveEvento": "CRE-GARANTIA:45",
        },
    )
    datos = {"IdSolicitud": 44, "IdCuentaDesembolso": 8, "IdRetencionGarantia": 12}

    with pytest.raises(HTTPException) as error:
        garantias_cancelacion.liberar(conn, 7, datos, 900, 5)

    assert error.value.status_code == 409
    conn.execute.assert_not_called()
