from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.modules.parametros.schemas import CobroComision
from app.modules.transacciones import cobro_ventanilla as modulo
from app.modules.transacciones.dependencias import Numeracion


def test_registra_cobro_y_exoneracion_en_la_conexion_del_principal(monkeypatch):
    conn = MagicMock()
    consulta = conn.execute.return_value.mappings.return_value.one_or_none
    fecha = datetime(2026, 12, 1)
    consulta.return_value = {
        "IdCuenta": 4,
        "IdCanal": 5,
        "IdAgencia": "001",
        "CodigoPaisOrigen": "ECU",
        "DireccionIP": "127.0.0.1",
        "CreadoPor": 7,
        "IdFechaContable": 8,
        "FechaHoraSistema": fecha,
        "IdSubProducto": 9,
        "IdCuentaContableIngreso": 10,
        "CodigoProcesamiento": "990000",
        "CodigoTipoAsiento": "CUENTAS_COMISION",
    }
    insertar = Mock(return_value=12)
    debitar = Mock()
    asiento = Mock(return_value=13)
    monkeypatch.setattr(modulo.repository, "insertar_transaccion", insertar)
    monkeypatch.setattr(modulo.repository, "aplicar_movimiento_cuenta", debitar)
    monkeypatch.setattr(modulo, "generar_asiento", asiento)
    monkeypatch.setattr(
        modulo, "obtener_por_id", Mock(return_value={"fecha": fecha.date()})
    )
    monkeypatch.setattr(modulo, "cuenta_contable", Mock(return_value=11))
    monkeypatch.setattr(
        modulo,
        "numerar_transaccion",
        Mock(
            return_value=Numeracion(
                "COM-1", "000001", "990000", "000001", "261201000001", None
            )
        ),
    )
    pago = CobroComision(
        id_comision=1, monto_base=Decimal(2), monto_cobrar=Decimal(1), id_exoneracion=2
    )
    exento = CobroComision(
        id_comision=2, monto_base=Decimal(2), monto_cobrar=Decimal(0), id_exoneracion=3
    )
    sin_tarifa = CobroComision(
        id_comision=3,
        monto_base=Decimal(0),
        monto_cobrar=Decimal(0),
        id_exoneracion=None,
    )
    eventos = Mock()
    monkeypatch.setattr(modulo, "encolar_evento", eventos)
    conn.execute.return_value.scalar_one.return_value = "001"
    modulo.registrar(conn, 6, [pago, exento, sin_tarifa])
    cobrada, exonerada = (llamada.kwargs for llamada in eventos.call_args_list)
    assert cobrada["codigo"] == "TRX_COMISION_COBRADA"
    assert exonerada["codigo"] == "TRX_COMISION_EXONERADA"
    assert cobrada["id_objetivo"] == exonerada["id_objetivo"] == "6"
    assert cobrada["agencia"] == "001"
    assert cobrada["cambios"]["idTransaccionCobro"] == 12
    assert cobrada["cambios"]["montoCobrado"] == "1.00"
    assert exonerada["cambios"]["idExoneracion"] == 3
    assert exonerada["cambios"]["idTransaccionCobro"] is None
    registro = insertar.call_args.args[1]
    assert registro["id_relacionada"] == 6 and registro["id_jornada"] is None
    debitar.assert_called_once_with(conn, 12, 4, "D", None, Decimal(1), 8)
    assert asiento.call_args.args[1].cuentas_por_rol == {
        ("PRODUCTO", "CAPITAL"): 11,
        ("COMISION", None): 10,
    }
    # Datos del cobro; por cada comisión, su registro y la agencia del evento
    assert conn.execute.call_count == 5
    evidencia = next(
        llamada.args[1]
        for llamada in reversed(conn.execute.call_args_list)
        if "regla" in llamada.args[1]
    )
    assert evidencia["regla"] == 3 and evidencia["cobro"] is None
    conn.commit.assert_not_called()
    conn.in_transaction.assert_called_once_with()


def test_cobro_positivo_exige_configuracion_de_sis():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = None
    cobro = CobroComision(
        id_comision=1,
        monto_base=Decimal(2),
        monto_cobrar=Decimal(2),
        id_exoneracion=None,
    )
    with pytest.raises(HTTPException, match="COMISION_NO_CONFIGURADA"):
        modulo.registrar(conn, 6, [cobro])
