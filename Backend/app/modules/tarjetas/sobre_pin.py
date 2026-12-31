"""Sobre de PIN de débito (TAR-04, TAR-05 y TAR-07).

Al aprobar una tarjeta de débito, o al regenerar su PIN, el HSM entrega el PIN temporal
solo para imprimir el sobre (como la salida "PIN mailer" de un HSM de pagos). Aquí se
arma el PDF que se entrega al cliente con la tarjeta, se cifra (AES-256-GCM) y se guarda
para descargarse UNA sola vez (TAR-07). Al entregarse se borra el contenido.

Almacén:
- MongoDB (colección `sobres_pin`) si hay MONGO_URI. Al crear la base en Azure solo se
  configura MONGO_URI: el código no cambia.
- Mientras no exista, fuera de producción, una carpeta local (SOBRE_PIN_DIR).
- Con CREDITOS_OMITIR_MONGO_PLAN_PDF=true, la carpeta local en cualquier entorno (TEMPORAL).
- Sin almacén o sin SOBRE_PIN_CLAVE no hay sobres: `obtener_servicio()` devuelve None.

El PIN y el PDF nunca se registran en logs ni en la auditoría.
"""

import base64
import json
import logging
import os
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr

from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.mongo import coleccion
from app.core.pdf import DocumentoPdf
from app.core.security import claves

logger = logging.getLogger(__name__)

OrigenSobre = Literal["Aprobacion", "Regeneracion"]

COLECCION = "sobres_pin"
_NONCE_GCM = 12


class ErrorSobre(Exception):
    """Base de los errores del sobre de PIN. Los mensajes no llevan datos sensibles."""


class SobreNoDisponible(ErrorSobre):
    """No hay sobre pendiente y vigente (crédito, vencido, nunca generado)."""


class SobreYaEntregado(ErrorSobre):
    """El sobre ya se descargó: para otra hoja hay que regenerar el PIN (TAR-05)."""


class AlmacenNoDisponible(ErrorSobre):
    """El almacén no responde o el contenido no se puede descifrar."""


class EntidadNoResuelta(ErrorSobre):
    """La petición o tarea no tiene una entidad resuelta."""


