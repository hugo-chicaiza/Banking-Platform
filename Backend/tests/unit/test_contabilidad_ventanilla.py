from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.transacciones import contabilidad_ventanilla as modulo
from app.modules.transacciones.dependencias import DependenciasNoConfiguradas


@pytest.mark.parametrize("hay_calendario", [True, False])
def test_deposito_usa_capital_vigente_y_conexion_del_productor(
    monkeypatch: pytest.MonkeyPatch, hay_calendario: bool
) -> None:
    conexion = Mock()
    fecha = date(2026, 11, 30)
    calendario = {"fecha": fecha} if hay_calendario else None
    resolver = Mock(return_value=501)
    motor = Mock(return_value=701)
    monkeypatch.setattr(modulo, "obtener_por_id", Mock(return_value=calendario))
    monkeypatch.setattr(modulo, "cuenta_contable", resolver)
    monkeypatch.setattr(modulo, "generar_asiento", motor)

    def contabilizar() -> int:
        return modulo.contabilizar_deposito(
            conexion,
            id_transaccion=601,
            id_subproducto=301,
            id_agencia="002",
            id_fecha_contable=20261130,
            id_cajero=101,
            fecha_hora=datetime(2026, 11, 29, 17),
            monto=Decimal("100.00"),
        )

    if not hay_calendario:
        with pytest.raises(HTTPException, match="FECHA_CONTABLE_NO_CONFIGURADA"):
            contabilizar()
        resolver.assert_not_called()
        motor.assert_not_called()
        return

    assert contabilizar() == 701
    resolver.assert_called_once_with(conexion, 301, "CAPITAL", fecha)
    conexion_motor, operacion = motor.call_args.args
    assert conexion_motor is conexion
    assert operacion.clave_evento == "CAJA_DEPOSITO:601"
    assert operacion.id_transaccion == 601
    assert operacion.cuentas_por_rol == {("PRODUCTO", "CAPITAL"): 501}


@pytest.mark.parametrize("procesamiento", [None, "no-num", "210000"])
def test_dependencias_deposito_exigen_configuracion(
    monkeypatch: pytest.MonkeyPatch, procesamiento: str | None
) -> None:
    configuracion = SimpleNamespace(
        caja_deposito_canal=2,
        caja_deposito_pais="ECU",
        caja_deposito_movimiento="DEPOSITO",
        caja_deposito_procesamiento=procesamiento,
    )
    monkeypatch.setattr(modulo, "get_settings", lambda: configuracion)
    base = DependenciasNoConfiguradas()
    dependencias = modulo.dependencias_deposito(base)
    if procesamiento != "210000":
        assert dependencias is base
        return
    assert isinstance(dependencias, modulo.DependenciasDeposito)
    assert dependencias.id_canal_ventanilla == 2
    assert dependencias.codigo_tipo_movimiento_caja("Deposito", "I") == "DEPOSITO"
    with pytest.raises(HTTPException, match="COMISION_DEPOSITO_NO_DISPONIBLE"):
        dependencias.registrar_comision(Mock(), 1, Decimal("0.45"))


@pytest.mark.parametrize("procesamiento", [None, "010000"])
def test_dependencias_retiro_exigen_configuracion(
    monkeypatch: pytest.MonkeyPatch, procesamiento: str | None
) -> None:
    configuracion = SimpleNamespace(
        caja_retiro_canal=2,
        caja_retiro_pais="ECU",
        caja_retiro_movimiento="RETIRO",
        caja_retiro_procesamiento=procesamiento,
    )
    monkeypatch.setattr(modulo, "get_settings", lambda: configuracion)
    base = DependenciasNoConfiguradas()
    dependencias = modulo.dependencias_retiro(base)
    if procesamiento is None:
        assert dependencias is base
        return
    assert isinstance(dependencias, modulo.DependenciasRetiro)
    assert dependencias.id_canal_ventanilla == 2
    assert dependencias.codigo_tipo_movimiento_caja("Retiro", "E") == "RETIRO"


@pytest.mark.parametrize("fila_valida", [True, False])
def test_catalogo_prevalece_sobre_configuracion_local(fila_valida: bool) -> None:
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = (
        {
            "CodigoProcesamiento": "210001",
            "CodigoTipoAsiento": "CAJA_DEPOSITO",
            "CodigoMovimientoCaja": "DEPOSITO",
            "PrefijoComprobante": "VEN",
        }
        if fila_valida
        else None
    )
    original = modulo.DependenciasDeposito(4, "ECU", "DEP_I", "210000")
    if not fila_valida:
        with pytest.raises(HTTPException, match="CONFIGURACION_INCOMPLETA"):
            original.con_catalogo(conn)
        return
    configurado = original.con_catalogo(conn)
    assert configurado is not original
    assert configurado.codigo_tipo_movimiento_caja("Deposito", "I") == "DEPOSITO"
    assert original.codigo_tipo_movimiento_caja("Deposito", "I") == "DEP_I"
    assert configurado._procesamiento == "210001"
    assert configurado._evento == "CAJA_DEPOSITO"
    assert configurado._prefijo == "VEN"


@pytest.mark.parametrize(
    "campo,valor",
    [
        ("CodigoProcesamiento", None),
        ("CodigoProcesamiento", "21000"),
        ("CodigoProcesamiento", "ABCDEF"),
        ("CodigoProcesamiento", "２１００００"),
        ("CodigoMovimientoCaja", ""),
        ("CodigoMovimientoCaja", "RETIRO"),
        ("CodigoTipoAsiento", ""),
        ("CodigoTipoAsiento", "CAJA_RETIRO"),
        ("PrefijoComprobante", None),
        ("PrefijoComprobante", "VE"),
        ("PrefijoComprobante", "ven"),
        ("PrefijoComprobante", "V3N"),
    ],
)
def test_catalogo_deposito_invalido(campo: str, valor: str | None) -> None:
    conn = Mock()
    fila: dict[str, str | None] = {
        "CodigoProcesamiento": "210000",
        "CodigoTipoAsiento": "CAJA_DEPOSITO",
        "CodigoMovimientoCaja": "DEPOSITO",
        "PrefijoComprobante": "VEN",
    }
    fila[campo] = valor
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = fila
    original = modulo.DependenciasDeposito(4, "ECU", "DEPOSITO", "210000")
    with pytest.raises(HTTPException) as error:
        original.con_catalogo(conn)
    assert error.value.status_code == 503
    assert (
        cast(dict[str, str], error.value.detail)["code"] == "CONFIGURACION_INCOMPLETA"
    )


def test_catalogo_retiro_valido() -> None:
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "CodigoProcesamiento": "010000",
        "CodigoTipoAsiento": "CAJA_RETIRO",
        "CodigoMovimientoCaja": "RETIRO",
        "PrefijoComprobante": "VEN",
    }
    original = modulo.DependenciasRetiro(4, "ECU", "RETIRO", "010000")
    configurado = original.con_catalogo(conn)
    assert configurado is not original
    assert configurado.codigo_tipo_movimiento_caja("Retiro", "E") == "RETIRO"
    assert configurado._evento == "RET_EFECTIVO_CAJA"
