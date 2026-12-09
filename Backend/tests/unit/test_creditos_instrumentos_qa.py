import re
import zlib
from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject

from app.core.documentos.analisis import LIMPIO, analizar
from app.core.pdf import Institucion
from app.modules.creditos.amortizacion import calcular_plan
from app.modules.creditos.instrumentos_qa import (
    DatosInstrumentoQA,
    TipoInstrumento,
    renderizar_propuesta_qa,
)
from app.modules.creditos.schemas import Simulacion, SistemaAmortizacion


@pytest.fixture
def datos():
    fecha = date(2026, 12, 1)
    tasa = Decimal("0.10")
    plan = calcular_plan(
        monto=Decimal(300),
        plazo_meses=3,
        tasa_nominal_anual=tasa,
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=date(2027, 1, 1),
        seguros=[],
        impuestos=[],
    )
    simulacion = Simulacion(
        tasa_nominal_anual=tasa,
        cuota_referencial=plan[0].valor,
        total_intereses=sum((c.interes for c in plan), Decimal(0)),
        total_seguros=Decimal(0),
        total_impuestos=Decimal(0),
        costo_total=sum((c.valor for c in plan), Decimal(0)),
        plan=plan,
    )
    return DatosInstrumentoQA(
        numero_solicitud="QA-1",
        titular_sintetico="Cliente ficticio",
        fecha=fecha,
        monto=Decimal(300),
        plazo_meses=3,
        sistema=SistemaAmortizacion.FRANCES,
        version_plan=1,
        plan=simulacion,
    )


@pytest.mark.parametrize("tipo", ["PAGARE", "CONTRATO"])
def test_renderiza_propuestas_con_generador_institucional(datos, tipo: TipoInstrumento):
    pdf = renderizar_propuesta_qa(tipo, datos, Institucion(nombre="Cooperativa QA"))
    assert pdf.startswith(b"%PDF")
    texto = b"".join(
        zlib.decompress(pdf[m.end() : m.end() + int(m.group(1))])
        for m in re.finditer(
            rb"/Filter /FlateDecode\s+/Length (\d+)\s*>>\s*stream\n", pdf
        )
    )
    assert b"BORRADOR QA" in texto and b"SIN VALIDEZ" in texto


def test_rechaza_montos_distintos_del_plan(datos):
    with pytest.raises(ValueError, match="principal o plazo"):
        renderizar_propuesta_qa(
            "PAGARE",
            datos.model_copy(update={"monto": Decimal(301)}),
            Institucion(nombre="Cooperativa QA"),
        )


@pytest.mark.parametrize("tipo", ["PAGARE", "CONTRATO"])
def test_campos_rellenables_se_guardan_y_pasan_analisis(datos, tipo):
    original = renderizar_propuesta_qa(
        tipo, datos, Institucion(nombre="Cooperativa QA")
    )
    writer = PdfWriter(clone_from=BytesIO(original))
    valores = {
        "titular": "Persona QA",
        "garante": "Garante QA",
        "representante": "Asesor QA",
    }
    if tipo == "CONTRATO":
        valores.update(cuenta_debito="Cuenta QA", debito_parcial="Si")
    assert set(writer.get_fields() or {}) == set(valores)
    writer.update_page_form_field_values(
        writer.pages[-1], valores, auto_regenerate=False
    )
    salida = BytesIO()
    writer.write(salida)
    lector = PdfReader(salida)
    assert lector.get_form_text_fields() == valores
    anotaciones = lector.pages[-1]["/Annots"]
    assert isinstance(anotaciones, ArrayObject)
    for anotacion in anotaciones:
        campo = anotacion.get_object()
        assert campo["/V"] == valores[campo["/T"]]
        assert campo["/AP"]["/N"].get_data()
    assert analizar(salida.getvalue(), "application/pdf", reputacion=False) == LIMPIO
