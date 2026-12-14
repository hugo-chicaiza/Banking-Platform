from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException, Request, Response
from pydantic import ValidationError

from app.modules.caja.reintentos import huella_peticion
from app.modules.caja.schemas import DepositoVentanilla
from app.modules.creditos import pagos_api
from app.modules.transacciones import idempotencia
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


def _datos_efectivo(piezas):
    return pagos_api.CancelacionEfectivo.model_validate(
        {
            "idJornada": 3,
            "idCuentaOrigen": 10,
            "monto": "200.00",
            "desglose": [{"idDenominacion": 5, "cantidad": 2}],
            "piezas": piezas,
        }
    )


_PIEZAS = [{"idDenominacion": 5, "cantidadDeclarada": 2, "series": ["a2", "a1"]}]


@pytest.fixture
def efectivo(monkeypatch):
    conn = MagicMock()
    conn.execute.return_value = Resultado(valor=4)
    monkeypatch.setattr(pagos_api, "exigir_agencia", lambda _: "001")
    monkeypatch.setattr(
        pagos_api, "exigir_agencia_autorizada", lambda _, agencia: agencia
    )
    monkeypatch.setattr(pagos_api, "exigir_id_interno", lambda _: 5)
    pais_agencia = Mock(return_value="COL")
    monkeypatch.setattr(pagos_api.catalogo_operacion, "pais_agencia", pais_agencia)
    ingreso = SimpleNamespace(
        id_transaccion=29,
        comision=Decimal(0),
        denominaciones_con_serie=[5],
        excedente_limite_efectivo=None,
    )
    operacion = Mock(return_value=(ingreso, False))
    registrar = Mock()
    pagar = Mock(return_value=(SimpleNamespace(id_transaccion=30), False))
    pasos = Mock()
    pasos.attach_mock(registrar, "series")
    pasos.attach_mock(pagar, "pago")
    monkeypatch.setattr(pagos_api.caja, "operacion_ventanilla", operacion)
    monkeypatch.setattr(pagos_api.caja, "registrar_series", registrar)
    monkeypatch.setattr(pagos_api.pagos, "ejecutar_pago", pagar)
    monkeypatch.setattr(
        pagos_api,
        "_respuesta_pago",
        lambda _c, _id, _, repetida, _r: pagos_api.PagoResponse(
            id_credito=9,
            id_transaccion=30,
            numero_comprobante="PCR-30",
            estado="Completada",
            monto=Decimal(200),
            repetida=repetida,
            aplicaciones=[],
            credito_cancelado=False,
        ),
    )

    def cobrar(piezas, *, cancelacion=False):
        return pagos_api.cobrar_en_efectivo(
            9,
            _datos_efectivo(piezas),
            conn,
            USUARIO,
            _request(),
            Response(),
            "idemp-efectivo",
            Mock(),
            cancelacion=cancelacion,
        )

    return SimpleNamespace(
        conn=conn,
        ingreso=ingreso,
        operacion=operacion,
        pasos=pasos,
        registrar=registrar,
        pagar=pagar,
        pais_agencia=pais_agencia,
        cobrar=cobrar,
    )


@pytest.mark.parametrize("cancelacion", [False, True])
def test_efectivo_entrega_las_series_al_deposito_de_caja_en_la_misma_transaccion(
    efectivo, cancelacion
):
    """Caja valida y registra las series dentro del depósito (CAJ-10); Crédito no."""
    comprobante = efectivo.cobrar(_PIEZAS, cancelacion=cancelacion)
    assert comprobante.id_deposito_efectivo == 29
    deposito = efectivo.operacion.call_args.args[4]
    assert [(p.id_denominacion, p.series) for p in deposito.piezas] == [
        (5, ["a2", "a1"])
    ]
    assert efectivo.operacion.call_args.kwargs["transaccion_compartida"]
    efectivo.registrar.assert_not_called()
    assert efectivo.pagar.call_args.kwargs["cancelacion"] == cancelacion
    assert efectivo.pagar.call_args.kwargs["pais"] == "COL"
    efectivo.pais_agencia.assert_called_once_with(efectivo.conn, "001")
    assert efectivo.pagar.call_args.kwargs["id_deposito_efectivo"] == 29
    efectivo.conn.begin.assert_called_once()
    assert "excedenteLimiteEfectivo" not in comprobante.model_dump(by_alias=True)


def test_efectivo_rechazo_de_series_del_deposito_no_llega_al_pago(efectivo):
    efectivo.operacion.side_effect = HTTPException(
        409, {"code": "SERIES_EFECTIVO_NO_COINCIDEN"}
    )
    with pytest.raises(HTTPException) as error:
        efectivo.cobrar([])
    assert error.value.status_code == 409
    assert (
        cast(dict[str, str], error.value.detail)["code"]
        == "SERIES_EFECTIVO_NO_COINCIDEN"
    )
    efectivo.registrar.assert_not_called()
    efectivo.pagar.assert_not_called()


def test_efectivo_rechaza_series_repetidas_sin_distinguir_mayusculas(efectivo):
    with pytest.raises(ValidationError):
        efectivo.cobrar(
            [{"idDenominacion": 5, "cantidadDeclarada": 2, "series": ["a1", "A1"]}]
        )
    efectivo.operacion.assert_not_called()
    efectivo.pagar.assert_not_called()


def test_efectivo_informa_el_excedente_del_limite_de_efectivo(efectivo):
    efectivo.ingreso.excedente_limite_efectivo = Decimal("150.00")
    comprobante = efectivo.cobrar(_PIEZAS)
    assert (
        comprobante.model_dump(mode="json", by_alias=True)["excedenteLimiteEfectivo"]
        == 150.0
    )


def test_efectivo_conserva_la_huella_de_depositos_sin_series(efectivo):
    efectivo.ingreso.denominaciones_con_serie = None
    efectivo.cobrar([])
    deposito = efectivo.operacion.call_args.args[4]
    assert "piezas" not in deposito.model_dump()
    assert huella_peticion(deposito) == huella_peticion(
        DepositoVentanilla.model_validate(deposito.model_dump(by_alias=True))
    )
    efectivo.registrar.assert_not_called()


def test_efectivo_repite_mismas_series_y_rechaza_series_distintas(efectivo):
    efectivo.cobrar(_PIEZAS)
    original = efectivo.operacion.call_args.args[4]
    almacen = Mock()
    almacen.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "Huella": huella_peticion(original),
        "Comprobante": "{}",
    }

    def repetir(_conn, _usuario, _actor, _jornada, deposito, *_args, **_kwargs):
        assert deposito.registro_unico == original.registro_unico
        idempotencia.recuperar(almacen, 29, huella_peticion(deposito))
        return efectivo.ingreso, True

    efectivo.operacion.side_effect = repetir
    efectivo.pagar.return_value = (SimpleNamespace(id_transaccion=30), True)
    mismos = [{"idDenominacion": 5, "cantidadDeclarada": 2, "series": ["A1", "A2"]}]
    assert efectivo.cobrar(mismos).repetida
    with pytest.raises(HTTPException) as error:
        efectivo.cobrar([{**mismos[0], "series": ["A1", "A3"]}])
    assert error.value.status_code == 409
    assert (
        cast(dict[str, str], error.value.detail)["code"] == "REGISTRO_UNICO_REUTILIZADO"
    )
    efectivo.registrar.assert_not_called()
    assert efectivo.pagar.call_count == 2
