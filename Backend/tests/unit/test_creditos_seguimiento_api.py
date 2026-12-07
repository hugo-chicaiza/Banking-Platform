from datetime import date
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException, Response

from app.modules.creditos import seguimiento_api
from tests.sesion import USUARIO


class Resultado:
    def __init__(self, *, fila=None, filas=()):
        self.fila = fila
        self.filas = list(filas)

    def mappings(self):
        return self

    def one_or_none(self):
        return self.fila

    def one(self):
        return self.fila

    def all(self):
        return self.filas


def _credito():
    return {
        "IdCredito": 9,
        "NumeroCredito": "CR-9",
        "IdSolicitud": 7,
        "IdCliente": 5,
        "IdAgencia": "001 ",
        "IdSubProducto": 3,
        "MontoOriginal": Decimal("100.00"),
        "CapitalPendiente": Decimal("80.00"),
        "TasaNominalAnual": Decimal("0.12"),
        "Estado": "Vigente",
        "EstadoCartera": "PorVencer",
        "Condicion": "NUEVA",
        "FechaDesembolso": date(2026, 11, 1),
        "FechaCancelacion": None,
    }


def test_seguimiento_retorna_cuotas_pagos_historial_y_no_cachea():
    conn = Mock()
    conn.execute.side_effect = [
        Resultado(fila=_credito()),
        Resultado(
            filas=[
                {
                    "id_cuota": 1,
                    "numero": 1,
                    "vencimiento": date(2026, 12, 1),
                    "capital": Decimal(20),
                    "capital_abonado": Decimal(0),
                    "interes": Decimal(2),
                    "interes_pagado": Decimal(0),
                    "seguros": Decimal(1),
                    "seguros_pagados": Decimal(0),
                    "impuestos": Decimal(0),
                    "impuestos_pagados": Decimal(0),
                    "estado": "PENDIENTE",
                }
            ]
        ),
        Resultado(
            filas=[
                {
                    "id_transaccion": 20,
                    "fecha_pago": date(2026, 12, 1),
                    "monto": Decimal(2),
                    "estado": "APLICADO",
                }
            ]
        ),
        Resultado(filas=[{"tipo": "DESembolso", "fecha_utc": "2026-11-01T10:00:00Z"}]),
    ]
    response = Response()

    resultado = seguimiento_api.obtener_seguimiento(9, conn, USUARIO, response)

    assert resultado.id_agencia == "001"
    assert resultado.cuotas[0].capital == Decimal(20)
    assert resultado.pagos[0].estado == "APLICADO"
    assert resultado.historial[0].tipo == "DESembolso"
    assert response.headers["Cache-Control"] == "no-store"


def test_seguimiento_oculta_credito_fuera_de_agencia(monkeypatch):
    conn = Mock()
    conn.execute.return_value = Resultado(fila=_credito())
    monkeypatch.setattr(
        seguimiento_api,
        "exigir_agencia_autorizada",
        Mock(side_effect=HTTPException(status_code=403)),
    )

    with pytest.raises(HTTPException) as error:
        seguimiento_api._credito(conn, 9, USUARIO)

    assert error.value.status_code == 404
    assert cast(dict[str, str], error.value.detail)["code"] == "CREDITO_NO_ENCONTRADO"


@pytest.mark.parametrize(
    "valores",
    [
        {
            "CapitalPendiente": Decimal(80),
            "PrincipalVencido": Decimal(10),
            "InteresVencido": Decimal(2),
            "SegurosVencidos": Decimal(1),
            "ImpuestosVencidos": Decimal(0),
            "MoraPendiente": Decimal("0.5"),
        },
        {
            "CapitalPendiente": Decimal(-1),
            "PrincipalVencido": Decimal(0),
            "InteresVencido": Decimal(0),
            "SegurosVencidos": Decimal(0),
            "ImpuestosVencidos": Decimal(0),
            "MoraPendiente": Decimal(0),
        },
    ],
)
def test_liquidacion_calcula_exigible_o_rechaza_saldo_inconsistente(valores):
    conn = Mock()
    conn.execute.side_effect = [Resultado(fila=_credito()), Resultado(fila=valores)]
    response = Response()

    if valores["CapitalPendiente"] < 0:
        with pytest.raises(HTTPException) as error:
            seguimiento_api.liquidacion_a_fecha(
                9, conn, USUARIO, response, date(2026, 12, 1)
            )
        assert error.value.status_code == 409
    else:
        resultado = seguimiento_api.liquidacion_a_fecha(
            9, conn, USUARIO, response, date(2026, 12, 1)
        )
        assert resultado.total_exigible_vencido == Decimal("13.5")
        assert resultado.incluye_interes_futuro is False
        assert response.headers["Cache-Control"] == "no-store"
