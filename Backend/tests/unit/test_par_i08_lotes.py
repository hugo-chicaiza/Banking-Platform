"""PAR-I08.2 · Lectura de archivos, validación por fila y totales de control."""

import io
import json
import zipfile

import pytest
from fastapi import HTTPException

from app.modules.sistema.lotes import exportacion, formatos, service
from app.modules.sistema.lotes.schemas import DefinicionEntrada

FILAS = [{"idCliente": "1", "monto": "10.50"}, {"idCliente": "2", "monto": "4.50"}]
DEFINICION = DefinicionEntrada.model_validate(
    {
        "codigo": "CTAS",
        "nombre": "Cuentas",
        "proceso": "CUENTAS",
        "formato": "JSON",
        "columnas": [
            {"nombre": "idCliente", "tipo": "ENTERO"},
            {"nombre": "monto", "tipo": "DECIMAL"},
        ],
        "totalesControl": ["monto"],
    }
)


def _xlsx() -> bytes:
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'

    def celda(ref: str, valor: str) -> str:
        return f'<c r="{ref}" t="inlineStr"><is><t>{valor}</t></is></c>'

    filas = [["idCliente", "monto"]] + [list(f.values()) for f in FILAS]
    hoja = "".join(
        "<row>" + "".join(celda(f"{c}{n}", v) for c, v in zip("AB", f)) + "</row>"
        for n, f in enumerate(filas, start=1)
    )
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w") as libro:
        libro.writestr(
            "xl/worksheets/sheet1.xml",
            f"<worksheet {ns}><sheetData>{hoja}</sheetData></worksheet>",
        )
    return salida.getvalue()


@pytest.mark.parametrize(
    ("formato", "contenido"),
    [
        ("JSON", json.dumps(FILAS).encode()),
        (
            "XML",
            (
                b"<lote><fila><idCliente>1</idCliente><monto>10.50</monto></fila>"
                b"<fila><idCliente>2</idCliente><monto>4.50</monto></fila></lote>"
            ),
        ),
        ("EXCEL", _xlsx()),
    ],
)
def test_los_tres_formatos_dan_las_mismas_filas(formato, contenido):
    assert formatos.leer(formato, contenido) == FILAS


@pytest.mark.parametrize(
    ("formato", "contenido"),
    [
        ("JSON", b'[{"a": 1, "a": 2}]'),
        ("JSON", b"{}"),
        ("XML", b'<!DOCTYPE l [<!ENTITY x "y">]><lote><fila/></lote>'),
        ("XML", b"<lote><fila><a>1</a><a>2</a></fila></lote>"),
        ("EXCEL", b"no es un libro"),
        ("JSON", b"[" + b" " * formatos.MAX_BYTES + b"]"),
    ],
)
def test_rechaza_archivos_ambiguos_o_peligrosos(formato, contenido):
    with pytest.raises(formatos.ArchivoIlegible):
        formatos.leer(formato, contenido)


def test_cada_fila_dice_por_que_se_rechaza():
    columnas = DEFINICION.columnas
    datos, motivo = service.validar_fila(columnas, FILAS[0])
    assert (datos, motivo) == ({"idCliente": 1, "monto": "10.50"}, None)
    assert service.validar_fila(columnas, {"idCliente": "x", "monto": "1"})[1] == (
        "idCliente no es un valor ENTERO."
    )
    assert service.validar_fila(columnas, {"idCliente": "1"})[1] == "Falta monto."
    assert "no definidas" in str(
        service.validar_fila(columnas, FILAS[0] | {"saldo": "1"})[1]
    )
    assert service.huella(datos) == service.huella(dict(reversed(datos.items())))


def test_totales_que_no_cuadran_no_aplican_nada():
    service.comprobar_totales(DEFINICION, FILAS, 2, ["monto:15"])
    for total, controles in ((3, ["monto:15"]), (2, ["monto:14.99"]), (2, [])):
        with pytest.raises(HTTPException) as error:
            service.comprobar_totales(DEFINICION, FILAS, total, controles)
        assert error.value.status_code == 422


@pytest.mark.parametrize("formato", ["JSON", "XML", "EXCEL"])
def test_lo_exportado_se_vuelve_a_leer_igual(formato):
    filas = [{"numeroCuenta": "001<&>", "saldo": "10.50"}]
    contenido = exportacion.escribir(formato, ["numeroCuenta", "saldo"], filas)
    assert formatos.leer(formato, contenido) == filas
    assert json.loads(exportacion.totales(filas, ["saldo"])) == {
        "filas": 1,
        "saldo": "10.50",
    }
