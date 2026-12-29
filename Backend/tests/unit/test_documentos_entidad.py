"""Pruebas unitarias de documentos multientidad y claves derivadas (AIS-I07)."""

import os
from typing import Any

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.database import entidad
from app.core.documentos import (
    AlmacenamientoNoDisponible,
    DocumentoNoEncontrado,
    EntidadNoResuelta,
    ServicioDocumentos,
    derivar_clave_entidad,
    obtener_servicio,
    problema_documento,
)
from app.core.documentos.almacen import AlmacenMemoria
from app.core.documentos.migracion_entidad import ejecutar_migracion

_CLAVE = b"\x11" * 32
_PDF = b"%PDF-1.4\n%prueba\n"


class _ColeccionFalsa:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self.docs = docs

    def _coincide_sin_entidad(self, doc: dict[str, Any]) -> bool:
        return "idEntidad" not in doc or doc["idEntidad"] is None

    def count_documents(self, filtro: dict[str, Any]) -> int:
        assert "$or" in filtro
        return sum(1 for d in self.docs if self._coincide_sin_entidad(d))

    def update_many(self, filtro: dict[str, Any], actualizacion: dict[str, Any]) -> Any:
        assert "$or" in filtro
        valor = actualizacion["$set"]["idEntidad"]
        modificados = 0
        for doc in self.docs:
            if self._coincide_sin_entidad(doc):
                doc["idEntidad"] = valor
                modificados += 1

        class _Resultado:
            def __init__(self, count: int) -> None:
                self.modified_count = count

        return _Resultado(modificados)


def test_derivar_clave_entidad_distinta_por_cooperativa() -> None:
    c1 = derivar_clave_entidad(_CLAVE, 1)
    c2 = derivar_clave_entidad(_CLAVE, 2)
    assert len(c1) == 32
    assert len(c2) == 32
    assert c1 != c2
    assert c1 != _CLAVE
    assert c1 == derivar_clave_entidad(_CLAVE, 1)


def test_aislamiento_por_entidad_en_metadatos_lectura_y_borrado() -> None:
    almacen = AlmacenMemoria()
    s1 = ServicioDocumentos(almacen, _CLAVE, 1024 * 1024, id_entidad=1)
    s2 = ServicioDocumentos(almacen, _CLAVE, 1024 * 1024, id_entidad=2)

    ref = s1.guardar(_PDF, origen="clientes", generado_por_sistema=True)
    assert almacen.documentos[ref.clave]["idEntidad"] == 1
    assert s1.leer(ref.clave).contenido == _PDF

    with pytest.raises(DocumentoNoEncontrado):
        s2.leer(ref.clave)
    with pytest.raises(DocumentoNoEncontrado):
        s2.marcar_analisis(ref.clave, "Rechazado")
    s2.eliminar(ref.clave)
    assert ref.clave in almacen.documentos


def test_cifrado_impide_descifrado_cruzado_si_se_altera_metadato() -> None:
    almacen = AlmacenMemoria()
    s1 = ServicioDocumentos(almacen, _CLAVE, 1024 * 1024, id_entidad=1)
    s2 = ServicioDocumentos(almacen, _CLAVE, 1024 * 1024, id_entidad=2)

    ref = s1.guardar(_PDF, origen="creditos", generado_por_sistema=True)
    almacen.documentos[ref.clave]["idEntidad"] = 2

    with pytest.raises(AlmacenamientoNoDisponible):
        s2.leer(ref.clave)


def test_compatibilidad_documento_legado_solo_entidad_1() -> None:
    almacen = AlmacenMemoria()
    clave = "legado001"
    nonce = os.urandom(12)
    cifrado = nonce + AESGCM(_CLAVE).encrypt(nonce, _PDF, f"documento:{clave}".encode())
    almacen.documentos[clave] = {
        "contenido": cifrado,
        "tipoContenido": "application/pdf",
        "tamano": len(_PDF),
        "sha256": "0" * 64,
        "origen": "clientes",
        "analisis": "Limpio",
    }

    s1 = ServicioDocumentos(almacen, _CLAVE, 1024 * 1024, id_entidad=1)
    s2 = ServicioDocumentos(almacen, _CLAVE, 1024 * 1024, id_entidad=2)

    assert s1.leer(clave).contenido == _PDF
    with pytest.raises(DocumentoNoEncontrado):
        s2.leer(clave)

    # Tras migrar metadatos a entidad 1 sin re-cifrar, sigue leyendo solo entidad 1
    almacen.documentos[clave]["idEntidad"] = 1
    assert s1.leer(clave).contenido == _PDF
    with pytest.raises(DocumentoNoEncontrado):
        s2.leer(clave)


def test_rechaza_sin_entidad_resuelta(monkeypatch: pytest.MonkeyPatch) -> None:
    almacen = AlmacenMemoria()
    sin_entidad = ServicioDocumentos(almacen, _CLAVE, 1024 * 1024)

    with pytest.raises(EntidadNoResuelta):
        sin_entidad.guardar(_PDF, origen="clientes", generado_por_sistema=True)
    with pytest.raises(EntidadNoResuelta):
        sin_entidad.leer("abc")
    with pytest.raises(EntidadNoResuelta):
        sin_entidad.eliminar("abc")
    with pytest.raises(EntidadNoResuelta):
        sin_entidad.marcar_analisis("abc", "Limpio")

    monkeypatch.setattr(entidad, "actual", lambda: None)
    monkeypatch.setattr(
        entidad, "entidades_activas", lambda: [entidad.Entidad(1), entidad.Entidad(2)]
    )
    with pytest.raises(EntidadNoResuelta):
        obtener_servicio()

    http_exc = problema_documento(EntidadNoResuelta())
    assert http_exc.status_code == 403


def test_migracion_metadatos_repetible() -> None:
    docs = _ColeccionFalsa(
        [
            {"_id": "d1"},
            {"_id": "d2", "idEntidad": None},
            {"_id": "d3", "idEntidad": 2},
        ]
    )
    sobres = _ColeccionFalsa([{"_id": 10}, {"_id": 20, "idEntidad": 1}])

    conteo = ejecutar_migracion(
        coleccion_documentos=docs, coleccion_sobres=sobres, solo_contar=True
    )
    assert conteo.documentos == 2
    assert conteo.sobres_pin == 1

    primera = ejecutar_migracion(coleccion_documentos=docs, coleccion_sobres=sobres)
    assert primera.documentos == 2
    assert primera.sobres_pin == 1
    assert docs.docs[2]["idEntidad"] == 2

    segunda = ejecutar_migracion(coleccion_documentos=docs, coleccion_sobres=sobres)
    assert segunda.documentos == 0
    assert segunda.sobres_pin == 0
