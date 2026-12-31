"""Guardar, leer y eliminar documentos (E5-08 #389, decisión P4-10).

Cómo se guarda un archivo:
1. Se valida: tamaño (máximo DOCUMENTOS_MAX_BYTES, 5 MB) y tipo por su contenido
   (PDF, JPG o PNG); el nombre o la extensión que mande el cliente no cuentan.
2. Se calcula su SHA-256 (para el registro y para detectar duplicados).
3. Se cifra con AES-256-GCM (DOCUMENTOS_CLAVE o el gestor de claves); el dato asociado
   ata el contenido a su clave, así no se puede servir el contenido de otro documento.
4. Se guarda en MongoDB bajo una clave generada (UUID), nunca el nombre original.
   Nunca se sobrescribe: reemplazar es guardar otro y versionar en la tabla del módulo.

Lo que sube un usuario se analiza antes de cifrar (analisis.py, OWASP ASVS 5.0 5.4.3):
`Rechazado` lanza ArchivoRechazado (422) y no se guarda nada; si pasa, se guarda
`Limpio`. Lo que genera el propio sistema (un PDF) nace `Limpio` sin analizar. `leer`
solo entrega `Limpio`; `Pendiente` queda para documentos anteriores o un análisis
asíncrono futuro (`marcar_analisis`). Los metadatos (nombre a mostrar, clase, versión,
quién) los guarda cada módulo en su tabla junto con la clave, el hash, el tipo y el tamaño de `Referencia`.
Si el registro en SQL falla, el módulo llama `eliminar(clave)` (compensación).
"""

import hashlib
import logging
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.mongo import coleccion
from app.core.documentos.almacen import (
    COLECCION,
    AlmacenDocumentos,
    AlmacenMongo,
    Analisis,
    DocumentoInexistente,
    ErrorAlmacen,
)
from app.core.documentos.analisis import analizar
from app.core.security import claves

logger = logging.getLogger(__name__)
_NONCE = 12

# Firma (primeros bytes) de cada tipo permitido
TIPOS_PERMITIDOS: dict[str, tuple[bytes, ...]] = {
    "application/pdf": (b"%PDF-",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
}
EXTENSION = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}


class ErrorDocumento(Exception):
    """Base. Los mensajes nunca llevan el contenido ni el nombre del archivo."""


class AlmacenamientoNoDisponible(ErrorDocumento):
    """Sin configuración (MONGO_URI, DOCUMENTOS_CLAVE) o MongoDB no responde: 503."""


class AlmacenamientoOmitido(AlmacenamientoNoDisponible):
    """CREDITOS_OMITIR_MONGO_PLAN_PDF=true: no se guarda ni se lee nada en MongoDB. Los
    documentos que el sistema genera se arman al descargar; los que sube un usuario no
    se pueden recibir ni entregar mientras la variable esté activa (503 con aviso)."""


class ArchivoMuyGrande(ErrorDocumento):
    """413."""


class TipoNoPermitido(ErrorDocumento):
    """415: el contenido no es PDF, JPG ni PNG (o no es del tipo que se exige)."""


class ArchivoRechazado(ErrorDocumento):
    """422: el análisis antimalware lo rechazó. `motivo` es un código corto para logs y
    auditoría (p. ej. "PDF_CONTENIDO_ACTIVO"); nunca va al usuario ni lleva contenido."""

    def __init__(self, motivo: str | None = None) -> None:
        super().__init__(motivo or "RECHAZADO")
        self.motivo = motivo


class DocumentoNoEncontrado(ErrorDocumento):
    """404."""


class DocumentoNoDisponible(ErrorDocumento):
    """El análisis está pendiente o lo rechazó: no se entrega (409)."""


class EntidadNoResuelta(ErrorDocumento):
    """La petición o tarea no tiene una entidad resuelta (403)."""


