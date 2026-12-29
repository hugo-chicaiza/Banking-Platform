from datetime import date, datetime
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.aprobaciones.registro import Objetivo
from app.modules.cuentas import pago_retencion as pago
from app.modules.transacciones.contabilidad_ventanilla import ConfiguracionCanal
from app.modules.transacciones.dependencias import Numeracion


@pytest.fixture(autouse=True)
def sin_matriz_de_oficina(monkeypatch: pytest.MonkeyPatch) -> None:
    """La matriz por oficina (PAR-I01) se prueba en test_par_i01_actividades."""
    monkeypatch.setattr(
        "app.modules.organizacion.actividades.verificar", lambda *_: None
    )


@pytest.mark.parametrize("medio", ["Efectivo", "Interbancaria"])
def test_medio_rechaza_efectivo_y_destino_interbancario_sin_habilitar(medio):
    with pytest.raises(ValidationError):
        pago.PagoJudicialInterno.model_validate(
            {"medio": medio, "idCuentaDestino": 7, "referenciaJudicial": "J-01"}
        )


@pytest.fixture
def escenario(monkeypatch):
    fila = {
        "Estado": "Activa",
        "TipoRetencion": "OrdenJudicial",
        "Origen": "Manual",
        "Monto": Decimal("60.00"),
        "MontoPagado": Decimal("0.00"),
        "MontoSolicitado": Decimal("60.00"),
        "FechaInicio": date(2026, 12, 1),
        "FechaFin": None,
        "DocumentoReferencia": "J-01",
    }
    cuenta = Mock(
        return_value={
            "Saldo": Decimal(80),
            "SaldoRetenido": Decimal(60),
            "IdCliente": 42,
            "Estado": "Activa",
        }
    )
    operable = Mock()
    monkeypatch.setattr(pago.retenciones, "cuenta", cuenta)
    monkeypatch.setattr(pago.retenciones, "retencion", Mock(return_value=fila))
    monkeypatch.setattr(pago.nucleo, "verificar_operable", operable)
    return fila, cuenta, operable


def _preparar(conn, referencia="J-01"):
    datos = pago.PagoJudicialInterno(
        monto=Decimal("60.00"),
        evidencia_sha256="a" * 64,
        id_cliente_beneficiario=42,
        medio="Interna",
        id_cuenta_destino=7,
        referencia_judicial=referencia,
    )
    return pago.preparar_pago_interno(conn, 12, 21, "001", datos, date(2026, 12, 14))


def test_congela_instruccion_sin_registrar_movimientos(escenario):
    _, cuenta, operable = escenario
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = None
    plan = _preparar(conn)
    assert plan.despues["montoPagado"] == "60.00"
    assert plan.despues["evidenciaSha256"] == "a" * 64
    assert plan.despues["idClienteBeneficiario"] == 42
    assert plan.despues["pendienteOrden"] == "0.00"
    assert plan.contenido == {
        "medio": "Interna",
        "idCuentaDestino": 7,
        "referenciaJudicial": "J-01",
        "evidenciaSha256": "a" * 64,
        "idClienteBeneficiario": 42,
        "monto": "60.00",
        "idCuentaOrigen": 12,
        "idRetencion": 21,
        "pagadoAnterior": "0.00",
    }
    assert [llamada.args for llamada in cuenta.call_args_list] == [
        (conn, 7, "001"),
        (conn, 12, "001"),
    ]
    operable.assert_called_once_with(conn, 7, "C", "SIS")
    assert conn.execute.called


@pytest.mark.parametrize(
    ("cambios", "referencia", "codigo"),
    [
        ({"TipoRetencion": "GarantiaCredito"}, "J-01", "RETENCION_NO_JUDICIAL"),
        ({"TipoRetencion": "Administrativa"}, "J-01", "RETENCION_NO_JUDICIAL"),
        ({"Estado": "Liberada"}, "J-01", "RETENCION_NO_VIGENTE"),
        ({"FechaInicio": date(2026, 12, 15)}, "J-01", "RETENCION_NO_VIGENTE"),
        ({"FechaFin": date(2026, 12, 13)}, "J-01", "RETENCION_NO_VIGENTE"),
        ({"Origen": "Modulo"}, "J-01", "RETENCION_REQUIERE_REVISION"),
        ({"Monto": Decimal(50)}, "J-01", "RETENCION_REQUIERE_REVISION"),
        ({}, "J-02", "REFERENCIA_JUDICIAL_INVALIDA"),
    ],
)
def test_rechaza_retencion_no_ejecutable(escenario, cambios, referencia, codigo):
    fila, _, operable = escenario
    fila.update(cambios)
    with pytest.raises(HTTPException) as exc:
        _preparar(Mock(), referencia)
    detalle = exc.value.detail
    assert isinstance(detalle, dict)
    assert cast("dict[str, str]", detalle)["code"] == codigo
    operable.assert_not_called()


