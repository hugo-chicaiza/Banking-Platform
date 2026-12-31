"""Claves de cifrado desde un gestor separado, con versiones y rotación (SEG-I07.1).

GESTOR_CLAVES elige el origen:
- `configuracion` (por defecto): la clave única de la variable de entorno, con el formato
  de siempre. Nada cambia hasta activar el gestor.
- `keyvault`: Azure Key Vault con la identidad administrada del App Service. Cada
  propósito es un secreto (64 hex = AES-256) y cada versión habilitada, una clave.

Rotar es crear otra versión del secreto: lo nuevo se cifra con ella y lo anterior se lee
con la suya, que va escrita en el propio contenido (`sellar`). Una versión solo se
deshabilita después de recifrar (`app.core.documentos.recifrado`).

El HSM simulado (hsm.py) no pasa por aquí: es exclusivo de desarrollo y pruebas.
Ni los valores ni las respuestas del gestor se registran en logs.
"""

import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Literal

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config.settings import get_settings

logger = logging.getLogger(__name__)

Proposito = Literal["documentos", "sobre-pin"]
# Un secreto por propósito: ninguna clave se reutiliza entre funciones
SECRETOS: dict[Proposito, str] = {
    "documentos": "documentos-clave",
    "sobre-pin": "sobre-pin-clave",
}
_RECURSO = "https://vault.azure.net"
_VERSION_API = "7.6"
_VIGENCIA_CACHE = 300.0
# Una versión desconocida fuerza una relectura, pero no más seguido que esto
_ESPERA_RELECTURA = 15.0
_MAXIMO_PAGINAS = 20

_MARCA = b"ENQ1"
_NONCE = 12


class ClavesNoDisponibles(Exception):
    """El gestor no está configurado, no responde o no tiene una clave utilizable."""


class VersionDesconocida(InvalidTag):
    """El contenido se cifró con una versión que el gestor ya no entrega."""


@dataclass(frozen=True)
class Llavero:
    """Las versiones vigentes de una clave maestra; `activa` cifra lo nuevo."""

    activa: str
    claves: dict[str, bytes] = field(repr=False)

    def __post_init__(self) -> None:
        if self.activa not in self.claves or any(
            len(clave) != 32 or not re.fullmatch(r"[0-9a-zA-Z-]{1,64}", version)
            for version, clave in self.claves.items()
        ):
            raise ClavesNoDisponibles("Llavero inválido")


Derivar = Callable[[bytes], bytes]


def _cabecera(version: str) -> bytes:
    return _MARCA + bytes([len(version)]) + version.encode("ascii")


def version_de(cifrado: bytes) -> str | None:
    """La versión con que se selló; None si es del formato anterior, sin versión."""
    if not cifrado.startswith(_MARCA) or len(cifrado) <= len(_MARCA):
        return None
    inicio = len(_MARCA) + 1
    version = cifrado[inicio : inicio + cifrado[len(_MARCA)]]
    try:
        texto = version.decode("ascii")
    except UnicodeDecodeError:
        return None
    return texto if re.fullmatch(r"[0-9a-zA-Z-]{1,64}", texto) else None


def sellar(llavero: Llavero, derivar: Derivar, contenido: bytes, dato: bytes) -> bytes:
    """AES-256-GCM con la versión activa. La versión queda autenticada con el dato."""
    cabecera = _cabecera(llavero.activa)
    nonce = os.urandom(_NONCE)
    clave = derivar(llavero.claves[llavero.activa])
    return cabecera + nonce + AESGCM(clave).encrypt(nonce, contenido, cabecera + dato)


def abrir(llavero: Llavero, derivar: Derivar, cifrado: bytes, dato: bytes) -> bytes:
    """Inverso de `sellar`. InvalidTag si no corresponde a esta clave o a este dato."""
    version = version_de(cifrado)
    if version is None:
        raise InvalidTag()
    maestra = llavero.claves.get(version)
    if maestra is None:
        raise VersionDesconocida()
    cabecera = _cabecera(version)
    cuerpo = cifrado[len(cabecera) :]
    return AESGCM(derivar(maestra)).decrypt(
        cuerpo[:_NONCE], cuerpo[_NONCE:], cabecera + dato
    )


