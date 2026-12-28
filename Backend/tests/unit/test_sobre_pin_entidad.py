"""Pruebas unitarias de sobres de PIN multientidad y claves HKDF (AIS-I07)."""

import base64
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from app.core.database import entidad
from app.modules.tarjetas import sobre_pin
from app.modules.tarjetas.sobre_pin import (
    AlmacenDisco,
    Cifrador,
    EntidadNoResuelta,
    ServicioSobres,
    SobreNoDisponible,
    SobreYaEntregado,
    derivar_clave_entidad,
)

# Referencia a la función real: conftest la reemplaza en cada prueba
_OBTENER_SERVICIO = sobre_pin.obtener_servicio

_CLAVE = b"\x22" * 32


def test_derivar_clave_sobre_pin_distinta_por_entidad() -> None:
    c1 = derivar_clave_entidad(_CLAVE, 1)
    c2 = derivar_clave_entidad(_CLAVE, 2)
    assert len(c1) == 32
    assert len(c2) == 32
    assert c1 != c2
    assert c1 != _CLAVE


def test_aislamiento_sobre_pin_entre_entidades(tmp_path: Path) -> None:
    almacen = AlmacenDisco(tmp_path)
    s1 = ServicioSobres(
        almacen=almacen,
        cifrador=Cifrador(_CLAVE, 1),
        cooperativa="Coop Uno",
        sitio_web="https://ejemplo.invalid",
        dias=30,
        id_entidad=1,
    )
    s2 = ServicioSobres(
        almacen=almacen,
        cifrador=Cifrador(_CLAVE, 2),
        cooperativa="Coop Dos",
        sitio_web="https://ejemplo.invalid",
        dias=30,
        id_entidad=2,
    )

    id_sobre = s1.preparar(101, SecretStr("4829"), "Aprobacion")
    datos = json.loads((tmp_path / "101.json").read_text(encoding="utf-8"))
    assert datos["idEntidad"] == 1

    with pytest.raises(SobreNoDisponible):
        s2.entregar(101, usuario=99)

    s2.descartar(101, id_sobre)
    assert (tmp_path / "101.json").exists()

    pdf = s1.entregar(101, usuario=10)
    assert pdf.startswith(b"%PDF-")

    with pytest.raises(SobreYaEntregado):
        s1.entregar(101, usuario=10)
    with pytest.raises(SobreNoDisponible):
        s2.entregar(101, usuario=99)


def test_compatibilidad_sobre_legado_solo_entidad_1(tmp_path: Path) -> None:
    id_tarjeta = 202
    id_sobre = "sobrelegado01"
    contenido = b"%PDF-1.4\n%sobre-legado\n"
    nonce = os.urandom(12)
    cifrado = nonce + AESGCM(_CLAVE).encrypt(
        nonce, contenido, f"sobre-pin:{id_tarjeta}:{id_sobre}".encode()
    )
    ahora = datetime.now(UTC)
    (tmp_path / f"{id_tarjeta}.json").write_text(
        json.dumps(
            {
                "idSobre": id_sobre,
                "estado": "Pendiente",
                "origen": "Aprobacion",
                "contenido": base64.b64encode(cifrado).decode(),
                "creadoEn": ahora.isoformat(),
                "expiraEn": (ahora + timedelta(days=10)).isoformat(),
            }
        ),
        encoding="utf-8",
    )

    almacen = AlmacenDisco(tmp_path)
    s2 = ServicioSobres(
        almacen=almacen,
        cifrador=Cifrador(_CLAVE, 2),
        cooperativa="Coop Dos",
        sitio_web="https://ejemplo.invalid",
        dias=30,
        id_entidad=2,
    )
    with pytest.raises(SobreNoDisponible):
        s2.entregar(id_tarjeta, usuario=20)

    s1 = ServicioSobres(
        almacen=almacen,
        cifrador=Cifrador(_CLAVE, 1),
        cooperativa="Coop Uno",
        sitio_web="https://ejemplo.invalid",
        dias=30,
        id_entidad=1,
    )
    assert s1.entregar(id_tarjeta, usuario=10) == contenido


def test_sobre_pin_rechaza_sin_entidad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    almacen = AlmacenDisco(tmp_path)
    sin_entidad = ServicioSobres(
        almacen=almacen,
        cifrador=Cifrador(_CLAVE),
        cooperativa="Coop",
        sitio_web="https://ejemplo.invalid",
        dias=30,
    )
    with pytest.raises(EntidadNoResuelta):
        sin_entidad.preparar(1, SecretStr("1234"), "Aprobacion")
    with pytest.raises(EntidadNoResuelta):
        sin_entidad.entregar(1, usuario=1)
    with pytest.raises(EntidadNoResuelta):
        sin_entidad.descartar(1, "abc")

    monkeypatch.setattr(entidad, "actual", lambda: None)
    monkeypatch.setattr(
        entidad, "entidades_activas", lambda: [entidad.Entidad(1), entidad.Entidad(2)]
    )
    with pytest.raises(EntidadNoResuelta):
        _OBTENER_SERVICIO()
