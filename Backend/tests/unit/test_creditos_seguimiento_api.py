from datetime import UTC, date, datetime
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

    def __iter__(self):
        return iter(self.filas)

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
        Resultado(
            filas=[
                {
                    "tipo": "Desembolso",
                    "fecha_utc": "2026-11-01T10:00:00Z",
                    "usuario_id": 7,
                    "referencia": "evento:12",
                    "motivo": "Creación del crédito",
                },
                {
                    "tipo": "APROBAR",
                    "fecha_utc": "2026-11-01T09:00:00Z",
                    "usuario_id": 8,
                    "referencia": "decision:12",
                    "nivel": 2,
                    "motivo": "Evaluación aprobada",
                },
            ]
        ),
    ]
    response = Response()

    bitacora = Mock()
    bitacora.execute.return_value.mappings.return_value = []
    resultado = seguimiento_api.obtener_seguimiento(
        9, conn, bitacora, USUARIO, response
    )

    assert resultado.id_agencia == "001"
    assert resultado.cuotas[0].capital == Decimal(20)
    assert resultado.pagos[0].estado == "APLICADO"
    assert resultado.historial[0].tipo == "Desembolso"
    assert resultado.historial[0].nivel is None
    assert resultado.historial[0].usuario_id == 7
    assert resultado.historial[1].referencia == "decision:12"
    assert resultado.historial[1].nivel == 2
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


def test_mora_expone_periodos_y_estado_sin_cache():
    conn = Mock()
    conn.execute.side_effect = [
        Resultado(fila=_credito()),
        Resultado(
            filas=[
                {
                    "id_mora": 17,
                    "numero_cuota": 2,
                    "fecha_calculo": date(2026, 12, 2),
                    "capital_vencido": Decimal("80.00"),
                    "tasa_mora_anual": Decimal("0.144"),
                    "dias_mora": 1,
                    "recargo_mora": Decimal("0.03"),
                    "estado": "PENDIENTE",
                    "fecha_inicio_mora": date(2026, 12, 2),
                    "fecha_fin_mora": date(2026, 12, 2),
                    "fecha_liquidacion": "2026-12-07T15:30:00Z",
                }
            ]
        ),
    ]
    response = Response()

    resultado = seguimiento_api.obtener_mora(9, conn, USUARIO, response)

    assert resultado[0].id_mora == 17
    assert resultado[0].numero_cuota == 2
    assert resultado[0].capital_vencido == Decimal("80.00")
    assert resultado[0].recargo_mora == Decimal("0.03")
    assert resultado[0].estado == "PENDIENTE"
    assert resultado[0].fecha_liquidacion == datetime(2026, 12, 7, 15, 30, tzinfo=UTC)
    assert response.headers["Cache-Control"] == "no-store"
    assert "q.IdCredito=:credito" in str(conn.execute.call_args_list[1].args[0])
    assert conn.execute.call_args_list[1].args[1] == {"credito": 9}


def test_expediente_conserva_versiones_y_garantias_del_credito():
    conn = Mock()
    conn.execute.side_effect = [
        Resultado(fila=_credito()),
        Resultado(filas=[{"version": 2, "fecha": date(2026, 12, 1), "vigente": True}]),
        Resultado(
            filas=[{"id_garante": 3, "nombre": "Garante QA", "estado": "Activo"}]
        ),
        Resultado(
            fila={
                "monto": Decimal(20),
                "estado": "Activa",
                "fecha_inicio": date(2026, 12, 1),
                "fecha_fin": None,
            }
        ),
        Resultado(filas=[{"tipo": "PAGARE", "version": 2, "soporte": "PDF"}]),
    ]
    response = Response()
    expediente = seguimiento_api.obtener_expediente(9, conn, USUARIO, response)
    assert expediente.planes[0].vigente
    assert expediente.garantes[0].id_garante == 3
    assert expediente.retencion and expediente.retencion.monto == 20
    assert expediente.firmas[0].version == 2
    assert response.headers["Cache-Control"] == "no-store"


def test_cartera_cliente_se_limita_a_agencia_activa():
    conn = Mock()
    conn.execute.return_value = Resultado(
        filas=[
            {
                "id_credito": 9,
                "numero_credito": "QA",
                "estado": "Vigente",
                "capital_pendiente": Decimal(80),
                "titular": False,
                "garante": True,
            },
        ]
    )
    response = Response()
    resultado = seguimiento_api.obtener_cartera_cliente(4, conn, USUARIO, response)
    assert conn.execute.call_args.args[1] == {"cliente": 4, "agencia": "001"}
    assert resultado[0].garante and not resultado[0].titular
    assert response.headers["Cache-Control"] == "no-store"


def test_mora_no_consulta_detalles_de_agencia_no_autorizada(monkeypatch):
    conn = Mock()
    conn.execute.return_value = Resultado(fila=_credito())
    monkeypatch.setattr(
        seguimiento_api,
        "exigir_agencia_autorizada",
        Mock(side_effect=HTTPException(status_code=403)),
    )

    with pytest.raises(HTTPException) as error:
        seguimiento_api.obtener_mora(9, conn, USUARIO, Response())

    assert error.value.status_code == 404
    assert conn.execute.call_count == 1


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
            "InicioPeriodo": date(2026, 11, 16),
            "FinPeriodo": date(2026, 12, 16),
            "InteresPeriodo": Decimal(6),
            "InteresPagadoPeriodo": Decimal(1),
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
        assert resultado.interes_ordinario_no_vencido == Decimal("2.00")
        assert resultado.total_cancelacion == Decimal("85.50")
        assert resultado.incluye_interes_futuro is False
        assert response.headers["Cache-Control"] == "no-store"
