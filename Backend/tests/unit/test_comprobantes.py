from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any, Self
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from pypdf import PdfReader
from pypdf.generic import ArrayObject
from sqlalchemy.exc import OperationalError

from app.core.pdf.institucion import Institucion
from app.modules.parametros.diseno_comprobante import DisenoComprobante
from app.modules.transacciones import comprobantes
from app.modules.transacciones.recibo_pdf import generar_recibo
from tests.caja_contexto import usuario


@pytest.mark.parametrize("reimpresion", [False, True])
@pytest.mark.parametrize(
    ("tipo", "operacion", "titulo", "total"),
    [
        ("Deposito", "Normal", "Depósito", "Total acreditado"),
        ("Aporte_Certificado", "Normal", "Aporte a certificados", "Total acreditado"),
        (
            "Aporte_Certificado",
            "Reverso",
            "Reverso de aporte a certificados",
            "Total reversado",
        ),
        (
            "Redencion_Certificado",
            "Normal",
            "Pago de redención de certificados",
            "Total debitado",
        ),
    ],
)
def test_pdf_registra_impresion_y_auditoria(
    monkeypatch: pytest.MonkeyPatch,
    reimpresion: bool,
    tipo: str,
    operacion: str,
    titulo: str,
    total: str,
) -> None:
    actor = replace(usuario("CAJERO"), id_interno=7)
    conn = MagicMock()
    instante = datetime(2026, 11, 30, 12)
    personalizable = tipo == "Deposito" and not reimpresion
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "NumeroComprobante": "COMP-001",
        "TipoTransaccion": tipo,
        "TipoOperacion": operacion,
        "IdTransaccionRelacionada": 2 if operacion == "Reverso" else None,
        "ComprobanteOriginal": "APO-001" if operacion == "Reverso" else None,
        "Monto": Decimal("100.00"),
        "Estado": "Completada",
        "FechaHoraSistema": instante,
        "FechaContable": date(2026, 11, 30),
        "Terminacion": "1234",
        "TerminacionDestino": None,
        "RolPersona": "Titular" if personalizable else "Autorizado",
        "DocumentoVerificado": False,
        "Persona": "Cliente QA",
        "CreadoPor": 7,
        "Reimpresion": reimpresion,
        "ImpresoEn": instante,
    }
    auditoria = MagicMock()
    monkeypatch.setattr(comprobantes, "auditar", auditoria)
    monkeypatch.setattr(
        comprobantes, "institucion_actual", lambda _: Institucion("Lab")
    )
    monkeypatch.setattr(comprobantes, "comision_de", lambda *_: Decimal("0.00"))
    monkeypatch.setattr(
        comprobantes, "rotulo_cliente_para_comprobante", lambda _: "<Socio>"
    )
    monkeypatch.setattr(comprobantes.diseno_comprobante, "leer", lambda _: None)
    nombres: list[object] = []
    monkeypatch.setattr(
        comprobantes,
        "_nombre_cajero",
        lambda creado_por, *_: nombres.append(creado_por) or "Ana",
    )

    contenido = comprobantes.imprimir(conn, actor, 1, "127.0.0.1")

    assert nombres == [7]

    assert contenido.startswith(b"%PDF")
    pagina = PdfReader(BytesIO(contenido)).pages[0]
    texto = pagina.extract_text()
    assert float(pagina.mediabox.width) / 72 * 25.4 == pytest.approx(80, abs=0.01)
    assert titulo in " ".join(texto.split())
    assert total in texto
    assert "****1234" in texto
    assert ("<Socio>" in texto) is personalizable
    assert ("En ventanilla" in texto) is (not personalizable and operacion != "Reverso")
    assert ("APO-001" in texto) is (operacion == "Reverso")
    assert "$100,00" in texto and "$0,00" in texto
    assert "30/11/2026 12:00:00" in texto
    assert ("REIMPRESIÓN" in texto) is reimpresion
    assert conn.execute.call_args.args[1] == {
        "id": 1,
        "tipo": "Reimpresion" if reimpresion else "Original",
        "actor": 7,
    }
    assert auditoria.call_args.args[0] == (
        "TRX_COMPROBANTE_REIMPRESO" if reimpresion else "TRX_COMPROBANTE_IMPRESO"
    )
    registro = auditoria.return_value.__enter__.return_value
    registro.confirmar.assert_called_once_with(conn)


