from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.modules.contabilidad import asientos, repository
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    cuenta_imputable_ordinaria,
    generar_asiento,
)


@pytest.fixture
def operacion():
    return OperacionContable(
        codigo_plantilla="DEP_EFECTIVO_CAJA",
        clave_evento="TRANSACCION:1",
        id_agencia="001",
        id_fecha_contable=2,
        id_usuario=3,
        fecha_hora=datetime(2026, 11, 10, 12),
        importes={"MONTO": Decimal("100.00")},
        id_transaccion=1,
    )


@pytest.fixture
def contabilidad(monkeypatch):
    monkeypatch.setattr(repository, "bloquear_contabilizacion", Mock())
    monkeypatch.setattr(repository, "buscar_asiento_evento", Mock(return_value=None))
    monkeypatch.setattr(repository, "estado_apertura", Mock(return_value=(True, False)))
    monkeypatch.setattr(
        repository,
        "obtener_plantilla",
        Mock(
            return_value={
                "IdPlantillaAsiento": 1,
                "IdConceptoContable": 1,
                "Origen": "CAJA",
                "IdTipoAsiento": 3,
                "Nombre": "Depósito",
                "Estado": True,
            }
        ),
    )
    monkeypatch.setattr(
        repository,
        "obtener_por_id",
        Mock(return_value={"fecha": date(2026, 11, 10), "es_dia_contable": True}),
    )
    monkeypatch.setattr(repository, "periodo_abierto", Mock(return_value=True))
    monkeypatch.setattr(repository, "dia_cerrado", Mock(return_value=False))
    lineas = [
        {
            "IdCuentaContable": cuenta,
            "TipoMovimiento": lado,
            "ComponenteImporte": "MONTO",
            "Estado": True,
            "EsImputable": True,
            "CodigoCuenta": "11010510" if lado == "DEBITO" else "21013505",
        }
        for cuenta, lado in ((4, "DEBITO"), (16, "CREDITO"))
    ]
    monkeypatch.setattr(
        repository, "obtener_lineas_plantilla", Mock(return_value=lineas)
    )
    escrituras = {
        "insertar_asiento_automatico": Mock(return_value=10),
        "insertar_lineas_asiento": Mock(),
        "contabilizar_asiento": Mock(),
    }
    monkeypatch.setattr(asientos, "encolar_evento", Mock())
    monkeypatch.setattr(asientos.audit, "registrar", Mock())
    for nombre, doble in escrituras.items():
        monkeypatch.setattr(repository, nombre, doble)
    return lineas, escrituras


def test_operacion_invertida_cambia_los_lados_y_la_huella(operacion, contabilidad):
    """PAR-I05: corrige con la misma plantilla y no se confunde con la original."""
    _, escrituras = contabilidad
    with create_engine("sqlite://").begin() as conn:
        generar_asiento(conn, operacion)
        generar_asiento(conn, replace(operacion, invertida=True))
    normal, invertida = (
        llamada.args for llamada in escrituras["insertar_lineas_asiento"].call_args_list
    )
    assert [linea["lado"] for linea in normal[-1]] == ["DEBITO", "CREDITO"]
    assert [linea["lado"] for linea in invertida[-1]] == ["CREDITO", "DEBITO"]
    huellas = {
        llamada.args[1]["huella"]
        for llamada in escrituras["insertar_asiento_automatico"].call_args_list
    }
    assert len(huellas) == 2


