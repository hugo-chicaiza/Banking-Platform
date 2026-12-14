"""Contrato de transporte simulado y validación de resultados."""

import csv
from decimal import Decimal
from io import StringIO
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.modules.interbancarias import lotes
from app.modules.interbancarias.contratos import CorteLote, ResultadoOrden


@pytest.mark.parametrize(
    "peligro", ["=1+1", " +1", "-1", "@SUM(A1)", "\t=1", "\r=1", "\n=1", "\ufeff=1"]
)
def test_csv_neutraliza_sin_romper_utf8_delimitador_o_monto(peligro):
    fila = {
        "IdOrden": 10,
        "CodigoInstitucion": "QA",
        "CuentaDestino": "000001",
        "TipoCuentaDestino": "AHORROS",
        "TipoDocumentoBeneficiario": "QA",
        "DocumentoBeneficiario": "01234",
        "NombreBeneficiario": peligro,
        "Principal": Decimal("5.10"),
        "Concepto": 'Crédito, "prueba"',
    }
    archivo = lotes.serializar([fila])
    assert archivo.endswith(b"\r\n") and not archivo.startswith(b"\xef\xbb\xbf")
    [registro] = list(csv.DictReader(StringIO(archivo.decode("utf-8"), newline="")))
    assert registro["beneficiario"] == "'" + peligro
    assert registro["monto"] == "5.10"
    assert registro["cuenta_destino"] == "000001"
    assert registro["concepto"] == fila["Concepto"]


@pytest.mark.parametrize("valor", [None, [], ["9:00"], ["09:00:00"], ["24:00"]])
def test_cortes_rechaza_parametros_incompletos(monkeypatch, valor):
    from fastapi import HTTPException

    monkeypatch.setattr(lotes.general, "valor", lambda *_: valor)
    with pytest.raises(HTTPException) as error:
        lotes.cortes(Mock(), Mock(), "001")
    assert error.value.status_code == 503


@pytest.mark.parametrize(
    "datos",
    [
        {"resultado": "Confirmada"},
        {"resultado": "Rechazada", "referencia": "x"},
        {"resultado": "Rechazada", "motivo": "QA", "referencia": "x"},
        {"resultado": "Confirmada", "motivo": "QA", "referencia": "\t=0"},
    ],
)
def test_resultados_requieren_los_datos_de_su_propio_tipo(datos):
    with pytest.raises(ValidationError):
        ResultadoOrden.model_validate(datos)


def test_corte_requiere_zona_para_una_clave_fecha_estable():
    with pytest.raises(ValidationError):
        CorteLote.model_validate({"corte": "2026-12-12T09:00:00"})
    assert CorteLote.model_validate(
        {"corte": "2026-12-12T09:00:00-05:00"}
    ).corte.utcoffset()