def _lineas(
    monkeypatch: pytest.MonkeyPatch,
    reimpresion: bool = False,
    impuesto: Decimal = Decimal(0),
    **cambios: Any,
) -> dict[str, object]:
    monkeypatch.setattr(comprobantes, "_impuesto", lambda *_: impuesto)
    monkeypatch.setattr(comprobantes, "comision_de", lambda *_: Decimal("0.50"))
    conn = MagicMock()
    conn.execute.return_value.scalar_one.return_value = Decimal("0.25")
    conn.execute.return_value.scalar_one_or_none.return_value = Decimal("899.50")
    fila = {
        "TipoTransaccion": "Retiro",
        "Monto": Decimal("100.00"),
        "FechaHoraSistema": datetime(2026, 11, 30, 12),
        "FechaContable": date(2026, 11, 30),
        "Terminacion": "1234",
        "TerminacionDestino": None,
        "RolPersona": "Titular",
        "DocumentoVerificado": True,
        "Persona": "Luz Prueba",
        "Cajero": "Ana",
        "ImpresoEn": datetime(2026, 11, 30, 12),
        **cambios,
    }
    actor = usuario("CAJERO")
    return dict(
        comprobantes._lineas(conn, fila, 1, "COMP-1", "001", actor, reimpresion)  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("rol", ["Titular", "Autorizado"])
def test_saldo_para_titular_o_autorizado_verificado(
    monkeypatch: pytest.MonkeyPatch, rol: str
) -> None:
    lineas = _lineas(monkeypatch, RolPersona=rol)
    assert lineas["Saldo posterior"] == Decimal("899.50")
    assert lineas["En ventanilla"] == "Luz Prueba"


@pytest.mark.parametrize(
    ("reimpresion", "cambios"),
    [
        (False, {"RolPersona": "Tercero"}),
        (False, {"RolPersona": None, "DocumentoVerificado": None, "Persona": None}),
        (False, {"DocumentoVerificado": False}),
        (True, {}),
    ],
)
def test_saldo_omitido(
    monkeypatch: pytest.MonkeyPatch, reimpresion: bool, cambios: dict[str, Any]
) -> None:
    assert "Saldo posterior" not in _lineas(monkeypatch, reimpresion, **cambios)


def test_transferencia_enmascara_ambas_cuentas_y_usa_comision_del_origen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lineas = _lineas(
        monkeypatch, TipoTransaccion="Transferencia_Enviada", TerminacionDestino="9876"
    )
    assert lineas["Operación"] == "Transferencia interna"
    assert lineas["Cuenta"] == "****1234"
    assert lineas["Cuenta destino"] == "****9876"
    assert lineas["Comisión"] == Decimal("0.25")
    assert lineas["Total debitado"] == Decimal("100.25")


def test_el_impuesto_se_separa_de_la_comision(monkeypatch: pytest.MonkeyPatch) -> None:
    lineas = _lineas(monkeypatch, impuesto=Decimal("0.07"))
    assert lineas["Comisión"] == Decimal("0.43")
    assert lineas["Impuesto de la comisión"] == Decimal("0.07")
    assert lineas["Total debitado"] == Decimal("100.50")
    sin_impuesto = _lineas(monkeypatch)
    assert sin_impuesto["Comisión"] == Decimal("0.50")
    assert "Impuesto de la comisión" not in sin_impuesto


def test_total_del_deposito_es_el_abono_neto(monkeypatch: pytest.MonkeyPatch) -> None:
    lineas = _lineas(monkeypatch, TipoTransaccion="Deposito", impuesto=Decimal("0.07"))
    assert lineas["Total acreditado"] == Decimal("99.50")


def test_recibo_de_80_mm_crece_con_sus_campos_y_conserva_los_importes() -> None:
    instante = datetime(2026, 12, 17, 2, 3, 4, tzinfo=UTC)
    campos: list[tuple[str, object]] = [
        ("Operación", "Transferencia interna"),
        ("Comprobante", "00000123"),
        ("Fecha de operación", instante),
        ("Agencia", "002"),
        ("Cajero", "Operadora ficticia"),
        ("Cuenta", "****0007"),
        ("Monto", Decimal("9999999999999999.99")),
        ("Comisión", Decimal("0.01")),
        ("Impuesto de la comisión", Decimal(0)),
        ("Total debitado", Decimal("10000000000000000.00")),
        ("Fecha contable", date(2026, 12, 16)),
        ("Generado por", "Operadora ficticia"),
        ("Generado el", instante),
    ]
    entidad = Institucion("EnquoCoop")
    original = PdfReader(BytesIO(generar_recibo(entidad, campos, "Completada", False)))
    nombre_largo = "NOMBRE FICTICIO " * 18 + "TERMINA"
    extras: list[tuple[str, object]] = [
        ("En ventanilla", nombre_largo),
        ("Cuenta destino", "****0020"),
    ]
    larga = PdfReader(
        BytesIO(generar_recibo(entidad, [*campos, *extras], "Completada", True))
    )
    assert len(original.pages) == len(larga.pages) == 1
    corta, completa = original.pages[0], larga.pages[0]
    assert float(completa.mediabox.width) == pytest.approx(80 * 72 / 25.4, abs=0.01)
    assert completa.mediabox.height > corta.mediabox.height
    preferencias = larga.viewer_preferences
    assert preferencias is not None and preferencias["/PrintScaling"] == "/None"
    texto = completa.extract_text()
    assert "00000123" in texto and "002" in texto
    assert "****0007" in texto and "****0020" in texto
    assert "16/12/2026 21:03:04" in texto
    for importe in (
        "$9.999.999.999.999.999,99",
        "$10.000.000.000.000.000,00",
        "$0,01",
        "$0,00",
    ):
        assert importe in texto
        assert importe in corta.extract_text()
    assert "TERMINA" in texto and "REIMPRESIÓN" in texto

    # REQ asvs 1.3.7
    # REQ cruce K-SEG-04
    titulo = "{{ 7 * 7 }} <svg/onload=alert(1)>"
    pie = "<script>alert(2)</script>"
    diseno = DisenoComprobante(titulo=titulo, pie=pie, formato="COMPACTO")
    configurado = PdfReader(
        BytesIO(generar_recibo(entidad, campos, "Completada", False, diseno=diseno))
    )
    texto = " ".join(configurado.pages[0].extract_text().split())
    assert titulo in texto and pie in texto
    raiz = configurado.root_object
    accion_apertura = raiz["/OpenAction"]
    assert isinstance(accion_apertura, ArrayObject) and accion_apertura[1] == "/FitH"
    assert "/Names" not in raiz and "/AA" not in raiz
    assert "/Annots" not in configurado.pages[0]


@pytest.mark.parametrize(("columna", "esperado"), [(None, 0), (9, Decimal("0.07"))])
def test_impuesto_sin_la_migracion_de_e705(
    columna: int | None, esperado: Decimal
) -> None:
    conn = MagicMock()
    conn.execute.return_value.scalar.return_value = columna
    conn.execute.return_value.scalar_one.return_value = Decimal("0.07")
    assert comprobantes._impuesto(conn, 1) == esperado


@pytest.mark.parametrize("terminacion", [None, "", "123", "12a4"])
def test_terminacion_invalida_no_se_muestra(terminacion: str | None) -> None:
    assert comprobantes._enmascarar(terminacion) == "****"


def test_comprobante_de_reverso_usa_la_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E7-08 (#405): reverso con su comprobante, el reversado y la comisión devuelta."""
    origenes: list[int] = []
    monkeypatch.setattr(
        comprobantes,
        "comision_de",
        lambda _c, id_: origenes.append(id_) or Decimal("0.50"),
    )
    monkeypatch.setattr(comprobantes, "_impuesto", lambda *_: Decimal("0.07"))
    fila = {
        "TipoTransaccion": "Aporte_Certificado",
        "TipoOperacion": "Reverso",
        "IdTransaccionRelacionada": 40,
        "ComprobanteOriginal": "VEN-001-0000040 ",
        "Monto": Decimal("60.00"),
        "FechaHoraSistema": datetime(2026, 11, 30, 12),
        "FechaContable": date(2026, 11, 30),
        "Terminacion": "1234",
        "TerminacionDestino": None,
        "RolPersona": "Titular",
        "DocumentoVerificado": True,
        "Persona": "Luz Prueba",
        "Cajero": "Ana",
        "ImpresoEn": datetime(2026, 11, 30, 12),
    }
    lineas = dict(
        comprobantes._lineas(
            MagicMock(),
            fila,
            41,
            "VEN-001-0000041",
            "001",
            usuario("CAJERO"),
            False,
        )
    )
    assert origenes == [40]
    assert lineas["Operación"] == "Reverso de aporte a certificados"
    assert lineas["Comprobante reversado"] == "VEN-001-0000040"
    assert lineas["Comisión devuelta"] == Decimal("0.43")
    assert lineas["Impuesto devuelto"] == Decimal("0.07")
    assert "Comisión" not in lineas
    assert "Saldo posterior" not in lineas
    assert "En ventanilla" not in lineas

    # PAR-I04 (#872): con un tipo propio, la operación lleva el nombre de la cooperativa.
    def operacion(tipo_operacion: str) -> object:
        propia = {
            **fila,
            "TipoTransaccion": "Deposito",
            "TipoOperacion": tipo_operacion,
            "NombreTipoPropio": "Depósito de remesas",
        }
        return dict(
            comprobantes._lineas(
                MagicMock(), propia, 41, "1", "001", usuario("CAJERO"), True
            )
        )["Operación"]

    assert operacion("Normal") == "Depósito de remesas"
    assert operacion("Reverso") == "Reverso de Depósito de remesas"


def test_la_consulta_de_cooperativa_no_une_tablas_de_seguridad(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """QA Azure traceId deec20fc (500): Organizacion.Usuarios está en SeguridadDB.

    Unirla en la consulta de CooperativaDB fallaba con «Invalid object name»; las
    pruebas SQL lo ocultaban creando una tabla ficticia en la copia de Cooperativa."""
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = None
    with pytest.raises(HTTPException):
        comprobantes.imprimir(
            conn, replace(usuario("CAJERO"), id_interno=7), 1, "127.0.0.1"
        )
    consulta = str(conn.execute.call_args_list[0].args[0])
    assert "Transacciones.Transaccion" in consulta
    assert "Organizacion.Usuarios" not in consulta
    assert "t.CreadoPor" in consulta


class _Seguridad:
    def __init__(self, nombre: str | None = None, error: bool = False) -> None:
        self.nombre, self.error, self.parametros = nombre, error, None

    def connect(self) -> "_Seguridad":
        return self

    def __enter__(self) -> Self:
        if self.error:
            raise OperationalError("SELECT", {}, Exception("sin red"))
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, _sql: object, parametros: dict[str, object]) -> MagicMock:
        self.parametros = parametros  # type: ignore[assignment]
        resultado = MagicMock()
        resultado.scalar_one_or_none.return_value = self.nombre
        return resultado


def test_nombre_del_cajero_sale_de_seguridad(monkeypatch: pytest.MonkeyPatch) -> None:
    seguridad = _Seguridad("Ana Cajera")
    bases: list[str] = []
    monkeypatch.setattr(
        comprobantes, "get_engine", lambda base: bases.append(base) or seguridad
    )
    actor = replace(usuario("CAJERO"), id_interno=9)
    assert comprobantes._nombre_cajero(7, actor, 9) == "Ana Cajera"
    assert bases == ["seguridad"]
    assert seguridad.parametros == {"id": 7}


@pytest.mark.parametrize(
    ("seguridad", "creado_por", "esperado"),
    [
        (_Seguridad(error=True), 7, "Cajero Sesion"),  # imprime quien registró
        (_Seguridad(None), 7, "Cajero Sesion"),
        (_Seguridad(error=True), 8, "No disponible"),  # otro registró
        (_Seguridad("Ana"), None, "No disponible"),  # sin CreadoPor
    ],
)
def test_sin_nombre_en_seguridad_el_comprobante_igual_sale(
    monkeypatch: pytest.MonkeyPatch,
    seguridad: _Seguridad,
    creado_por: int | None,
    esperado: str,
) -> None:
    monkeypatch.setattr(comprobantes, "get_engine", lambda _base: seguridad)
    actor = replace(usuario("CAJERO"), id_interno=7, nombre="Cajero Sesion")
    assert comprobantes._nombre_cajero(creado_por, actor, 7) == esperado
