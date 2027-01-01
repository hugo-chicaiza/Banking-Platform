"""La columna Crédito del PDF se compara celda a celda, no por subcadena."""

from app.core.pdf.documento import DocumentoPdf
from scripts.probar_criterios_ais import _columna_pdf


def test_columna_exacta_sin_filtros_ni_otras_columnas():
    doc = DocumentoPdf("Cartera", generado_por="x")
    doc.campos([("Corte", "2027-01-01")])
    columnas = ["Agencia", "Estado", "Detalle", "Crédito", "Asesor", "Días", "Capital"]
    credito = ["001", "Vencida", "Crédito", "12345678901234567", 12, 90, "1.00"]
    corto = ["001", "Por vencer", "Crédito", "7", 1, 0, "100.00"]
    doc.tabla(columnas, [corto, credito] * 40)
    assert _columna_pdf(doc.contenido(), "Crédito", "Detalle", "Asesor") == {
        "7",
        "12345678901234567",
    }
