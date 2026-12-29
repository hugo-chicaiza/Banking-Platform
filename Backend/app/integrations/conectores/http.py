"""Transporte HTTPS hacia un tercero real. Todavía no hay ningún proveedor conectado.

Solo llama a destinos de su lista permitida, nunca a una red interna, y no sigue
redirecciones ni reintenta: los reintentos los decide quien encola la operación (INT-I01).
"""

import logging
import socket
import time
from collections.abc import Collection
from dataclasses import dataclass
from http.cookiejar import CookieJar, DefaultCookiePolicy
from ipaddress import ip_address

import httpx

from app.core.trazabilidad import en_traza_vigente, log_evento
from app.integrations.conectores.contrato import (
    ConectorNoDisponible,
    DestinoNoPermitido,
    RespuestaMalFormada,
    TiempoAgotado,
)

logger = logging.getLogger(__name__)

PLAZO_SEGUNDOS = 10.0
CONEXIONES_MAXIMAS = 10
RESPUESTA_MAXIMA_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Destino:
    """Protocolo, dominio, puerto y ruta exactos."""

    dominio: str
    ruta: str
    puerto: int = 443
    protocolo: str = "https"


class TransporteHttp:
    simulado = False

    def __init__(
        self,
        url: str,
        permitidos: Collection[Destino],
        *,
        transporte: httpx.BaseTransport | None = None,
    ) -> None:
        try:
            self._url = _validar(url, permitidos)
        except DestinoNoPermitido:
            # Sin la URL: puede traer credenciales o datos
            with en_traza_vigente():
                log_evento(logger, "INT_DESTINO_RECHAZADO", nivel=logging.WARNING)
            raise
        self._cliente = httpx.Client(
            follow_redirects=False,
            # Un proxy del ambiente podría desviar la llamada
            trust_env=False,
            timeout=httpx.Timeout(PLAZO_SEGUNDOS, connect=3.0, pool=1.0),
            limits=httpx.Limits(max_connections=CONEXIONES_MAXIMAS),
            # El cliente se comparte entre cooperativas: no guarda cookies
            cookies=CookieJar(DefaultCookiePolicy(allowed_domains=())),
            transport=transporte,
        )

    def enviar(self, cuerpo: bytes) -> bytes:
        limite = time.monotonic() + PLAZO_SEGUNDOS
        dominio = self._url.host
        # Se conecta a la IP ya revisada: si el DNS cambia después, no afecta
        destino = self._url.copy_with(host=_ip_publica(dominio, self._url.port or 443))
        try:
            with self._cliente.stream(
                "POST",
                destino,
                content=cuerpo,
                headers={
                    "Host": self._url.netloc.decode(),
                    "Content-Type": "application/xml; charset=utf-8",
                    "Accept-Encoding": "identity",
                },
                # El certificado se valida contra el dominio, no contra la IP
                extensions={"sni_hostname": dominio},
            ) as respuesta:
                if respuesta.status_code != httpx.codes.OK:
                    raise ConectorNoDisponible
                return _leer(respuesta, limite)
        except httpx.TimeoutException:
            raise TiempoAgotado from None
        except httpx.HTTPError:
            raise ConectorNoDisponible from None


def _validar(url: str, permitidos: Collection[Destino]) -> httpx.URL:
    try:
        partes = httpx.URL(url)
    except (httpx.InvalidURL, ValueError):
        raise DestinoNoPermitido from None
    destino = Destino(
        dominio=partes.host,
        ruta=partes.raw_path.decode("ascii"),
        puerto=partes.port or 443,
        protocolo=partes.scheme,
    )
    if (
        destino not in permitidos
        or destino.protocolo != "https"
        or partes.userinfo
        or partes.fragment
        # Los datos viajan en el cuerpo, nunca en la URL
        or "?" in destino.ruta
    ):
        raise DestinoNoPermitido
    return partes


def _ip_publica(dominio: str, puerto: int) -> str:
    try:
        encontradas = socket.getaddrinfo(
            dominio, puerto, socket.AF_INET, socket.SOCK_STREAM
        )
    except OSError:
        raise ConectorNoDisponible from None
    ips = [str(direccion[0]) for *_, direccion in encontradas]
    if not ips:
        raise ConectorNoDisponible
    # Basta una dirección interna para desconfiar del dominio completo
    if any(not ip_address(ip).is_global or ip_address(ip).is_multicast for ip in ips):
        raise DestinoNoPermitido
    return ips[0]


def _leer(respuesta: httpx.Response, limite: float) -> bytes:
    """Lee sin descomprimir y corta por tamaño o por plazo total."""
    if respuesta.headers.get("Content-Encoding", "identity") != "identity":
        raise RespuestaMalFormada
    contenido = bytearray()
    for bloque in respuesta.iter_raw():
        contenido += bloque
        if len(contenido) > RESPUESTA_MAXIMA_BYTES:
            raise RespuestaMalFormada
        if time.monotonic() > limite:
            raise TiempoAgotado
    return bytes(contenido)
