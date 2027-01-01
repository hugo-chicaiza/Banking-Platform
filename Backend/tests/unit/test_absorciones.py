"""PAR-I09.2 (#895): simulación de la absorción. Datos sintéticos."""

from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.modules.clientes import service as clientes
from app.modules.clientes.schemas import RiesgoCreate
from app.modules.sistema.absorciones.simulacion import (
    estado_de,
    riesgo_de,
    simular,
)


def _cliente(numero: str, identificacion: str) -> dict[str, str]:
    return {
        "numeroAnterior": numero,
        "identificacion": identificacion,
        "tipoDocumento": "PAS",
        "tipoCliente": "Natural",
        "nombres": "Persona",
        "apellidos": "Sintetica",
        "fechaNacimiento": "1990-01-01",
        "telefonoCelular": "0990000000",
        "email": "persona@example.com",
        "consentimientoDatos": "true",
        "esPEP": "NO",
        "idCiudad": "1",
        "calleDireccion": "Calle 1",
        "referenciaUbicacion": "Junto al parque",
    }


def _simular(balance_depositos: str, clientes=None):
    clientes = clientes or [_cliente(f"A-{i}", f"P{i}") for i in range(1, 6)]
    return simular(
        {
            "CLIENTES": clientes,
            "CUENTAS": [
                {
                    "numeroAnterior": f"C-{i}",
                    "clienteAnterior": f"A-{i}",
                    "codigoSubProducto": "AHO",
                    "saldo": "100.10",
                }
                for i in range(1, 6)
            ],
            "BALANCE": [
                {"codigoCuenta": "210101", "saldo": balance_depositos},
                {"codigoCuenta": "110101", "saldo": balance_depositos},
            ],
        },
        {
            ("SUBPRODUCTO", "AHO"): "AH01",
            ("CUENTA_CONTABLE", "210101"): "2101",
            ("CUENTA_CONTABLE", "110101"): "1101",
        },
        subproductos={"AH01": "2101"},
        cuentas_contables={"2101": "ACREEDORA", "1101": "DEUDORA"},
        existe_cliente=lambda i: i == "P1",
        revisar_alta=lambda _: None,
        revisar_riesgo=lambda _: None,
        numeros_usados=set(),
    )


def test_cinco_socios_con_uno_repetido_dan_cuatro_nuevos_y_cuadran() -> None:
    r = _simular("500.50")
    assert (r.clientes, r.nuevos, r.unidos, r.cuentas) == (5, 4, 1, 5)
    assert [(x.numero_fila, x.numero_anterior) for x in r.repetidos] == [(1, "A-1")]
    assert r.total_cuentas == Decimal("500.50")
    assert r.puede_confirmar and not r.hallazgos and not r.sin_equivalencia


def test_un_centavo_de_diferencia_impide_confirmar_y_senala_la_cuenta() -> None:
    r = _simular("500.51")
    assert not r.puede_confirmar
    assert [(c.codigo_cuenta, c.diferencia) for c in r.cuadre] == [
        ("2101", Decimal("0.01"))
    ]


def test_fila_incompleta_y_codigo_sin_equivalencia_se_informan() -> None:
    clientes = [_cliente(f"A-{i}", f"P{i}") for i in range(1, 6)]
    clientes[2].pop("telefonoCelular")
    r = _simular("500.50", clientes)
    assert [(h.anexo, h.numero_fila) for h in r.hallazgos] == [("CLIENTES", 3)]
    assert "telefonoCelular" in r.hallazgos[0].motivo
    assert not r.puede_confirmar

    sin_mapa = simular(
        {"CUENTAS": [{"numeroAnterior": "C-1", "clienteAnterior": "x", "saldo": "1"}]},
        {},
        subproductos={},
        cuentas_contables={},
        existe_cliente=lambda _: False,
        revisar_alta=lambda _: None,
        revisar_riesgo=lambda _: None,
        numeros_usados=set(),
    )
    assert not sin_mapa.puede_confirmar


def test_cuenta_bloqueada_sin_motivo_no_pasa() -> None:
    assert estado_de({}) == ("Activa", "")
    assert estado_de({"estado": "bloqueada", "motivo": "Orden"}) == (
        "Bloqueada",
        "Orden",
    )
    assert estado_de({"estado": "BLOQUEADA"})[0] is None
    assert estado_de({"estado": "CERRADA"})[0] is None


def test_socio_existente_no_activo_se_informa() -> None:
    def existe(_: str) -> bool:
        raise HTTPException(422, {"message": "No está Activa."})

    r = simular(
        {"CLIENTES": [_cliente("A-1", "P1")]},
        {},
        subproductos={},
        cuentas_contables={},
        existe_cliente=existe,
        revisar_alta=lambda _: None,
        revisar_riesgo=lambda _: None,
        numeros_usados=set(),
    )
    assert [h.motivo for h in r.hallazgos] == ["No está Activa."]
    assert not r.puede_confirmar


def test_la_declaracion_de_riesgo_no_se_supone() -> None:
    declarado = riesgo_de({"esPEP": False, "antecedentes": "3; 5"})
    assert (declarado.es_pep, declarado.antecedentes) == (False, [3, 5])
    assert riesgo_de({"esPEP": "si"}).es_pep
    clientes = [_cliente(f"A-{i}", f"P{i}") for i in range(1, 6)]
    del clientes[1]["esPEP"]
    r = _simular("500.50", clientes)
    assert [(h.anexo, h.numero_fila) for h in r.hallazgos] == [("CLIENTES", 2)]
    assert "esPEP" in r.hallazgos[0].motivo and not r.puede_confirmar


def test_solo_pasa_lo_que_se_aprueba_sin_supervisor(monkeypatch) -> None:
    monkeypatch.setattr(clientes, "validar_datos_riesgo", lambda *_: 12)

    def exigir(pep: bool) -> None:
        declarado = RiesgoCreate.model_validate({"esPEP": pep})
        clientes.exigir_evaluacion_inmediata(None, declarado, date(2026, 12, 31))  # type: ignore[arg-type]

    exigir(False)
    with pytest.raises(HTTPException) as error:
        exigir(True)
    assert error.value.status_code == 422
