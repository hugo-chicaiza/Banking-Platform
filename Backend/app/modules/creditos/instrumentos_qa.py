"""Propuestas para revisión institucional. Sin ruta de emisión ni persistencia oficial."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.pdf import DocumentoPdf, Institucion
from app.modules.creditos.schemas import Simulacion, SistemaAmortizacion

TipoInstrumento = Literal["PAGARE", "CONTRATO"]


class DatosInstrumentoQA(BaseModel):
    model_config = ConfigDict(extra="forbid")
    numero_solicitud: str = Field(min_length=1, max_length=30)
    titular_sintetico: str = Field(min_length=1, max_length=100)
    fecha: date
    monto: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    plazo_meses: int = Field(gt=0, le=600)
    sistema: SistemaAmortizacion
    version_plan: int = Field(gt=0, le=32767)
    plan: Simulacion


class PlantillaQA(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=1, max_length=40)
    clausulas: tuple[str, ...] = Field(min_length=1, max_length=15)


PROPUESTAS = {
    "PAGARE": PlantillaQA(
        version="QA-1",
        clausulas=(
            (
                "Obligación propuesta. El titular reconocería a favor de la Cooperativa el principal indicado, "
                "sujeto al desembolso y a las condiciones cuya versión se identifica en este borrador."
            ),
            "Pago. Las fechas, cuotas y conceptos corresponderían al plan de amortización adjunto.",
            "Vencimiento e incumplimiento. Los efectos, notificaciones y costos aplicables requieren aprobación institucional.",
        ),
    ),
    "CONTRATO": PlantillaQA(
        version="QA-1",
        clausulas=(
            "Objeto y partes. La Cooperativa y el titular identificarían el crédito y sus condiciones económicas.",
            "Desembolso. Estaría sujeto a la verificación de documentos, garantías, seguro y cuenta destino.",
            "Pago y liquidación. Los importes, fechas y distribución se remitirían al plan versionado.",
            "Garantías y seguro. Su alcance, aceptación y evidencia se documentarían por separado.",
            "Incumplimiento, tratamiento de datos y comunicaciones. Su redacción definitiva queda para revisión institucional.",
        ),
    ),
}


def renderizar_propuesta_qa(
    tipo: TipoInstrumento,
    datos: DatosInstrumentoQA,
    institucion: Institucion,
    *,
    plantilla: PlantillaQA | None = None,
) -> bytes:
    if (
        len(datos.plan.plan) != datos.plazo_meses
        or sum((cuota.capital for cuota in datos.plan.plan), Decimal(0)) != datos.monto
    ):
        raise ValueError("El principal o plazo no coincide con el plan.")
    propuesta = plantilla or PROPUESTAS[tipo]
    if any(not texto.strip() or len(texto) > 1400 for texto in propuesta.clausulas):
        raise ValueError("Contenido de plantilla QA invalido.")
    titulo = "Pagaré" if tipo == "PAGARE" else "Contrato de crédito"
    documento = DocumentoPdf(
        titulo + " - BORRADOR QA", institucion=institucion, generado_por="QA"
    )
    documento.parrafo(
        "BORRADOR QA - SIN VALIDEZ - PENDIENTE DE APROBACIÓN INSTITUCIONAL",
        negrita=True,
    )
    documento.campos(
        [
            ("Plantilla", propuesta.version),
            ("Solicitud", datos.numero_solicitud),
            ("Titular sintético", datos.titular_sintetico),
            ("Fecha", datos.fecha.isoformat()),
            ("Principal", f"USD {datos.monto:.2f}"),
            ("Plazo en meses", datos.plazo_meses),
            ("Sistema", datos.sistema.value),
            ("Plan versión", datos.version_plan),
            ("Tasa nominal anual", f"{datos.plan.tasa_nominal_anual * 100:.2f}%"),
            ("Primera cuota", f"USD {datos.plan.cuota_referencial:.2f}"),
            ("Intereses", f"USD {datos.plan.total_intereses:.2f}"),
            (
                "Seguros e impuestos",
                f"USD {datos.plan.total_seguros + datos.plan.total_impuestos:.2f}",
            ),
            ("Total del plan", f"USD {datos.plan.costo_total:.2f}"),
        ]
    )
    for numero, clausula in enumerate(propuesta.clausulas, start=1):
        documento.parrafo(f"{numero}. {clausula}")
    documento.parrafo(
        "Espacios de revisión QA: titular / Cooperativa / garantes cuando corresponda."
    )
    documento.parrafo("BORRADOR QA - SIN VALIDEZ", negrita=True)
    return documento.contenido()
