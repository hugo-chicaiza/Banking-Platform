"""INT-I02.1: la misma prueba de contrato para cada conector, simulado o por HTTPS."""

import logging
import socket
from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.core.config.logs import _AgregarTraceId
from app.core.database.entidad import Entidad, en_entidad
from app.core.trazabilidad import SIN_TRAZA, en_traza
from app.integrations.conectores import http, mensajes, simulador
from app.integrations.conectores.contrato import (
    Aceptada,
    Conector,
    ConectorNoDisponible,
    DestinoNoPermitido,
    ErrorConector,
    Rechazada,
    RespuestaMalFormada,
    TiempoAgotado,
)
from app.integrations.conectores.http import Destino, TransporteHttp
from app.integrations.conectores.identidad import IDENTIDAD, ConsultaIdentidad
from app.integrations.conectores.proveedor import ConectorProveedor
from app.integrations.conectores.simulador import Caso
from app.integrations.conectores.sri import SRI, ComprobanteFirmado
from app.integrations.conectores.sri_contribuyente import (
    SRI_CONTRIBUYENTE,
    ConsultaContribuyente,
    contribuyente_simulado,
)

URL = "https://proveedor.example/consulta"
PERMITIDOS = (Destino("proveedor.example", "/consulta"),)
CEDULA = "9900000001"  # dato-sintetico: provincia inexistente
CLAVE = "1" * 49


@pytest.fixture(autouse=True)
def ambiente(monkeypatch):
    ajustes = SimpleNamespace(app_env="development")
    monkeypatch.setattr(simulador, "get_settings", lambda: ajustes)
    return ajustes


@pytest.fixture
def dns(monkeypatch):
    """Resuelve el dominio a las IP de la lista, sin usar la red."""
    ips = ["93.184.216.34"]
    monkeypatch.setattr(
        http.socket,
        "getaddrinfo",
        lambda *_: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)) for ip in ips
        ],
    )
    return ips


@dataclass(frozen=True)
class Ejemplo:
    simulado: Callable[[Callable[[], Caso]], Conector[Any, Any]]
    operacion: Any
    solicitud: Any
    rechazo: str


EJEMPLOS = {
    "IDENTIDAD": Ejemplo(
        simulador.identidad_simulada,
        IDENTIDAD,
        ConsultaIdentidad(cedula=CEDULA),
        "CEDULA_NO_ENCONTRADA",
    ),
    "SRI": Ejemplo(
        simulador.sri_simulado,
        SRI,
        ComprobanteFirmado(clave_acceso=CLAVE, xml=b"<factura/>"),
        "COMPROBANTE_RECHAZADO",
    ),
    "SRI_CONTRIBUYENTE": Ejemplo(
        contribuyente_simulado,
        SRI_CONTRIBUYENTE,
        ConsultaContribuyente(ruc=CEDULA + "001"),
        "CONTRIBUYENTE_NO_ENCONTRADO",
    ),
}


def _ok(contenido: bytes, cabeceras: dict[str, str] | None = None) -> httpx.Response:
    # Iterador: el cuerpo llega por partes, como en la red
    return httpx.Response(200, content=iter([contenido]), headers=cabeceras)


def _por_https(ejemplo: Ejemplo, caso: Caso) -> Conector[Any, Any]:
    """Otra implementación: un servidor HTTPS de prueba que da las mismas respuestas."""
    respaldo: Any = ejemplo.simulado(lambda: caso)

    def atender(peticion: httpx.Request) -> httpx.Response:
        try:
            return _ok(respaldo.transporte.enviar(peticion.read()))
        except TiempoAgotado:
            raise httpx.ReadTimeout("", request=peticion) from None

    transporte = TransporteHttp(
        URL, PERMITIDOS, transporte=httpx.MockTransport(atender)
    )
    return ConectorProveedor(ejemplo.operacion, transporte)


@pytest.fixture(params=["simulado", "https"])
def crear(request, dns):
    if request.param == "https":
        return _por_https
    return lambda ejemplo, caso: ejemplo.simulado(lambda: caso)


@pytest.fixture(params=EJEMPLOS)
def ejemplo(request):
    return EJEMPLOS[request.param]


def test_contrato_exito(crear, ejemplo):
    respuesta = crear(ejemplo, Caso.EXITO).ejecutar(ejemplo.solicitud)

    assert isinstance(respuesta, Aceptada)
    assert ejemplo.operacion.corresponde(ejemplo.solicitud, respuesta.datos)
    assert respuesta.duracion_ms >= 0