def test_generar_y_reintentar_evento(operacion, contabilidad, monkeypatch):
    _, escrituras = contabilidad
    with create_engine("sqlite://").begin() as conn:
        assert generar_asiento(conn, operacion) == 10
        cabecera = escrituras["insertar_asiento_automatico"].call_args.args[1]
        lineas = escrituras["insertar_lineas_asiento"].call_args.args[1]
        assert [(l["cuenta"], l["lado"], l["monto"]) for l in lineas] == [
            (4, "DEBITO", Decimal("100.00")),
            (16, "CREDITO", Decimal("100.00")),
        ]
        escrituras["contabilizar_asiento"].assert_called_once_with(conn, 10)
        monkeypatch.setattr(
            repository,
            "buscar_asiento_evento",
            Mock(
                return_value={
                    "IdAsientoContable": 10,
                    "HuellaEventoContable": cabecera["huella"],
                    "Estado": "CONTABILIZADO",
                }
            ),
        )
        assert generar_asiento(conn, operacion) == 10
        with pytest.raises(ErrorContable, match="otro asiento"):
            generar_asiento(conn, replace(operacion, importes={"MONTO": Decimal(200)}))
        escrituras["insertar_asiento_automatico"].assert_called_once()
        evento = cast(Mock, asientos.encolar_evento)
        evento.assert_called_once()
        assert evento.call_args.kwargs["codigo"] == "CON_ASIENTO_AUTOMATICO"
        assert evento.call_args.kwargs["id_objetivo"] == "10"


@pytest.mark.parametrize("caso", ["descuadrado", "no imputable", "cerrado"])
def test_rechaza_configuracion_invalida(operacion, contabilidad, caso, monkeypatch):
    lineas, escrituras = contabilidad
    if caso == "descuadrado":
        lineas.pop()
    elif caso == "no imputable":
        lineas[0]["EsImputable"] = False
    else:
        monkeypatch.setattr(repository, "periodo_abierto", Mock(return_value=False))
    with create_engine("sqlite://").begin() as conn, pytest.raises(ErrorContable):
        generar_asiento(conn, operacion)
    escrituras["insertar_asiento_automatico"].assert_not_called()
    assert cast(Mock, asientos.audit.registrar).call_count == (
        1 if caso == "descuadrado" else 0
    )


def test_rechazo_nativo_de_cuadre_registra_control(operacion, contabilidad):
    _, escrituras = contabilidad
    escrituras["contabilizar_asiento"].side_effect = DBAPIError(
        None, None, Exception("Asiento descuadrado (51403) (SQLExecDirectW)")
    )
    with pytest.raises(DBAPIError), create_engine("sqlite://").begin() as conn:
        generar_asiento(conn, operacion)
    cast(Mock, asientos.encolar_evento).assert_not_called()
    evento = cast(Mock, asientos.audit.registrar).call_args.args[0]
    assert evento.accion == "CON_CONTROL_DESCUADRE"
    assert evento.resultado == "Fallido"


@pytest.mark.parametrize("falla_bandeja", [False, True])
def test_fallo_contable_revierte_operacion(
    operacion, contabilidad, monkeypatch, falla_bandeja
):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE operacion (id int)"))
    monkeypatch.setattr(
        asientos if falla_bandeja else repository,
        "encolar_evento" if falla_bandeja else "contabilizar_asiento",
        Mock(side_effect=RuntimeError),
    )
    with pytest.raises(RuntimeError), engine.begin() as conn:
        conn.execute(text("INSERT INTO operacion VALUES (1)"))
        generar_asiento(conn, operacion)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM operacion")).scalar_one() == 0


@pytest.mark.parametrize(
    ("codigo", "activo", "imputable", "hijas", "permitida"),
    [
        ("2105", True, True, False, True),
        ("299005", True, True, False, True),
        ("21013505", True, True, False, True),
        ("2101350501", True, True, False, True),
        ("2101350501", False, True, False, False),
        ("2101350501", True, False, False, False),
        ("21013505", True, True, True, False),
        ("59", True, True, False, False),
        ("5", True, True, False, False),
    ],
)
def test_cuenta_ordinaria_e201(codigo, activo, imputable, hijas, permitida):
    cuenta = {
        "CodigoCuenta": codigo,
        "Estado": activo,
        "EsImputable": imputable,
        "TieneHijas": hijas,
    }
    assert cuenta_imputable_ordinaria(cuenta) is permitida
