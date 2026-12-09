from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException, Request, Response

from app.modules.creditos import pagos_api
from app.modules.transacciones.sistema import ResultadoSistema
from tests.sesion import USUARIO


class Resultado:
    def __init__(self, *, valor=None, filas=()):
        self.valor = valor
        self.filas = list(filas)

    def scalar_one_or_none(self):
        return self.valor

    def mappings(self):
        return self

    def all(self):
        return self.filas


def _request() -> Request:
    return cast(Request, Mock(scope={"client": ("127.0.0.1", 1234)}))


def test_pago_api_aplica_el_resultado_y_no_cachea(monkeypatch):
    conn = Mock()
    conn.begin.return_value.__enter__ = Mock(return_value=None)
    conn.begin.return_value.__exit__ = Mock(return_value=False)
    conn.execute.side_effect = [
        Resultado(valor=4),
        Resultado(
            filas=[
                {
                    "id_cuota": 8,
                    "numero_cuota": 1,
                    "capital": Decimal(8),
                    "interes": Decimal(2),
                    "seguros": Decimal(0),
                    "impuestos": Decimal(0),
                    "mora": Decimal(0),
                    "total": Decimal(10),
                    "estado_credito": "Cancelado",
                }
            ]
        ),
    ]
    aplicado = ResultadoSistema(
        id_transaccion=30,
        numero_comprobante="PG-30",
        tipo_transaccion="Pago_Credito",
        estado="APLICADA",
        codigo_respuesta="00",
        monto=Decimal(10),
        comision=Decimal(0),
    )
    monkeypatch.setattr(pagos_api, "exigir_agencia", lambda _usuario: "001")
    monkeypatch.setattr(pagos_api, "exigir_agencia_autorizada", lambda _u, a: a)
    monkeypatch.setattr(pagos_api, "exigir_id_interno", lambda _id: 5)
    ejecutar = Mock(return_value=(aplicado, False))
    monkeypatch.setattr(pagos_api.pagos, "ejecutar_pago", ejecutar)
    response = Response()

    resultado = pagos_api.pagar_cuota(
        9,
        pagos_api.PagoRequest(id_cuenta_origen=10, monto=Decimal(10)),
        conn,
        USUARIO,
        _request(),
        response,
        "idemp-001",
    )

    assert resultado.id_transaccion == 30
    assert resultado.aplicaciones[0].total == Decimal(10)
    assert resultado.credito_cancelado
    assert response.headers["Cache-Control"] == "no-store"
    assert ejecutar.call_args.kwargs["canal"] == 4


def test_pago_api_rechaza_falta_de_canal_sis(monkeypatch):
    conn = Mock()
    conn.execute.return_value = Resultado(valor=None)
    conn.begin.return_value.__enter__ = Mock(return_value=None)
    conn.begin.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(pagos_api, "exigir_agencia", lambda _usuario: "001")
    monkeypatch.setattr(pagos_api, "exigir_agencia_autorizada", lambda _u, a: a)
    monkeypatch.setattr(pagos_api, "exigir_id_interno", lambda _id: 5)

    with pytest.raises(HTTPException) as error:
        pagos_api.pagar_cuota(
            9,
            pagos_api.PagoRequest(id_cuenta_origen=10, monto=Decimal(10)),
            conn,
            USUARIO,
            _request(),
            Response(),
            "idemp-001",
        )

    assert error.value.status_code == 409
    assert cast(dict[str, str], error.value.detail)["code"] == "CANAL_NO_DISPONIBLE"


def test_pago_api_no_reporta_pago_si_no_recupera_aplicaciones(monkeypatch):
    conn = Mock()
    conn.execute.side_effect = [Resultado(valor=4), Resultado()]
    conn.begin.return_value.__enter__ = Mock(return_value=None)
    conn.begin.return_value.__exit__ = Mock(return_value=False)
    aplicado = ResultadoSistema(
        id_transaccion=30,
        numero_comprobante="PG-30",
        tipo_transaccion="Pago_Credito",
        estado="APLICADA",
        codigo_respuesta="00",
        monto=Decimal(10),
        comision=Decimal(0),
    )
    monkeypatch.setattr(pagos_api, "exigir_agencia", lambda _usuario: "001")
    monkeypatch.setattr(pagos_api, "exigir_agencia_autorizada", lambda _u, a: a)
    monkeypatch.setattr(pagos_api, "exigir_id_interno", lambda _id: 5)
    monkeypatch.setattr(
        pagos_api.pagos, "ejecutar_pago", Mock(return_value=(aplicado, False))
    )

    with pytest.raises(HTTPException) as error:
        pagos_api.pagar_cuota(
            9,
            pagos_api.PagoRequest(id_cuenta_origen=10, monto=Decimal(10)),
            conn,
            USUARIO,
            _request(),
            Response(),
            "idemp-001",
        )

    assert error.value.status_code == 503
    assert cast(dict[str, str], error.value.detail)["code"] == "PAGO_NO_RECUPERABLE"


def test_cotizacion_cancelacion_no_calcula_si_la_cuenta_no_esta_autorizada(monkeypatch):
    conn = Mock()
    conn.begin.return_value.__enter__ = Mock(return_value=None)
    conn.begin.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(pagos_api, "exigir_agencia", lambda _usuario: "001")
    monkeypatch.setattr(pagos_api, "exigir_agencia_autorizada", lambda _u, a: a)
    monkeypatch.setattr(pagos_api.configuracion, "fecha_contable", Mock())
    datos_credito = Mock(side_effect=HTTPException(status_code=409))
    monkeypatch.setattr(pagos_api.pagos, "_datos_credito", datos_credito)
    calcular = Mock()
    monkeypatch.setattr(pagos_api.pagos, "calcular_liquidacion", calcular)

    with pytest.raises(HTTPException) as error:
        pagos_api.previsualizar_cancelacion(9, conn, USUARIO, Response(), 10)

    assert error.value.status_code == 409
    datos_credito.assert_called_once_with(conn, 9, "001", 10)
    calcular.assert_not_called()
