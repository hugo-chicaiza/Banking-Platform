"""Plan de amortización con almacenamiento controlado y cifrado real."""

import re
import zlib
from datetime import date
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.core.documentos import (
    ArchivoMuyGrande,
    DocumentoNoDisponible,
    ServicioDocumentos,
)
from app.core.documentos.almacen import AlmacenMemoria
from app.core.pdf import Institucion
from app.modules.creditos import plan_versionado
from app.modules.creditos.amortizacion import calcular_plan
from app.modules.creditos.plan_pdf import (
    generar_plan_pdf,
    guardar_plan_pdf,
    leer_plan_pdf,
)
from app.modules.creditos.schemas import Simulacion, SistemaAmortizacion


def _cuotas():
    return calcular_plan(
        monto=Decimal("2500.00"),
        plazo_meses=60,
        tasa_nominal_anual=Decimal(0),
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=date(2026, 12, 31),
        seguros=[],
        impuestos=[],
    )


def _guardar(servicio: ServicioDocumentos, version: int):
    contenido = generar_plan_pdf(
        id_solicitud=15,
        version=version,
        fecha_plan=date(2026, 11, 30),
        cuotas=_cuotas(),
        institucion=Institucion(nombre="Cooperativa QA"),
        generado_por="Usuario QA",
    )
    return guardar_plan_pdf(servicio, contenido)


def test_versiones_generan_copias_cifradas_y_recuperables():
    almacen = AlmacenMemoria()
    servicio = ServicioDocumentos(
        almacen, bytes(range(32)), 5 * 1024 * 1024, id_entidad=1
    )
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
    servicio = ServicioDocumentos(
        AlmacenMemoria(), bytes(range(32)), 5 * 1024 * 1024, id_entidad=1
    )
    referencia = _guardar(servicio, 1)
    with pytest.raises(DocumentoNoDisponible):
        leer_plan_pdf(servicio, referencia.clave, bytes(32))
    servicio.marcar_analisis(referencia.clave, "Rechazado")
    with pytest.raises(DocumentoNoDisponible):
        leer_plan_pdf(servicio, referencia.clave, bytes.fromhex(referencia.sha256))


def test_plan_invalido_o_demasiado_grande_no_persiste():
    almacen = AlmacenMemoria()
    servicio = ServicioDocumentos(almacen, bytes(range(32)), 100, id_entidad=1)
    with pytest.raises(ValueError, match="cantidad de cuotas"):
        _guardar(servicio, 0)
    with pytest.raises(ArchivoMuyGrande):
        _guardar(servicio, 1)
    assert almacen.documentos == {}


def test_plan_versionado_genera_pdf_sin_almacenarlo(monkeypatch):
    settings = SimpleNamespace(creditos_omitir_mongo_plan_pdf=True)
    mongo = MagicMock(side_effect=AssertionError("No se debe usar MongoDB"))
    reserva = MagicMock(side_effect=AssertionError("No se debe abrir otra transacción"))
    generados = []

    def generar(**datos):
        pdf = generar_plan_pdf(**datos)
        generados.append(pdf)
        return pdf

    monkeypatch.setattr(plan_versionado, "get_settings", lambda: settings)
    monkeypatch.setattr(plan_versionado, "obtener_servicio", mongo)
    monkeypatch.setattr(plan_versionado, "get_engine", reserva)
    monkeypatch.setattr(plan_versionado.plan_pdf, "generar_plan_pdf", generar)
    monkeypatch.setattr(
        plan_versionado, "institucion_actual", lambda _: Institucion(nombre="QA")
    )
    conn = MagicMock()
    conn.execute.return_value.scalar_one.return_value = 1
    cuotas = _cuotas()
    plan = Simulacion(
        tasa_nominal_anual=Decimal(0),
        cuota_referencial=cuotas[0].valor,
        total_intereses=Decimal(0),
        total_seguros=Decimal(0),
        total_impuestos=Decimal(0),
        costo_total=Decimal(2500),
        plan=cuotas,
    )

    assert plan_versionado.guardar_plan(conn, 15, plan, date(2026, 11, 30)) == 1
    assert conn.execute.call_count == 2
    sentencia, registro = conn.execute.call_args.args
    assert "INSERT Credito.CreditoPlanDocumento" in sentencia.text
    assert Simulacion.model_validate_json(registro["plan"]) == plan
    (pdf,) = generados
    assert pdf.startswith(b"%PDF-")
    assert registro["hash"] == sha256(pdf).digest()
    assert registro["tamano"] == len(pdf)
    assert registro["almacenado"] is False
    assert all(valor != pdf for valor in registro.values())
    with pytest.raises(HTTPException) as archivado:
        plan_versionado.leer_pdf("plan-anterior", bytes(32), True)
    assert archivado.value.status_code == 503
    settings.creditos_omitir_mongo_plan_pdf = False
    with pytest.raises(HTTPException) as omitido:
        plan_versionado.leer_pdf(registro["clave"], registro["hash"], False)
    assert cast(dict[str, str], omitido.value.detail)["code"] == "PLAN_NO_DISPONIBLE"
    mongo.assert_not_called()
    reserva.assert_not_called()