def derivar_clave_entidad(clave_maestra: bytes, id_entidad: int) -> bytes:
    """Deriva una clave AES-256 por entidad con HKDF-SHA256 desde la clave base."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=f"documentos:entidad:{id_entidad}".encode(),
    ).derive(clave_maestra)


@dataclass(frozen=True)
class Referencia:
    """Lo que el módulo guarda en su tabla para encontrar el documento."""

    clave: str
    sha256: str
    tamano: int
    tipo_contenido: str
    analisis: Analisis


@dataclass(frozen=True)
class Documento:
    contenido: bytes
    tipo_contenido: str


def tipo_por_contenido(contenido: bytes) -> str | None:
    """El tipo según los primeros bytes; None si no es uno permitido."""
    for tipo, firmas in TIPOS_PERMITIDOS.items():
        if any(contenido.startswith(f) for f in firmas):
            return tipo
    return None


@dataclass(frozen=True)
class ServicioDocumentos:
    almacen: AlmacenDocumentos
    clave_cifrado: bytes
    max_bytes: int
    id_entidad: int | None = None
    # Con gestor de claves; sin él, `clave_cifrado` y el formato sin versión
    llavero: claves.Llavero | None = None

    def _exigir_entidad(self) -> int:
        if self.id_entidad is None or self.id_entidad <= 0:
            raise EntidadNoResuelta()
        return self.id_entidad

    def _dato_asociado(self, clave: str, id_entidad: int) -> bytes:
        return f"documento:{id_entidad}:{clave}".encode()

    def _dato_asociado_legado(self, clave: str) -> bytes:
        return f"documento:{clave}".encode()

    def cifrar(self, clave: str, contenido: bytes, id_entidad: int) -> bytes:
        dato = self._dato_asociado(clave, id_entidad)
        if self.llavero is not None:
            return claves.sellar(
                self.llavero,
                lambda maestra: derivar_clave_entidad(maestra, id_entidad),
                contenido,
                dato,
            )
        nonce = os.urandom(_NONCE)
        clave_entidad = derivar_clave_entidad(self.clave_cifrado, id_entidad)
        return nonce + AESGCM(clave_entidad).encrypt(nonce, contenido, dato)

    def guardar(
        self,
        contenido: bytes,
        *,
        origen: str,
        generado_por_sistema: bool = False,
        tipos: tuple[str, ...] | None = None,
        analisis_adicional: Callable[[bytes], None] | None = None,
        clave_reservada: uuid.UUID | None = None,
    ) -> Referencia:
        """Valida, cifra y guarda. `origen` dice qué módulo lo guardó (p. ej.
        "clientes", "creditos"); `tipos` restringe los permitidos (p. ej. solo PDF)."""
        id_entidad = self._exigir_entidad()
        if len(contenido) > self.max_bytes:
            raise ArchivoMuyGrande()
        tipo = tipo_por_contenido(contenido)
        if tipo is None or (tipos is not None and tipo not in tipos):
            raise TipoNoPermitido()
        if not generado_por_sistema:
            resultado = analizar(contenido, tipo, reputacion=analisis_adicional is None)
            if resultado.veredicto == "Rechazado":
                logger.warning(
                    "documentos: archivo rechazado origen=%s motivo=%s",
                    origen,
                    resultado.motivo,
                )
                raise ArchivoRechazado(resultado.motivo)
            if analisis_adicional is not None:
                analisis_adicional(contenido)
        clave = (clave_reservada or uuid.uuid4()).hex
        sha256 = hashlib.sha256(contenido).hexdigest()
        cifrado = self.cifrar(clave, contenido, id_entidad)
        analisis: Analisis = "Limpio"
        try:
            self.almacen.guardar(
                clave,
                cifrado,
                tipo_contenido=tipo,
                tamano=len(contenido),
                sha256=sha256,
                origen=origen,
                analisis=analisis,
                id_entidad=id_entidad,
            )
        except ErrorAlmacen as exc:
            logger.error("documentos: no se pudo guardar error=%s", exc)
            raise AlmacenamientoNoDisponible() from None
        return Referencia(clave, sha256, len(contenido), tipo, analisis)

    def descifrar(
        self,
        clave: str,
        cifrado: bytes,
        id_entidad: int,
        doc_entidad: int | None,
    ) -> bytes:
        """InvalidTag si no es de esta entidad, de este documento o de estas claves."""
        if self.llavero is None:
            return self._descifrar_sin_version(
                self.clave_cifrado, clave, cifrado, id_entidad, doc_entidad
            )
        version = claves.version_de(cifrado)
        if version is not None:
            return claves.abrir(
                self._llavero_con(version),
                lambda maestra: derivar_clave_entidad(maestra, id_entidad),
                cifrado,
                self._dato_asociado(clave, id_entidad),
            )
        # Cifrado antes del gestor: la clave de entonces es una de sus versiones
        for maestra in self.llavero.claves.values():
            try:
                return self._descifrar_sin_version(
                    maestra, clave, cifrado, id_entidad, doc_entidad
                )
            except InvalidTag:
                continue
        raise InvalidTag()

    def _llavero_con(self, version: str) -> claves.Llavero:
        assert self.llavero is not None  # nosec B101 - solo se llama con llavero
        if version in self.llavero.claves:
            return self.llavero
        return claves.llavero("documentos", exige=version) or self.llavero

    def _descifrar_sin_version(
        self,
        maestra: bytes,
        clave: str,
        cifrado: bytes,
        id_entidad: int,
        doc_entidad: int | None,
    ) -> bytes:
        nonce = cifrado[:_NONCE]
        cuerpo = cifrado[_NONCE:]
        if doc_entidad is None:
            if id_entidad != 1:
                raise InvalidTag()
            return AESGCM(maestra).decrypt(
                nonce, cuerpo, self._dato_asociado_legado(clave)
            )
        try:
            return AESGCM(derivar_clave_entidad(maestra, id_entidad)).decrypt(
                nonce, cuerpo, self._dato_asociado(clave, id_entidad)
            )
        except InvalidTag:
            # Compatibilidad: documentos migrados en metadatos a entidad 1 pero aún
            # cifrados con la clave base.
            if id_entidad != 1:
                raise
            return AESGCM(maestra).decrypt(
                nonce, cuerpo, self._dato_asociado_legado(clave)
            )

    def leer(self, clave: str) -> Documento:
        """Solo documentos `Limpio`. Descifra y devuelve el contenido."""
        id_entidad = self._exigir_entidad()
        try:
            guardado = self.almacen.leer(clave, id_entidad)
        except DocumentoInexistente:
            raise DocumentoNoEncontrado() from None
        except ErrorAlmacen as exc:
            logger.error("documentos: no se pudo leer error=%s", exc)
            raise AlmacenamientoNoDisponible() from None
        if guardado.analisis != "Limpio":
            raise DocumentoNoDisponible()
        try:
            contenido = self.descifrar(
                clave, guardado.contenido, id_entidad, guardado.id_entidad
            )
        except claves.ClavesNoDisponibles:
            raise AlmacenamientoNoDisponible() from None
        except InvalidTag:
            # Otra clave de cifrado o contenido de otro documento: nunca se entrega
            logger.error("documentos: no se pudo descifrar el documento")
            raise AlmacenamientoNoDisponible() from None
        return Documento(contenido, guardado.tipo_contenido)

    def eliminar(self, clave: str, *, estricto: bool = False) -> None:
        """Compensación best-effort: si falla, queda huérfano para la limpieza."""
        id_entidad = self._exigir_entidad()
        try:
            self.almacen.eliminar(clave, id_entidad)
        except ErrorAlmacen as exc:
            logger.warning("documentos: no se pudo eliminar error=%s", exc)
            if estricto:
                raise AlmacenamientoNoDisponible() from None

    def marcar_analisis(self, clave: str, analisis: Analisis) -> None:
        """Para un análisis posterior (p. ej. reanalizar o un análisis asíncrono)."""
        id_entidad = self._exigir_entidad()
        try:
            self.almacen.marcar_analisis(clave, analisis, id_entidad)
        except DocumentoInexistente:
            raise DocumentoNoEncontrado() from None
        except ErrorAlmacen:
            raise AlmacenamientoNoDisponible() from None


@lru_cache
def _servicio_configurado(
    clave_hex: str, max_bytes: int, id_entidad: int
) -> ServicioDocumentos | None:
    try:
        clave = bytes.fromhex(clave_hex)
    except ValueError:
        clave = b""
    if len(clave) != 32:
        if clave_hex:
            logger.warning("documentos: DOCUMENTOS_CLAVE no es AES-256 (64 hex)")
        return None
    destino = coleccion(COLECCION)
    if destino is None:
        return None
    return ServicioDocumentos(AlmacenMongo(destino), clave, max_bytes, id_entidad)


def obtener_servicio() -> ServicioDocumentos:
    """El servicio con MongoDB. AlmacenamientoNoDisponible (503) si falta MONGO_URI o
    DOCUMENTOS_CLAVE; EntidadNoResuelta (403) si no hay entidad activa resuelta."""
    s = get_settings()
    if s.creditos_omitir_mongo_plan_pdf:
        raise AlmacenamientoOmitido()
    # Sin entidad en curso vale la única activa; con varias se rechaza
    try:
        id_entidad = entidad.id_actual()
    except (entidad.EntidadNoResuelta, entidad.RegistroNoDisponible):
        raise EntidadNoResuelta() from None
    try:
        llavero = claves.llavero("documentos")
    except claves.ClavesNoDisponibles:
        raise AlmacenamientoNoDisponible() from None
    if llavero is not None:
        destino = coleccion(COLECCION)
        if destino is None:
            raise AlmacenamientoNoDisponible()
        return ServicioDocumentos(
            AlmacenMongo(destino), b"", s.documentos_max_bytes, id_entidad, llavero
        )
    servicio = _servicio_configurado(
        s.documentos_clave.get_secret_value(), s.documentos_max_bytes, id_entidad
    )
    if servicio is None:
        raise AlmacenamientoNoDisponible()
    return servicio
