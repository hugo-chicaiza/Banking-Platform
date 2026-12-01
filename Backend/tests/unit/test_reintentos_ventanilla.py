from datetime import datetime
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.caja import reintentos
from app.modules.caja.schemas import Comprobante, OperacionVentanilla


def test_huella_compara_cuerpo_validado_y_normaliza_monto() -> None:
    cuerpo = {"idCuenta": 1, "registroUnico": "CAJ000000001", "monto": "100"}
    original = OperacionVentanilla.model_validate(cuerpo)
    equivalente = OperacionVentanilla.model_validate({**cuerpo, "monto": "100.00"})
    diferente = OperacionVentanilla.model_validate(
        {**cuerpo, "observacion": "Otro dato"}
    )
    assert reintentos.huella_peticion(original) == reintentos.huella_peticion(
        equivalente
    )
    assert reintentos.huella_peticion(original) != reintentos.huella_peticion(diferente)


def test_recupera_resultado_inmutable_y_rechaza_otra_peticion() -> None:
    conn = MagicMock()
    resultado = Comprobante(
        id_transaccion=8,
        numero_comprobante="CAJA-001",
        estado="Completada",
        codigo_respuesta="00",
    )
    huella = bytes(32)
    reintentos.guardar(conn, resultado, huella)
    assert conn.execute.call_args.args[1]["id"] == resultado.id_transaccion
    buscar = conn.execute.return_value.mappings.return_value.one_or_none
    buscar.return_value = {"Huella": huella, "Comprobante": resultado.model_dump_json()}
    assert reintentos.recuperar(conn, 8, huella) == resultado
    with pytest.raises(HTTPException) as conflicto:
        reintentos.recuperar(conn, 8, bytes([1]) * 32)
    assert conflicto.value.status_code == 409
    buscar.return_value = None
    assert reintentos.recuperar(conn, 8, huella) is None


def test_rechazo_sin_cuenta_conserva_alcance_y_resultado():
    conn = MagicMock()
    datos = OperacionVentanilla.model_validate(
        {"idCuenta": 900, "registroUnico": "CAJ000000001", "monto": "10.00"}
    )
    huella = reintentos.huella_peticion(datos)
    conn.execute.return_value.scalar_one.return_value = 3
    assert (
        reintentos.guardar_sin_cuenta(
            conn,
            datos,
            huella,
            "001",
            4,
            7,
            "Deposito",
            datetime(2026, 12, 1),
            HTTPException(422, {"code": "CUENTA_NO_ENCONTRADA"}),
        )
        == 3
    )
    parametros = conn.execute.call_args.args[1]
    assert parametros["cuenta"] == 900
    resultado = conn.execute.return_value.mappings.return_value.one_or_none
    resultado.return_value = None
    assert (
        reintentos.recuperar_sin_cuenta(
            conn, datos.registro_unico, huella, "001", 4, 7, "Deposito"
        )
        is None
    )
    resultado.return_value = {
        "Huella": huella,
        "IdAgencia": "001",
        "IdJornada": 4,
        "IdCajero": 7,
        "TipoTransaccion": "Deposito",
        "Resultado": parametros["resultado"],
    }
    with pytest.raises(HTTPException) as rechazo:
        reintentos.recuperar_sin_cuenta(
            conn, datos.registro_unico, huella, "001", 4, 7, "Deposito"
        )
    assert rechazo.value.status_code == 422
    with pytest.raises(HTTPException) as conflicto:
        reintentos.recuperar_sin_cuenta(
            conn, datos.registro_unico, huella, "002", 4, 7, "Deposito"
        )
    assert conflicto.value.status_code == 409