def test_solicitud_sin_configuracion_no_produce_efectos(escenario, monkeypatch):
    monkeypatch.setattr(pago.nucleo, "reloj", lambda _: datetime(2026, 12, 14))
    monkeypatch.setattr(
        pago.retenciones, "fecha_contable", lambda *_: (14, date(2026, 12, 14))
    )
    monkeypatch.setattr(pago, "id_canal", lambda *_: 3)
    monkeypatch.setattr(pago.repository, "tipo_transaccion", lambda *_: None)
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = None
    objetivo = Objetivo("Retencion", "12:21", "001")
    with pytest.raises(HTTPException) as error:
        pago.PagoRetencion().preparar(conn, objetivo, _contenido(), date(2026, 12, 14))
    assert error.value.status_code == 503
    assert conn.execute.called


def _contenido():
    return {
        "datos": {
            "medio": "Interna",
            "idCuentaDestino": 7,
            "referenciaJudicial": "J-01",
            "evidenciaSha256": "a" * 64,
            "idClienteBeneficiario": 42,
            "monto": "60.00",
        },
        "actor": 1,
    }


def test_ejecucion_fuera_de_transaccion_falla_antes_de_leer_cuentas():
    conn = Mock()
    conn.in_transaction.return_value = False
    with pytest.raises(RuntimeError, match="transacción de E0-08"):
        pago.PagoRetencion().aplicar(
            conn, Objetivo("Retencion", "12:21", "001"), {}, "sol", 51
        )
    conn.execute.assert_not_called()


@pytest.mark.parametrize("asiento_falla", [False, True])
def test_efectos_comparten_conexion_y_estado_se_confirma_despues_del_asiento(
    escenario, monkeypatch, asiento_falla
):
    fila, cuenta, _ = escenario
    fila.update(Origen="Manual", IdAsiento=24)
    cuenta.return_value.update(Estado="Activa", IdSubProducto=8)
    conn = Mock()
    conn.in_transaction.return_value = True
    monkeypatch.setattr(pago.nucleo, "reloj", lambda _: datetime(2026, 12, 14))
    monkeypatch.setattr(
        pago.retenciones, "fecha_contable", lambda *_: (14, date(2026, 12, 14))
    )
    monkeypatch.setattr(pago, "bloquear_dia", lambda *_: None)
    monkeypatch.setattr(pago.contabilidad, "periodo_abierto", lambda *_: True)
    monkeypatch.setattr(pago, "bloquear_numeracion", lambda _: True)
    monkeypatch.setattr(
        pago,
        "_configuracion",
        lambda _: (3, ConfiguracionCanal("400000", pago.PLANTILLA, "", "SIS")),
    )
    monkeypatch.setattr(
        pago,
        "numerar_transaccion",
        lambda *_: Numeracion(
            "SIS-20261214-000001", "000001", "400000", "000001", "261214000001", None
        ),
    )
    monkeypatch.setattr(pago, "pais_agencia", lambda *_: "218")
    monkeypatch.setattr(pago, "cuenta_contable", lambda *_: 44)
    monkeypatch.setattr(
        pago.retenciones,
        "_roles_originales",
        lambda _, id_, __: (20, 35) if id_ == 24 else (35, 44),
    )
    monkeypatch.setattr(pago.repository, "buscar_por_registro_unico", lambda *_: None)
    escritura = Mock(return_value=17)
    vinculo = Mock()
    movimiento = Mock()
    asiento = (
        Mock(side_effect=pago.ErrorContable("sin plantilla"))
        if asiento_falla
        else Mock(return_value=25)
    )
    monkeypatch.setattr(pago.repository, "insertar_transaccion", escritura)
    monkeypatch.setattr(pago.repository, "vincular_solicitud", vinculo)
    monkeypatch.setattr(pago.repository, "aplicar_movimiento_cuenta", movimiento)
    monkeypatch.setattr(pago, "generar_asiento", asiento)
    conn.execute.return_value.scalar_one_or_none.return_value = None
    contenido = cast("dict", _contenido()["datos"]) | {
        "actor": 1,
        "pagadoAnterior": "0.00",
    }
    objetivo = Objetivo("Retencion", "12:21", "001")
    if asiento_falla:
        with pytest.raises(HTTPException):
            pago.PagoRetencion().aplicar(conn, objetivo, contenido, "sol", 51)
    else:
        pago.PagoRetencion().aplicar(conn, objetivo, contenido, "sol", 51)
    assert escritura.call_args.args[0] is conn
    vinculo.assert_called_once_with(conn, 17, 51)
    assert [c.args for c in movimiento.call_args_list] == [
        (conn, 17, 12, "D", None, Decimal("60.00"), 14),
        (conn, 17, 7, "C", None, Decimal("60.00"), 14),
    ]
    assert asiento.call_args.args[0] is conn
    assert conn.execute.call_count == (2 if asiento_falla else 3)
    if not asiento_falla:
        assert conn.execute.call_args.args[1]["asiento"] == 25
    conn.commit.assert_not_called()


def test_cuenta_origen_bloqueada_no_se_desbloquea_para_debitar(escenario):
    _, cuenta, operable = escenario
    cuenta.return_value["Estado"] = "Bloqueada"
    with pytest.raises(HTTPException) as rechazo:
        _preparar(Mock())
    assert rechazo.value.status_code == 409
    operable.assert_not_called()


def test_titular_incorrecto(escenario):
    _, cuenta, operable = escenario
    cuenta.return_value["IdCliente"] = 999
    with pytest.raises(HTTPException, match="BENEFICIARIO_INVALIDO"):
        _preparar(Mock())
    operable.assert_not_called()
