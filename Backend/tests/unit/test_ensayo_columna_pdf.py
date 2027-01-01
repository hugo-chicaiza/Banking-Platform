"""La columna Crédito del PDF de cartera (CRE-01) se compara celda a celda."""

from decimal import Decimal

from app.core.security.auth import Usuario
from app.modules.reportes import cartera, service
from app.modules.reportes.definicion import obtener
from scripts.probar_criterios_ais import _columna_pdf


def test_columna_del_pdf_real_sin_filtros_ni_totales(monkeypatch):
    monkeypatch.setattr(service.pdf_tool, "institucion_actual", lambda _: None)
    numeros = {str(1000 + i) for i in range(120)} | {"7", "12345678901234567"}
    filas = cartera._agrupar(
        [
            {
                "agencia": "001",
                "estado": "Por vencer",
                "tipo_fila": "Crédito",
                "credito": numero,
                "asesor": 12,
                "dias_mora": 0,
                "capital": Decimal("100.00"),
                "subtotal": None,
            }
            for numero in sorted(numeros)
        ]
    )
    definicion = obtener("CRE-01")
    assert definicion is not None
    pdf = service._construir_pdf(
        None,  # type: ignore[arg-type]
        definicion,
        "Cartera",
        {"corte": "2027-01-01"},
        filas,
        Usuario("u", "s", None, "Operador", "", ("ADMIN",), ()),
    )
    assert _columna_pdf(pdf, "Crédito", "Detalle", "Asesor") == numeros