def test_contrato_rechazo(crear, ejemplo):
    respuesta = crear(ejemplo, Caso.RECHAZO).ejecutar(ejemplo.solicitud)

    assert isinstance(respuesta, Rechazada)
    assert respuesta.codigo == ejemplo.rechazo
    assert respuesta.motivo


@pytest.mark.parametrize(
    ("caso", "error"),
    [
        (Caso.TIEMPO_AGOTADO, TiempoAgotado),
        (Caso.MAL_FORMADA, RespuestaMalFormada),
    ],
)
def test_contrato_fallos(crear, ejemplo, caso, error):
    with pytest.raises(error):
        crear(ejemplo, caso).ejecutar(ejemplo.solicitud)


def test_la_respuesta_dice_si_es_simulada(dns):
    ejemplo = EJEMPLOS["IDENTIDAD"]

    simulada = ejemplo.simulado(lambda: Caso.EXITO).ejecutar(ejemplo.solicitud)
    real = _por_https(ejemplo, Caso.EXITO).ejecutar(ejemplo.solicitud)

    assert (simulada.simulado, real.simulado) == (True, False)


def test_el_caso_se_lee_en_cada_llamada():
    casos = iter([Caso.EXITO, Caso.RECHAZO])
    conector = simulador.identidad_simulada(lambda: next(casos))
    solicitud = ConsultaIdentidad(cedula=CEDULA)

    assert isinstance(conector.ejecutar(solicitud), Aceptada)
    assert isinstance(conector.ejecutar(solicitud), Rechazada)


def test_en_produccion_ningun_simulador_responde(ambiente, ejemplo):
    ambiente.app_env = "production"

    for caso in Caso:
        with pytest.raises(ConectorNoDisponible):
            ejemplo.simulado(lambda caso=caso: caso).ejecutar(ejemplo.solicitud)


@pytest.fixture
def registros(caplog):
    """Registros con el traceId que les pone la aplicación."""
    filtro = _AgregarTraceId()
    caplog.handler.addFilter(filtro)
    caplog.set_level(logging.INFO)
    yield caplog
    caplog.handler.removeFilter(filtro)


def _ejecutar_caso(ejemplo: Ejemplo, caso: Caso) -> str:
    """Ejecuta el caso y devuelve el resultado que se debe registrar."""
    try:
        respuesta = ejemplo.simulado(lambda: caso).ejecutar(ejemplo.solicitud)
    except ErrorConector as exc:
        return exc.codigo
    return "RECHAZADA" if isinstance(respuesta, Rechazada) else "ACEPTADA"


@pytest.mark.parametrize("caso", list(Caso))
def test_cada_llamada_queda_con_el_trace_id_de_la_peticion(registros, ejemplo, caso):
    with en_traza("traza-1"):
        resultado = _ejecutar_caso(ejemplo, caso)

    (registro,) = registros.records
    assert registro.trace_id == "traza-1"
    assert "evento=INT_CONECTOR_LLAMADA" in registro.getMessage()
    assert f"resultado={resultado} " in registro.getMessage()


def test_fuera_de_una_peticion_cada_llamada_abre_su_trace_id(registros):
    with en_traza(SIN_TRAZA):
        _ejecutar_caso(EJEMPLOS["SRI"], Caso.EXITO)
        _ejecutar_caso(EJEMPLOS["SRI"], Caso.TIEMPO_AGOTADO)

    trazas = {registro.trace_id for registro in registros.records}
    assert len(trazas) == 2
    assert SIN_TRAZA not in trazas


def test_destino_rechazado_queda_registrado_sin_la_url(registros):
    with en_traza("traza-2"), pytest.raises(DestinoNoPermitido):
        TransporteHttp("https://usuario:secreto@otro.example/", PERMITIDOS)

    (registro,) = registros.records
    assert registro.trace_id == "traza-2"
    assert "evento=INT_DESTINO_RECHAZADO" in registro.getMessage()
    assert "otro.example" not in registro.getMessage()
    assert "secreto" not in registro.getMessage()


# --- Respuestas en las que no se puede confiar ---------------------------------------


def _con_respuesta(contenido: bytes) -> Conector[Any, Any]:
    transporte: Any = SimpleNamespace(simulado=True, enviar=lambda _: contenido)
    return ConectorProveedor(IDENTIDAD, transporte)


