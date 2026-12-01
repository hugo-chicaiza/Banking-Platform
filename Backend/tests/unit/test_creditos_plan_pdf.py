"""Plan de amortización con almacenamiento controlado y cifrado real."""

import re
import zlib
from datetime import date
from decimal import Decimal
from hashlib import sha256

import pytest

from app.core.documentos import (
    ArchivoMuyGrande,
    DocumentoNoDisponible,
    ServicioDocumentos,
)
from app.core.documentos.almacen import AlmacenMemoria
from app.core.pdf import Institucion
from app.modules.creditos.amortizacion import calcular_plan
from app.modules.creditos.plan_pdf import guardar_plan_pdf, leer_plan_pdf
from app.modules.creditos.schemas import SistemaAmortizacion


def _guardar(servicio: ServicioDocumentos, version: int):
    return guardar_plan_pdf(
        servicio,
        id_solicitud=15,
        version=version,
        fecha_plan=date(2026, 11, 30),
        cuotas=calcular_plan(
            monto=Decimal("2500.00"),
            plazo_meses=60,
            tasa_nominal_anual=Decimal(0),
            sistema=SistemaAmortizacion.FRANCES,
            primer_vencimiento=date(2026, 12, 31),
            seguros=[],
            impuestos=[],
        ),
        institucion=Institucion(nombre="Cooperativa QA"),
        generado_por="Usuario QA",
    )


def test_versiones_generan_copias_cifradas_y_recuperables():
    almacen = AlmacenMemoria()
    servicio = ServicioDocumentos(almacen, bytes(range(32)), 5 * 1024 * 1024)
    original, nueva = _guardar(servicio, 1), _guardar(servicio, 2)
    assert original.clave != nueva.clave
    assert original.sha256 != nueva.sha256
    for referencia in (original, nueva):
        hash_esperado = bytes.fromhex(referencia.sha256)
        pdf = leer_plan_pdf(servicio, referencia.clave, hash_esperado).contenido
        assert pdf.startswith(b"%PDF")
        assert sha256(pdf).digest() == hash_esperado
        assert b"%PDF" not in almacen.documentos[referencia.clave]["contenido"]
        # Inspecciona los flujos de página comprimidos del generador oficial.
        texto = b"".join(
            zlib.decompress(pdf[m.end() : m.end() + int(m.group(1))])
            for m in re.finditer(
                rb"/Filter /FlateDecode\s+/Length (\d+)\s*>>\s*stream\n", pdf
            )
        )
        assert b"41.67" in texto
        assert b"2026-12-31" in texto
        assert b"2031-11-30" in texto
        assert texto.count(b"Saldo final") >= 2


def test_descarga_falla_con_hash_incorrecto_o_archivo_no_limpio():
    servicio = ServicioDocumentos(AlmacenMemoria(), bytes(range(32)), 5 * 1024 * 1024)
    referencia = _guardar(servicio, 1)
    with pytest.raises(DocumentoNoDisponible):
        leer_plan_pdf(servicio, referencia.clave, bytes(32))
    servicio.marcar_analisis(referencia.clave, "Rechazado")
    with pytest.raises(DocumentoNoDisponible):
        leer_plan_pdf(servicio, referencia.clave, bytes.fromhex(referencia.sha256))


def test_plan_invalido_o_demasiado_grande_no_persiste():
    almacen = AlmacenMemoria()
    servicio = ServicioDocumentos(almacen, bytes(range(32)), 100)
    with pytest.raises(ValueError, match="cantidad de cuotas"):
        _guardar(servicio, 0)
    with pytest.raises(ArchivoMuyGrande):
        _guardar(servicio, 1)
    assert almacen.documentos == {}