def derivar_clave_entidad(clave_maestra: bytes, id_entidad: int) -> bytes:
    """Deriva una clave AES-256 por entidad con HKDF-SHA256 desde SOBRE_PIN_CLAVE."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=f"sobre-pin:entidad:{id_entidad}".encode(),
    ).derive(clave_maestra)


# --- PDF -------------------------------------------------------------------------


def construir_pdf(pin: SecretStr, cooperativa: str, sitio_web: str) -> bytes:
    """Una página A4: bienvenida, sitio web, indicación de cambio y el PIN centrado al
    final. Sin número de tarjeta ni datos del cliente, y sin encabezado ni pie.
    """
    doc = DocumentoPdf(
        "Sobre de PIN",
        institucion=cooperativa,
        encabezado=False,
        pie=False,
        margenes=(25, 30, 25),
        salto_automatico=False,
    )
    doc.titulo(f"Bienvenido a la Cooperativa {cooperativa}", tamano=22, alineacion="C")
    doc.espacio(7)
    doc.parrafo(
        f"Para conocer los beneficios de tu tarjeta ingresa a {sitio_web}",
        tamano=13,
        alineacion="C",
    )
    doc.espacio(6)
    doc.parrafo(
        "Este es tu PIN temporal. Antes de usar tu tarjeta, cámbialo en cualquier "
        "cajero automático de la cooperativa. No lo compartas con nadie: ningún "
        "funcionario de la cooperativa te lo pedirá.",
        alineacion="C",
    )
    # El PIN, centrado al final de la hoja
    doc.destacado(
        " ".join(pin.get_secret_value()), etiqueta="Tu PIN", desde_abajo_mm=90
    )
    return doc.contenido()


# --- Cifrado ---------------------------------------------------------------------


@dataclass(frozen=True)
class Cifrador:
    """AES-256-GCM con clave derivada por entidad; el dato asociado liga el
    contenido a la entidad, su tarjeta y su sobre."""

    clave: bytes
    id_entidad: int | None = None
    # Con gestor de claves; sin él, `clave` y el formato sin versión
    llavero: claves.Llavero | None = None

    def _exigir_entidad(self) -> int:
        if self.id_entidad is None or self.id_entidad <= 0:
            raise EntidadNoResuelta()
        return self.id_entidad

    @staticmethod
    def _dato_asociado(id_entidad: int, id_tarjeta: int, id_sobre: str) -> bytes:
        return f"sobre-pin:{id_entidad}:{id_tarjeta}:{id_sobre}".encode()

    @staticmethod
    def _dato_asociado_legado(id_tarjeta: int, id_sobre: str) -> bytes:
        return f"sobre-pin:{id_tarjeta}:{id_sobre}".encode()

    def cifrar(self, id_tarjeta: int, id_sobre: str, contenido: bytes) -> bytes:
        id_entidad = self._exigir_entidad()
        dato = self._dato_asociado(id_entidad, id_tarjeta, id_sobre)
        if self.llavero is not None:
            return claves.sellar(
                self.llavero,
                lambda maestra: derivar_clave_entidad(maestra, id_entidad),
                contenido,
                dato,
            )
        nonce = os.urandom(_NONCE_GCM)
        clave_entidad = derivar_clave_entidad(self.clave, id_entidad)
        return nonce + AESGCM(clave_entidad).encrypt(nonce, contenido, dato)

    def descifrar(
        self,
        id_tarjeta: int,
        id_sobre: str,
        cifrado: bytes,
        *,
        doc_entidad: int | None = None,
    ) -> bytes:
        id_entidad = self._exigir_entidad()
        version = claves.version_de(cifrado) if self.llavero is not None else None
        if self.llavero is not None and version is not None:
            try:
                llavero = (
                    self.llavero
                    if version in self.llavero.claves
                    else claves.llavero("sobre-pin", exige=version) or self.llavero
                )
                return claves.abrir(
                    llavero,
                    lambda maestra: derivar_clave_entidad(maestra, id_entidad),
                    cifrado,
                    self._dato_asociado(id_entidad, id_tarjeta, id_sobre),
                )
            except (InvalidTag, claves.ClavesNoDisponibles):
                raise AlmacenNoDisponible("No se pudo descifrar el sobre") from None
        nonce, cuerpo = cifrado[:_NONCE_GCM], cifrado[_NONCE_GCM:]
        dato = self._dato_asociado(id_entidad, id_tarjeta, id_sobre)
        # Sin versión: la clave configurada o, con gestor, cualquiera de las suyas
        for maestra in (
            [self.clave] if self.llavero is None else self.llavero.claves.values()
        ):
            intentos = [(derivar_clave_entidad(maestra, id_entidad), dato)]
            if id_entidad == 1:
                # Sobres anteriores a la entidad: clave maestra sin derivar
                intentos.append(
                    (maestra, self._dato_asociado_legado(id_tarjeta, id_sobre))
                )
            elif doc_entidad is None:
                break
            for clave, asociado in intentos:
                try:
                    return AESGCM(clave).decrypt(nonce, cuerpo, asociado)
                except InvalidTag:
                    continue
        # Otra clave o el contenido de otra tarjeta/entidad: nunca se entrega
        raise AlmacenNoDisponible("No se pudo descifrar el sobre")


# --- Almacenes -------------------------------------------------------------------


@dataclass(frozen=True)
class SobreEntregado:
    id_sobre: str
    contenido: bytes
    id_entidad: int | None = None


def _filtro_entidad(id_tarjeta: int, id_entidad: int) -> dict[str, Any]:
    """Sobres de la entidad; los legados (sin idEntidad) solo en entidad 1."""
    if id_entidad == 1:
        return {"_id": id_tarjeta, "$or": [{"idEntidad": 1}, {"idEntidad": None}]}
    return {"_id": id_tarjeta, "idEntidad": id_entidad}


def _entidad_visible(doc_entidad: int | None, id_entidad: int) -> bool:
    if id_entidad == 1:
        return doc_entidad in (None, 1)
    return doc_entidad == id_entidad


class Almacen(Protocol):
    def guardar(
        self,
        id_tarjeta: int,
        id_sobre: str,
        contenido: bytes,
        origen: OrigenSobre,
        ahora: datetime,
        expira: datetime,
        id_entidad: int,
    ) -> None:
        """Guarda el sobre Pendiente y reemplaza el anterior de la tarjeta."""
        ...

    def entregar(
        self, id_tarjeta: int, usuario: int, ahora: datetime, id_entidad: int
    ) -> SobreEntregado:
        """Toma el sobre Pendiente y vigente y lo marca Entregado sin contenido, en una
        sola operación. SobreYaEntregado o SobreNoDisponible si no se puede.
        """
        ...

    def descartar(self, id_tarjeta: int, id_sobre: str, id_entidad: int) -> None:
        """Borra el sobre solo si sigue siendo `id_sobre` (compensación)."""
        ...


def _documento(
    id_sobre: str,
    contenido: bytes,
    origen: OrigenSobre,
    ahora: datetime,
    expira: datetime,
    id_entidad: int,
) -> dict[str, Any]:
    return {
        "idSobre": id_sobre,
        "idEntidad": id_entidad,
        "estado": "Pendiente",
        "origen": origen,
        "contenido": contenido,
        "creadoEn": ahora,
        "expiraEn": expira,
    }


class AlmacenMongo:
    """Colección `sobres_pin`, un documento por tarjeta (`_id = idTarjeta`).

    El índice TTL sobre `expiraEn` borra los sobres vencidos; como Cosmos DB no siempre
    lo aplica, `entregar` además descarta los vencidos al leer.
    """

    def __init__(self, coleccion: Any) -> None:
        self._coleccion = coleccion
        self._indices_creados = False

    def _asegurar_indices(self) -> None:
        from pymongo.errors import PyMongoError

        if self._indices_creados:
            return
        try:
            self._coleccion.create_index("expiraEn", expireAfterSeconds=0)
        except PyMongoError as exc:  # el TTL es una ayuda, no un requisito
            logger.warning(
                "sobre_pin: no se pudo crear el índice TTL error=%s",
                type(exc).__name__,
            )
        self._indices_creados = True

    def guardar(
        self,
        id_tarjeta: int,
        id_sobre: str,
        contenido: bytes,
        origen: OrigenSobre,
        ahora: datetime,
        expira: datetime,
        id_entidad: int,
    ) -> None:
        from pymongo.errors import PyMongoError

        try:
            self._asegurar_indices()
            self._coleccion.replace_one(
                _filtro_entidad(id_tarjeta, id_entidad),
                {
                    "_id": id_tarjeta,
                    **_documento(
                        id_sobre, contenido, origen, ahora, expira, id_entidad
                    ),
                },
                upsert=True,
            )
        except PyMongoError as exc:
            raise AlmacenNoDisponible(type(exc).__name__) from None

    def entregar(
        self, id_tarjeta: int, usuario: int, ahora: datetime, id_entidad: int
    ) -> SobreEntregado:
        from pymongo import ReturnDocument
        from pymongo.errors import PyMongoError

        filtro = _filtro_entidad(id_tarjeta, id_entidad)
        try:
            previo = self._coleccion.find_one_and_update(
                {**filtro, "estado": "Pendiente", "expiraEn": {"$gt": ahora}},
                {
                    "$set": {
                        "estado": "Entregado",
                        "entregadoEn": ahora,
                        "entregadoPor": usuario,
                    },
                    "$unset": {"contenido": "", "expiraEn": ""},
                },
                return_document=ReturnDocument.BEFORE,
            )
            if previo is not None:
                return SobreEntregado(
                    previo["idSobre"],
                    bytes(previo["contenido"]),
                    previo.get("idEntidad"),
                )
            actual = self._coleccion.find_one(filtro, {"estado": 1})
            if actual is not None and actual.get("estado") == "Entregado":
                raise SobreYaEntregado()
            if actual is not None:
                # Pendiente pero vencido: se borra aunque el TTL no haya corrido
                self._coleccion.delete_one({**filtro, "estado": "Pendiente"})
        except PyMongoError as exc:
            raise AlmacenNoDisponible(type(exc).__name__) from None
        raise SobreNoDisponible()

    def descartar(self, id_tarjeta: int, id_sobre: str, id_entidad: int) -> None:
        from pymongo.errors import PyMongoError

        try:
            self._coleccion.delete_one(
                {**_filtro_entidad(id_tarjeta, id_entidad), "idSobre": id_sobre}
            )
        except PyMongoError as exc:
            raise AlmacenNoDisponible(type(exc).__name__) from None


class AlmacenDisco:
    """Mientras no hay MongoDB, solo fuera de producción.

    `{id}.json` guarda el sobre Pendiente con el contenido ya cifrado. Al entregarse se
    borra y queda `{id}.entregado` con quién y cuándo, armado solo con datos de la
    petición (nunca se reescribe lo leído del archivo). Un candado de proceso hace
    atómica la entrega (un servidor de desarrollo).
    """

    _candado = threading.Lock()

    def __init__(self, carpeta: Path) -> None:
        self._carpeta = carpeta

    def _ruta(self, id_tarjeta: int, extension: str = ".json") -> Path:
        """Archivo de la tarjeta, siempre dentro de la carpeta de sobres: el nombre
        sale solo de un entero positivo y la ruta resuelta se verifica.
        """
        if (
            not isinstance(id_tarjeta, int)
            or isinstance(id_tarjeta, bool)
            or id_tarjeta <= 0
        ):
            raise AlmacenNoDisponible("Id de tarjeta inválido")
        carpeta = os.path.realpath(self._carpeta)
        ruta = os.path.realpath(os.path.join(carpeta, f"{id_tarjeta:d}{extension}"))
        if os.path.commonpath([carpeta, ruta]) != carpeta:
            raise AlmacenNoDisponible("Ruta fuera de la carpeta de sobres")
        return Path(ruta)

    def _leer(self, id_tarjeta: int) -> dict[str, Any] | None:
        ruta = self._ruta(id_tarjeta)
        if not ruta.exists():
            return None
        return json.loads(ruta.read_text(encoding="utf-8"))

    def _leer_entregado(self, id_tarjeta: int) -> dict[str, Any] | None:
        ruta = self._ruta(id_tarjeta, ".entregado")
        if not ruta.exists():
            return None
        return json.loads(ruta.read_text(encoding="utf-8"))

    def _escribir(self, id_tarjeta: int, extension: str, texto: str) -> None:
        self._carpeta.mkdir(parents=True, exist_ok=True)
        temporal = self._ruta(id_tarjeta, ".tmp")
        temporal.write_text(texto, encoding="utf-8")
        os.replace(temporal, self._ruta(id_tarjeta, extension))

    def guardar(
        self,
        id_tarjeta: int,
        id_sobre: str,
        contenido: bytes,
        origen: OrigenSobre,
        ahora: datetime,
        expira: datetime,
        id_entidad: int,
    ) -> None:
        documento = _documento(id_sobre, contenido, origen, ahora, expira, id_entidad)
        documento["contenido"] = base64.b64encode(contenido).decode()
        documento["creadoEn"] = ahora.isoformat()
        documento["expiraEn"] = expira.isoformat()
        try:
            with self._candado:
                existente = self._leer(id_tarjeta)
                if existente is not None and not _entidad_visible(
                    existente.get("idEntidad"), id_entidad
                ):
                    raise AlmacenNoDisponible("Sobre perteneciente a otra entidad")
                self._escribir(id_tarjeta, ".json", json.dumps(documento))
                self._ruta(id_tarjeta, ".entregado").unlink(missing_ok=True)
        except OSError as exc:
            raise AlmacenNoDisponible(type(exc).__name__) from None

    def entregar(
        self, id_tarjeta: int, usuario: int, ahora: datetime, id_entidad: int
    ) -> SobreEntregado:
        try:
            with self._candado:
                documento = self._leer(id_tarjeta)
                if documento is None:
                    entregado_doc = self._leer_entregado(id_tarjeta)
                    if entregado_doc is not None and _entidad_visible(
                        entregado_doc.get("idEntidad"), id_entidad
                    ):
                        raise SobreYaEntregado()
                    raise SobreNoDisponible()
                doc_entidad = documento.get("idEntidad")
                if not _entidad_visible(doc_entidad, id_entidad):
                    raise SobreNoDisponible()
                if datetime.fromisoformat(documento["expiraEn"]) <= ahora:
                    self._ruta(id_tarjeta).unlink(missing_ok=True)
                    raise SobreNoDisponible()
                entregado = SobreEntregado(
                    str(documento["idSobre"]),
                    base64.b64decode(documento["contenido"]),
                    doc_entidad,
                )
                entrega = {
                    "idEntidad": id_entidad,
                    "entregadoEn": ahora.isoformat(),
                    "entregadoPor": usuario,
                }
                self._escribir(id_tarjeta, ".entregado", json.dumps(entrega))
                self._ruta(id_tarjeta).unlink()
        except (OSError, ValueError, KeyError) as exc:
            raise AlmacenNoDisponible(type(exc).__name__) from None
        return entregado

    def descartar(self, id_tarjeta: int, id_sobre: str, id_entidad: int) -> None:
        try:
            with self._candado:
                documento = self._leer(id_tarjeta)
                if (
                    documento is not None
                    and _entidad_visible(documento.get("idEntidad"), id_entidad)
                    and documento.get("idSobre") == id_sobre
                ):
                    self._ruta(id_tarjeta).unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            raise AlmacenNoDisponible(type(exc).__name__) from None


# --- Servicio --------------------------------------------------------------------


@dataclass(frozen=True)
class ServicioSobres:
    almacen: Almacen
    cifrador: Cifrador
    cooperativa: str
    sitio_web: str
    dias: int
    id_entidad: int | None = None

    def _exigir_entidad(self) -> int:
        if self.id_entidad is None or self.id_entidad <= 0:
            raise EntidadNoResuelta()
        return self.id_entidad

    def preparar(self, id_tarjeta: int, pin: SecretStr, origen: OrigenSobre) -> str:
        """Arma, cifra y guarda el sobre; devuelve su id (para descartarlo si la
        operación que lo originó falla). AlmacenNoDisponible si no se pudo guardar.
        """
        id_entidad = self._exigir_entidad()
        id_sobre = uuid.uuid4().hex
        pdf = construir_pdf(pin, self.cooperativa, self.sitio_web)
        try:
            cifrado = self.cifrador.cifrar(id_tarjeta, id_sobre, pdf)
        finally:
            del pdf
        ahora = datetime.now(UTC)
        self.almacen.guardar(
            id_tarjeta,
            id_sobre,
            cifrado,
            origen,
            ahora,
            ahora + timedelta(days=self.dias),
            id_entidad,
        )
        return id_sobre

    def descartar(self, id_tarjeta: int, id_sobre: str) -> None:
        """Compensación best-effort: si falla, el sobre igual vence por TTL."""
        id_entidad = self._exigir_entidad()
        try:
            self.almacen.descartar(id_tarjeta, id_sobre, id_entidad)
        except AlmacenNoDisponible:
            logger.warning(
                "sobre_pin: no se pudo descartar el sobre id_tarjeta=%s", id_tarjeta
            )

    def entregar(self, id_tarjeta: int, usuario: int) -> bytes:
        id_entidad = self._exigir_entidad()
        sobre = self.almacen.entregar(
            id_tarjeta, usuario, datetime.now(UTC), id_entidad
        )
        return self.cifrador.descifrar(
            id_tarjeta,
            sobre.id_sobre,
            sobre.contenido,
            doc_entidad=sobre.id_entidad,
        )


def obtener_servicio() -> ServicioSobres | None:
    """None si no se pueden generar sobres: sin SOBRE_PIN_CLAVE, o en producción sin
    MONGO_URI. Nunca conecta a MongoDB sin MONGO_URI. EntidadNoResuelta si no hay
    entidad resuelta.
    """
    # Sin entidad en curso vale la única activa; con varias se rechaza
    try:
        id_entidad = entidad.id_actual()
    except (entidad.EntidadNoResuelta, entidad.RegistroNoDisponible):
        raise EntidadNoResuelta() from None
    s = get_settings()
    try:
        llavero = claves.llavero("sobre-pin")
    except claves.ClavesNoDisponibles:
        return None
    clave_hex = s.sobre_pin_clave.get_secret_value()
    try:
        clave = bytes.fromhex(clave_hex)
    except ValueError:
        clave = b""
    if llavero is None and len(clave) != 32:
        if clave_hex:
            logger.warning("sobre_pin: SOBRE_PIN_CLAVE no es AES-256 (64 hex)")
        return None

    uri = s.mongo_uri.get_secret_value()
    almacen: Almacen
    if s.creditos_omitir_mongo_plan_pdf:
        # TEMPORAL (E0-pendientes): sin MongoDB el sobre queda cifrado en la carpeta
        # local y se descarga una sola vez en el equipo de quien lo pide.
        almacen = AlmacenDisco(Path(s.sobre_pin_dir))
    elif uri:
        almacen = AlmacenMongo(coleccion(COLECCION))
    elif s.app_env != "production":
        almacen = AlmacenDisco(Path(s.sobre_pin_dir))
    else:
        return None
    return ServicioSobres(
        almacen=almacen,
        cifrador=Cifrador(clave, id_entidad, llavero),
        cooperativa=s.cooperativa_nombre,
        sitio_web=s.cooperativa_sitio_web,
        dias=s.sobre_pin_dias,
        id_entidad=id_entidad,
    )