def _identidad(**cambios: str) -> bytes:
    campos = {
        "estado": "ACEPTADA",
        "cedula": CEDULA,
        "nombres": "PERSONA DE PRUEBA",
        "fecha_nacimiento": "1990-01-15",
    }
    return mensajes.escribir("respuesta", campos | cambios)


@pytest.mark.parametrize(
    "contenido",
    [
        pytest.param(b"", id="vacia"),
        pytest.param(b"<respuesta>", id="xml_cortado"),
        pytest.param(b"<otra/>", id="otra_raiz"),
        pytest.param(b"<respuesta/>", id="sin_estado"),
        pytest.param(_identidad(estado="QUIZA"), id="estado_desconocido"),
        pytest.param(_identidad(cedula="9900000002"), id="otra_persona"),
        pytest.param(_identidad(fecha_nacimiento="ayer"), id="tipo_erroneo"),
        pytest.param(_identidad(fecha_defuncion="1980-01-01"), id="incoherente"),
        pytest.param(_identidad(extra="1"), id="campo_adicional"),
        pytest.param(
            _identidad().replace(b"</respuesta>", b"<cedula>1</cedula></respuesta>"),
            id="campo_repetido",
        ),
        pytest.param(
            b"<respuesta><estado>RECHAZADA</estado></respuesta>",
            id="rechazo_sin_motivo",
        ),
        pytest.param(
            b'<?xml version="1.0" encoding="no-existe"?><respuesta/>', id="codificacion"
        ),
    ],
)
def test_respuesta_dudosa_nunca_es_aceptada(contenido):
    with pytest.raises(RespuestaMalFormada):
        _con_respuesta(contenido).ejecutar(ConsultaIdentidad(cedula=CEDULA))


# REQ asvs 1.5.1
@pytest.mark.parametrize(
    "dtd",
    [
        b'<!DOCTYPE respuesta [<!ENTITY x SYSTEM "file:///etc/passwd">]>',
        b'<!DOCTYPE respuesta [<!ENTITY x "1">]>',
        b'<!DOCTYPE respuesta SYSTEM "https://proveedor.example/x.dtd">',
        b"<!DOCTYPE respuesta>",
    ],
)
def test_xml_con_dtd_o_entidades_se_rechaza(dtd):
    # El mismo mensaje sin DTD es válido: lo que se rechaza es la DTD
    assert mensajes.leer("respuesta", _identidad())
    with pytest.raises(RespuestaMalFormada):
        mensajes.leer("respuesta", dtd + _identidad())


def test_los_textos_se_escapan_al_escribir():
    campos = {"nombres": "<b>A & 'B'</b>"}

    assert mensajes.leer("solicitud", mensajes.escribir("solicitud", campos)) == campos


def test_registros_y_errores_sin_datos_personales(caplog):
    caplog.set_level(logging.INFO)
    solicitud = ConsultaIdentidad(cedula=CEDULA)
    with en_entidad(Entidad(2)):
        aceptada = _con_respuesta(_identidad()).ejecutar(solicitud)
    with pytest.raises(RespuestaMalFormada) as error:
        _con_respuesta(_identidad(fecha_nacimiento="ayer")).ejecutar(solicitud)

    assert "entidad=2 simulado=True resultado=ACEPTADA" in caplog.text
    assert "resultado=RESPUESTA_MAL_FORMADA" in caplog.text
    visible = f"{caplog.text}{solicitud!r}{aceptada!r}{error.value!r}"
    assert error.value.__suppress_context__
    assert CEDULA not in visible
    assert "PERSONA DE PRUEBA" not in visible


def test_ruc_no_sale_en_la_traza_y_la_respuesta_debe_corresponder(registros):
    consulta = EJEMPLOS["SRI_CONTRIBUYENTE"].solicitud
    salida = contribuyente_simulado().ejecutar(consulta)
    assert isinstance(salida, Aceptada) and salida.simulado
    otro_ruc = "9900000002001"  # dato-sintetico: provincia inexistente
    falsa = mensajes.escribir(
        "respuesta",
        {"estado": "ACEPTADA", "ruc": otro_ruc, "estado_inscripcion": "ACTIVO"},
    )
    transporte: Any = SimpleNamespace(simulado=True, enviar=lambda _: falsa)
    with pytest.raises(RespuestaMalFormada):
        ConectorProveedor(SRI_CONTRIBUYENTE, transporte).ejecutar(consulta)

    visible = f"{registros.text}{consulta!r}{salida!r}"
    assert consulta.ruc not in visible
    assert otro_ruc not in visible


# --- Transporte HTTPS ----------------------------------------------------------------


