"""Recibo de ventanilla de una página, listo para imprimir en papel de 80 mm."""

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from fpdf import FPDF, ViewerPreferences
from fpdf.enums import XPos, YPos

from app.core.pdf.documento import MAX_VALOR, Alineacion, texto_pdf
from app.core.pdf.institucion import Institucion
from app.modules.parametros.diseno_comprobante import DisenoComprobante

_ANCHO = 80
_MARGEN = 4
_ECUADOR = ZoneInfo("America/Guayaquil")
_SEPARADORES = str.maketrans({",": ".", ".": ","})


def _texto(valor: object) -> str:
    if isinstance(valor, Decimal):
        signo = "-" if valor < 0 else ""
        return f"{signo}${abs(valor):,.2f}".translate(_SEPARADORES)
    if isinstance(valor, datetime):
        # SQL devuelve las horas de ventanilla sin offset, ya en hora continental.
        local = valor.astimezone(_ECUADOR) if valor.tzinfo is not None else valor
        return local.strftime("%d/%m/%Y %H:%M:%S")
    if isinstance(valor, date):
        return valor.strftime("%d/%m/%Y")
    return texto_pdf(valor, max_largo=MAX_VALOR, multilinea=False)


def _bloque(
    pdf: FPDF,
    valor: object,
    *,
    puntos: int,
    alto: float,
    ancho: float = 0,
    negrita: bool = False,
    alineacion: Alineacion = "L",
) -> None:
    pdf.set_font("Helvetica", "B" if negrita else "", puntos)
    texto = _texto(valor)
    if isinstance(valor, Decimal):
        disponible = (ancho or pdf.epw) - 2 * pdf.c_margin - 0.2
        medido = pdf.get_string_width(texto)
        if medido > disponible:
            pdf.set_font_size(puntos * disponible / medido)
        pdf.cell(
            ancho, alto, texto, align=alineacion, new_x=XPos.LMARGIN, new_y=YPos.NEXT
        )
        return
    pdf.multi_cell(
        ancho,
        alto,
        texto,
        align=alineacion,
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
        markdown=False,
    )


def _fila(pdf: FPDF, etiqueta: str, valor: object, *, fuerte: bool = False) -> None:
    ancho_etiqueta = 33 if isinstance(valor, Decimal) else 24
    y = pdf.get_y()
    _bloque(pdf, etiqueta, puntos=8, alto=4, ancho=ancho_etiqueta, negrita=fuerte)
    fin_etiqueta = pdf.get_y()
    pdf.set_xy(pdf.l_margin + ancho_etiqueta, y)
    _bloque(
        pdf,
        valor,
        puntos=12 if fuerte else 9,
        alto=5 if fuerte else 4.6,
        negrita=fuerte,
        alineacion="R",
    )
    pdf.set_y(max(fin_etiqueta, pdf.get_y()) + 0.6)


def _separador(pdf: FPDF, compacto: bool) -> None:
    pdf.ln(0.5 if compacto else 1.2)
    y = pdf.get_y()
    pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
    pdf.ln(0.8 if compacto else 2)


def _dibujar(
    pdf: FPDF,
    institucion: Institucion,
    campos: list[tuple[str, object]],
    estado: str,
    reimpresion: bool,
    rotulo_persona: str,
    diseno: DisenoComprobante | None,
) -> None:
    datos = dict(campos)
    compacto = diseno is not None and diseno.formato == "COMPACTO"
    pdf.set_margins(_MARGEN, _MARGEN, _MARGEN)
    pdf.set_auto_page_break(False)
    pdf.set_line_width(0.22)
    pdf.set_draw_color(95)
    pdf.add_page()

    _bloque(pdf, "EnquoCoop", puntos=13, alto=6.5, negrita=True, alineacion="C")
    if institucion.nombre.strip().casefold() != "enquocoop":
        _bloque(pdf, institucion.nombre, puntos=9, alto=4, alineacion="C")
    if institucion.ruc:
        _bloque(pdf, f"RUC {institucion.ruc}", puntos=8, alto=3.5, alineacion="C")
    if diseno:
        _bloque(pdf, diseno.titulo, puntos=11, alto=5.5, negrita=True, alineacion="C")
    _separador(pdf, compacto)
    _bloque(pdf, datos["Operación"], puntos=15, alto=7.6, negrita=True, alineacion="C")
    if reimpresion:
        pdf.ln(2.2)
        _bloque(pdf, "REIMPRESIÓN", puntos=8, alto=4, negrita=True, alineacion="C")
    pdf.ln(1.5)
    _fila(pdf, "Comprobante", datos["Comprobante"])
    _fila(pdf, "Fecha y hora", datos["Fecha de operación"])
    _fila(pdf, "Agencia", datos["Agencia"])
    _fila(pdf, "Cajero", datos["Cajero"])
    _fila(pdf, "Estado", estado)

    _separador(pdf, compacto)
    for etiqueta in (
        "Comprobante reversado",
        "Cuenta",
        "Cuenta destino",
        "En ventanilla",
    ):
        if etiqueta in datos:
            _fila(
                pdf,
                rotulo_persona if etiqueta == "En ventanilla" else etiqueta,
                datos[etiqueta],
            )

    _separador(pdf, compacto)
    for etiqueta, valor in campos:
        if isinstance(valor, Decimal):
            destacado = etiqueta == "Monto" or etiqueta.startswith("Total ")
            if etiqueta.startswith("Total "):
                _separador(pdf, compacto)
            _fila(pdf, etiqueta, valor, fuerte=destacado)

    _separador(pdf, compacto)
    for etiqueta in ("Fecha contable", "Generado por", "Generado el"):
        _fila(pdf, etiqueta, datos[etiqueta])
    if codigo := datos.get("Código de verificación"):
        _separador(pdf, compacto)
        _bloque(pdf, "Código de verificación", puntos=8, alto=4, alineacion="C")
        _bloque(pdf, codigo, puntos=9, alto=4.6, alineacion="C")
    if diseno and diseno.pie:
        _separador(pdf, compacto)
        _bloque(pdf, diseno.pie, puntos=8, alto=3.8, alineacion="C")


def generar_recibo(
    institucion: Institucion,
    campos: list[tuple[str, object]],
    estado: str,
    reimpresion: bool,
    *,
    rotulo_persona: str = "En ventanilla",
    diseno: DisenoComprobante | None = None,
) -> bytes:
    # Medir con el mismo ancho, fuente y saltos que se usarán para imprimir.
    medida = FPDF(unit="mm", format=(_ANCHO, 297))
    _dibujar(medida, institucion, campos, estado, reimpresion, rotulo_persona, diseno)
    pdf = FPDF(unit="mm", format=(_ANCHO, medida.get_y() + _MARGEN))
    pdf.set_title("Comprobante de ventanilla")
    pdf.viewer_preferences = ViewerPreferences(print_scaling="None")
    _dibujar(pdf, institucion, campos, estado, reimpresion, rotulo_persona, diseno)
    return bytes(pdf.output())
