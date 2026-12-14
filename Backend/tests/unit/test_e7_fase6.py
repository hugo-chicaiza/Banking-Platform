from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.modules.caja import interbancarias_fin_dia as cierre
from app.modules.interbancarias import finanzas, recepcion


@pytest.mark.parametrize("anterior", [2, 4, 5])
def test_precarga_protege_lecturas_y_restaura_aislamiento_ante_error(anterior):
    conn = Mock()
    conn.exec_driver_sql.return_value.scalar_one.return_value = anterior
    with pytest.raises(ValueError), recepcion.proteger_lecturas(conn):
        raise ValueError("QA")
    comandos = [c.args[0] for c in conn.exec_driver_sql.call_args_list][1:]
    assert comandos == (
        []
        if anterior == 4
        else [recepcion._AISLAMIENTOS[4], recepcion._AISLAMIENTOS[anterior]]
    )


def test_desecha_conexion_si_no_puede_restaurar_aislamiento():
    conn = Mock()
    lectura = Mock()
    lectura.scalar_one.return_value = 2
    conn.exec_driver_sql.side_effect = [lectura, Mock(), SQLAlchemyError("QA")]
    with pytest.raises(SQLAlchemyError), recepcion.proteger_lecturas(conn):
        pass
    conn.invalidate.assert_called_once()


def test_precarga_usa_una_lectura_por_subproducto_y_no_toma_numeracion_para_solo_transito(
    monkeypatch,
):
    conn = Mock()
    conn.exec_driver_sql.return_value.scalar_one.return_value = 2
    capital = Mock(side_effect=[18, 19])
    catalogo = Mock(return_value=object())
    numerar = Mock(side_effect=[True, False])
    monkeypatch.setattr(recepcion, "cuenta_contable", capital)
    monkeypatch.setattr(finanzas, "contexto_registro", catalogo)
    monkeypatch.setattr(finanzas, "bloquear_numeracion", numerar)
    destinos = {
        "1": ({"IdSubProducto": 1}, None),
        "2": ({"IdSubProducto": 1}, None),
        "3": ({"IdSubProducto": 2}, None),
        "4": ({"IdSubProducto": 3}, "CUENTA_NO_ACTIVA"),
    }
    assert recepcion.preparar_creditos(
        conn, {"4": destinos["4"]}, Mock(), date(2026, 12, 12), "001"
    ) == ({}, None)
    numerar.assert_not_called()
    cfg = Mock()
    mapa, contexto = recepcion.preparar_creditos(
        conn, destinos, cfg, date(2026, 12, 12), "001"
    )
    assert mapa == {1: 18, 2: 19}
    assert capital.call_count == 2 and contexto is catalogo.return_value
    capital.side_effect = None
    with pytest.raises(HTTPException) as error:
        recepcion.preparar_creditos(conn, destinos, cfg, date(2026, 12, 12), "001")
    assert error.value.status_code == 503


def _filas(*datos):
    r = MagicMock()
    r.mappings.return_value.one.return_value = datos[0] if datos else None
    r.mappings.return_value.one_or_none.return_value = datos[0] if datos else None
    r.mappings.return_value.__iter__.return_value = iter(datos)
    return r


def test_la_firma_real_del_debito_es_la_inversa_y_el_reintegro_es_exacto():
    conn = Mock()
    filas = [
        {"cuenta": 10, "lado": "DEBITO", "monto": Decimal(5)},
        {"cuenta": 11, "lado": "CREDITO", "monto": Decimal(5)},
    ]
    inversa = [["10", "CREDITO", "5.00"], ["11", "DEBITO", "5.00"]]
    conn.execute.side_effect = [_filas(*filas), _filas(*filas)]
    finanzas.verificar_asiento(conn, 2, 3, "001", 9, inversa, invertir=True)
    with pytest.raises(HTTPException) as error:
        finanzas.verificar_asiento(conn, 2, 3, "001", 9, inversa)
    assert error.value.status_code == 503


@pytest.mark.parametrize(
    ("resultado", "estado"),
    [
        ("Cuadrada", "OK"),
        ("Diferencia", "FALLIDO"),
        ("NoCertificable", "FALLIDO"),
        (None, "NO_DISPONIBLE"),
    ],
)
def test_consulta_fin_de_dia_no_confunde_obligaciones_con_certificacion(
    resultado, estado
):
    conn = Mock()
    evidencia = {
        "Cantidad": 2,
        "Principal": Decimal(12),
        "Diferencia": Decimal(0),
        "Resultado": resultado,
        "IdCuentaContable": 4,
    }
    conn.execute.side_effect = [
        _filas({"salida": 1, "entrada": 2}),
        _filas({"Hito": "I01", "Cantidad": 2, "Principal": Decimal(12)}),
        _filas(evidencia) if resultado else _filas(),
        _filas(),
    ]
    salida, entrada = cierre.consultar(conn, "org", "001", 9, date(2026, 12, 12), True)
    assert salida.estado == estado and salida.cantidad == 2
    assert entrada.estado == "NO_DISPONIBLE"
    assert conn.execute.call_args.args[1]["org"] == "org"
    if resultado == "NoCertificable":
        assert "no puede certificarse" in salida.detalle


def test_consulta_corte_abierto_y_esquema_previo():
    conn = Mock()
    conn.execute.side_effect = [
        _filas({"salida": None, "entrada": None}),
        _filas({"salida": 1, "entrada": 2}),
        _filas({"Hito": "I05", "Cantidad": 1, "Principal": Decimal(4)}),
    ]
    assert cierre.consultar(conn, "org", "001", 9, date(2026, 12, 12), False) == []
    salida, entrada = cierre.consultar(conn, "org", "001", 9, date(2026, 12, 12), False)
    assert salida.estado == entrada.estado == "NO_DISPONIBLE"
    assert entrada.cantidad == 1 and conn.execute.call_count == 3