def _transporte(atender, url: str = URL) -> TransporteHttp:
    return TransporteHttp(url, PERMITIDOS, transporte=httpx.MockTransport(atender))


def _no_debe_llamar(_: httpx.Request) -> httpx.Response:
    pytest.fail("No debía conectarse")


@pytest.mark.parametrize(
    "url",
    [
        "http://proveedor.example/consulta",
        "https://otro.example/consulta",
        "https://proveedor.example.otro.example/consulta",
        "https://proveedor.example:8443/consulta",
        "https://proveedor.example/otra",
        "https://proveedor.example/consulta/../otra",
        "https://proveedor.example/consulta?dato=1",
        "https://usuario:clave@proveedor.example/consulta",
        "https://proveedor.example@otro.example/consulta",
        "https://127.0.0.1/consulta",
        "file:///etc/passwd",
        "no es una url",
    ],
)
def test_destino_fuera_de_la_lista_se_rechaza(url):
    with pytest.raises(DestinoNoPermitido):
        _transporte(_no_debe_llamar, url)


def test_http_se_rechaza_aunque_este_en_la_lista():
    permitido = Destino("proveedor.example", "/consulta", 443, "http")

    with pytest.raises(DestinoNoPermitido):
        TransporteHttp("http://proveedor.example:443/consulta", [permitido])


@pytest.mark.parametrize(
    "ip",
    ["127.0.0.1", "10.0.0.4", "172.16.0.1", "192.168.1.1", "169.254.169.254", "0.0.0.0"]
    + ["100.64.0.1", "224.0.0.1"],
)
def test_dominio_permitido_que_apunta_a_red_interna_se_rechaza(dns, ip):
    dns.append(ip)

    with pytest.raises(DestinoNoPermitido):
        _transporte(_no_debe_llamar).enviar(b"")


def test_se_conecta_a_la_ip_revisada_y_valida_el_dominio(dns):
    vistas: list[httpx.Request] = []

    def atender(peticion: httpx.Request) -> httpx.Response:
        vistas.append(peticion)
        return _ok(b"ok", {"Set-Cookie": "a=1"})

    transporte = _transporte(atender)
    transporte.enviar(b"uno")
    transporte.enviar(b"dos")

    assert len(vistas) == 2
    for peticion in vistas:
        assert peticion.url.host == dns[0]
        assert peticion.headers["Host"] == "proveedor.example"
        assert peticion.extensions["sni_hostname"] == "proveedor.example"
        assert "Cookie" not in peticion.headers


# REQ asvs 15.3.2
def test_no_sigue_redirecciones(dns):
    llamadas = 0

    def atender(_: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        return httpx.Response(302, headers={"Location": "https://otro.example/"})

    with pytest.raises(ConectorNoDisponible):
        _transporte(atender).enviar(b"")
    assert llamadas == 1


@pytest.mark.parametrize(
    ("respuesta", "error"),
    [
        (httpx.Response(500), ConectorNoDisponible),
        (httpx.Response(200, headers={"Content-Encoding": "br"}), RespuestaMalFormada),
        (
            _ok(b"x" * (http.RESPUESTA_MAXIMA_BYTES + 1)),
            RespuestaMalFormada,
        ),
    ],
)
def test_respuesta_http_inaceptable(dns, respuesta, error):
    with pytest.raises(error):
        _transporte(lambda _: respuesta).enviar(b"")


def test_plazo_total_corta_una_respuesta_lenta(dns, monkeypatch):
    reloj = iter([0.0, http.PLAZO_SEGUNDOS + 1])
    monkeypatch.setattr(http, "time", SimpleNamespace(monotonic=lambda: next(reloj)))

    with pytest.raises(TiempoAgotado):
        _transporte(lambda _: _ok(b"x")).enviar(b"")


def test_fallos_de_red_se_traducen(dns, monkeypatch):
    def caido(peticion: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("", request=peticion)

    with pytest.raises(ConectorNoDisponible):
        _transporte(caido).enviar(b"")

    def sin_dns(*_):
        raise socket.gaierror

    monkeypatch.setattr(http.socket, "getaddrinfo", sin_dns)
    with pytest.raises(ConectorNoDisponible):
        _transporte(_no_debe_llamar).enviar(b"")


def test_cada_error_tiene_un_codigo_propio():
    codigos = {clase.codigo for clase in ErrorConector.__subclasses__()}

    assert len(codigos) == len(ErrorConector.__subclasses__()) == 4