class GestorKeyVault:
    """Lee las versiones de cada secreto por la API REST de Key Vault."""

    def __init__(
        self,
        url: str,
        *,
        identidad_url: str,
        identidad_cabecera: str,
        id_cliente: str = "",
        transporte: httpx.BaseTransport | None = None,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        destino = httpx.URL(url)
        if (
            destino.scheme != "https"
            or not re.fullmatch(r"[a-z0-9-]{3,24}\.vault\.azure\.net", destino.host)
            or destino.port not in (None, 443)
            or destino.userinfo
            or destino.path != "/"
            or destino.query
        ):
            raise ClavesNoDisponibles("KEY_VAULT_URL inválida")
        if not identidad_url or not identidad_cabecera:
            raise ClavesNoDisponibles("El entorno no tiene identidad administrada")
        self._base = f"https://{destino.host}"
        self._identidad_url = identidad_url
        self._identidad_cabecera = identidad_cabecera
        self._id_cliente = id_cliente
        self._reloj = reloj
        self._candado = threading.Lock()
        self._cache: dict[Proposito, tuple[float, Llavero]] = {}
        self._cliente = httpx.Client(
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(5.0, connect=3.0),
            transport=transporte,
        )

    def llavero(self, proposito: Proposito, *, exige: str | None = None) -> Llavero:
        """El llavero, leído como mucho cada cinco minutos. `exige`: una versión que
        debe estar; si falta (otro proceso ya rotó), se vuelve a leer."""
        with self._candado:
            ahora = self._reloj()
            guardado = self._cache.get(proposito)
            if guardado is not None:
                edad = ahora - guardado[0]
                falta = exige is not None and exige not in guardado[1].claves
                if edad < (_ESPERA_RELECTURA if falta else _VIGENCIA_CACHE):
                    return guardado[1]
            try:
                nuevo = self._leer(proposito)
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                # Solo el tipo: la URL o el cuerpo podrían llevar datos del gestor
                logger.error(
                    "claves: el gestor no respondió proposito=%s error=%s",
                    proposito,
                    type(exc).__name__,
                )
                if guardado is None:
                    raise ClavesNoDisponibles(
                        "El gestor de claves no responde"
                    ) from None
                # Una caída del gestor no corta la lectura de lo ya cifrado
                nuevo = guardado[1]
            else:
                if guardado is None or guardado[1].activa != nuevo.activa:
                    logger.info(
                        "claves: versión activa proposito=%s version=%s versiones=%d",
                        proposito,
                        nuevo.activa[:8],
                        len(nuevo.claves),
                    )
            self._cache[proposito] = (ahora, nuevo)
            return nuevo

    def _token(self) -> str:
        parametros = {"resource": _RECURSO, "api-version": "2019-08-01"}
        if self._id_cliente:
            parametros["client_id"] = self._id_cliente
        respuesta = self._cliente.get(
            self._identidad_url,
            params=parametros,
            headers={"X-IDENTITY-HEADER": self._identidad_cabecera},
        )
        respuesta.raise_for_status()
        return str(respuesta.json()["access_token"])

    def _get(self, url: str, token: str) -> dict[str, Any]:
        destino = httpx.URL(url)
        if f"{destino.scheme}://{destino.netloc.decode()}" != self._base:
            # nextLink viene en la respuesta: el token no sale a otro destino
            raise ValueError("Destino ajeno al gestor")
        respuesta = self._cliente.get(url, headers={"Authorization": f"Bearer {token}"})
        respuesta.raise_for_status()
        return respuesta.json()

    def _leer(self, proposito: Proposito) -> Llavero:
        token = self._token()
        base = f"{self._base}/secrets/{SECRETOS[proposito]}"
        ahora = datetime.now(UTC).timestamp()
        encontradas: list[tuple[float, bool, str]] = []
        siguiente: str | None = f"{base}/versions?api-version={_VERSION_API}"
        for _ in range(_MAXIMO_PAGINAS):
            if not siguiente:
                break
            pagina = self._get(siguiente, token)
            for fila in pagina.get("value") or []:
                atributos = fila["attributes"]
                if not atributos.get("enabled"):
                    continue
                # Vencida o aún sin vigencia: sirve para leer, no para cifrar
                cifra = (
                    (atributos.get("nbf") or 0)
                    <= ahora
                    < (atributos.get("exp") or float("inf"))
                )
                version = str(fila["id"]).rstrip("/").rsplit("/", 1)[-1]
                encontradas.append((atributos["created"], cifra, version))
            siguiente = pagina.get("nextLink")
        else:
            if siguiente:
                raise ValueError("Demasiadas versiones")
        utilizables = [(creada, v) for creada, cifra, v in encontradas if cifra]
        if not utilizables:
            raise ValueError("Sin versión vigente")
        claves = {
            version: bytes.fromhex(
                self._get(f"{base}/{version}?api-version={_VERSION_API}", token)[
                    "value"
                ]
            )
            for _, _, version in sorted(encontradas, reverse=True)
        }
        try:
            return Llavero(max(utilizables)[1], claves)
        except ClavesNoDisponibles:
            raise ValueError("Clave con formato inválido") from None


@lru_cache
def _gestor(url: str, identidad: str, cabecera: str, id_cliente: str) -> GestorKeyVault:
    return GestorKeyVault(
        url,
        identidad_url=identidad,
        identidad_cabecera=cabecera,
        id_cliente=id_cliente,
    )


def llavero(proposito: Proposito, *, exige: str | None = None) -> Llavero | None:
    """Las claves del gestor, o None con GESTOR_CLAVES=configuracion (clave única)."""
    s = get_settings()
    if s.gestor_claves != "keyvault":
        return None
    return _gestor(
        s.key_vault_url,
        s.identity_endpoint,
        s.identity_header.get_secret_value(),
        s.azure_client_id or "",
    ).llavero(proposito, exige=exige)
