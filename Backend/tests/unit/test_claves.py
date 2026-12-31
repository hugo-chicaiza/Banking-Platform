"""SEG-I07.1: claves desde el gestor, con versiones y rotación sin perder lo cifrado."""

import hashlib
import time
from typing import Any

import httpx
import pytest
from cryptography.exceptions import InvalidTag

from app.core.config.settings import Settings
from app.core.database import entidad
from app.core.documentos import (
    AlmacenamientoNoDisponible,
    DocumentoNoEncontrado,
    recifrado,
)
from app.core.documentos import servicio as documentos
from app.core.documentos.almacen import AlmacenMemoria
from app.core.documentos.servicio import ServicioDocumentos
from app.core.security import claves
from app.core.security.claves import ClavesNoDisponibles, GestorKeyVault, Llavero
from app.modules.tarjetas import sobre_pin
from app.modules.tarjetas.sobre_pin import AlmacenNoDisponible, Cifrador

URL = "https://boveda-prueba.vault.azure.net"
IDENTIDAD = "http://127.0.0.1:41000/msi/token"
PDF = b"%PDF-1.4\n%prueba\n%%EOF\n"
V1, V2 = "a" * 32, "b" * 32
K1, K2 = b"\x11" * 32, b"\x22" * 32
UNA = Llavero(V1, {V1: K1})
DOS = Llavero(V2, {V2: K2, V1: K1})


class Boveda:
    """Key Vault de mentira detrás de httpx.MockTransport."""

    def __init__(self) -> None:
        self.versiones: dict[str, dict[str, Any]] = {}
        self.caida = False
        self.siguiente: str | None = None
        self.pedidos: list[httpx.Request] = []
        self.ahora = 1000.0

    def poner(self, version: str, valor: str, **atributos: Any) -> None:
        base = {"enabled": True, "created": len(self.versiones) + 1}
        self.versiones[version] = {"valor": valor, "atributos": base | atributos}

    def responder(self, pedido: httpx.Request) -> httpx.Response:
        self.pedidos.append(pedido)
        if self.caida:
            return httpx.Response(503, text="detalle interno del gestor")
        if pedido.url.host == "127.0.0.1":
            assert pedido.headers["X-IDENTITY-HEADER"] == "cabecera-ficticia"
            assert pedido.url.params["resource"] == "https://vault.azure.net"
            return httpx.Response(200, json={"access_token": "ficha-ficticia"})
        assert pedido.url.host == "boveda-prueba.vault.azure.net"
        assert pedido.headers["Authorization"] == "Bearer ficha-ficticia"
        assert pedido.url.path.startswith("/secrets/documentos-clave/")
        final = pedido.url.path.rsplit("/", 1)[-1]
        if final != "versions":
            return httpx.Response(200, json={"value": self.versiones[final]["valor"]})
        filas = [
            {
                "id": f"{URL}/secrets/documentos-clave/{v}",
                "attributes": d["atributos"],
            }
            for v, d in self.versiones.items()
        ]
        if self.siguiente:
            return httpx.Response(
                200, json={"value": filas, "nextLink": self.siguiente}
            )
        if "pagina" in pedido.url.params or len(filas) < 2:
            return httpx.Response(200, json={"value": filas[1:] or filas})
        siguiente = f"{URL}/secrets/documentos-clave/versions?pagina=2"
        return httpx.Response(200, json={"value": filas[:1], "nextLink": siguiente})

    def gestor(self) -> GestorKeyVault:
        return GestorKeyVault(
            URL,
            identidad_url=IDENTIDAD,
            identidad_cabecera="cabecera-ficticia",
            transporte=httpx.MockTransport(self.responder),
            reloj=lambda: self.ahora,
        )


@pytest.fixture
def boveda() -> Boveda:
    b = Boveda()
    b.poner(V1, K1.hex())
    return b


def _documentos(llavero: Llavero | None, id_entidad: int = 1, **kw: Any):
    return ServicioDocumentos(
        kw.get("almacen") or AlmacenMemoria(), K1, 5_000_000, id_entidad, llavero
    )


# --- Gestor ----------------------------------------------------------------------


def test_la_version_nueva_cifra_y_la_anterior_sigue_disponible(boveda):
    gestor = boveda.gestor()
    assert gestor.llavero("documentos").activa == V1
    boveda.poner(V2, K2.hex())
    assert gestor.llavero("documentos").activa == V1  # en caché
    boveda.ahora += 301

    llavero = gestor.llavero("documentos")

    assert llavero.activa == V2
    assert llavero.claves == {V1: K1, V2: K2}  # reunidas de dos páginas


def test_deshabilitada_no_se_lee_y_vencida_o_futura_solo_descifra(boveda):
    ahora = time.time()
    boveda.poner("c" * 32, "33" * 32, enabled=False)
    boveda.poner("d" * 32, "44" * 32, exp=ahora - 60)
    boveda.poner("e" * 32, "55" * 32, nbf=ahora + 3600)

    llavero = boveda.gestor().llavero("documentos")

    assert llavero.activa == V1
    assert set(llavero.claves) == {V1, "d" * 32, "e" * 32}


def test_sin_version_vigente_no_hay_claves():
    b = Boveda()
    b.poner(V1, K1.hex(), exp=time.time() - 60)
    with pytest.raises(ClavesNoDisponibles):
        b.gestor().llavero("documentos")


@pytest.mark.parametrize("valor", ["corta", "11" * 16, "zz" * 32])
def test_clave_que_no_es_aes256_se_rechaza(valor):
    b = Boveda()
    b.poner(V1, valor)
    with pytest.raises(ClavesNoDisponibles):
        b.gestor().llavero("documentos")


def test_caida_del_gestor_conserva_lo_leido_y_no_registra_valores(boveda, caplog):
    gestor = boveda.gestor()
    gestor.llavero("documentos")
    boveda.caida = True
    boveda.ahora += 301
    assert gestor.llavero("documentos").claves == {V1: K1}
    with pytest.raises(ClavesNoDisponibles):
        boveda.gestor().llavero("documentos")
    for secreto in (K1.hex(), "ficha-ficticia", "cabecera-ficticia", "detalle interno"):
        assert secreto not in caplog.text
    assert K1.hex() not in repr(UNA) and repr(K1) not in repr(UNA)


def test_version_que_falta_fuerza_relectura_espaciada(boveda):
    gestor = boveda.gestor()
    gestor.llavero("documentos")
    boveda.poner(V2, K2.hex())
    antes = len(boveda.pedidos)
    assert V2 not in gestor.llavero("documentos", exige=V2).claves
    assert len(boveda.pedidos) == antes
    boveda.ahora += 16
    assert V2 in gestor.llavero("documentos", exige=V2).claves


@pytest.mark.parametrize(
    "ajeno",
    [
        "https://otro.example/secrets",
        "http://boveda-prueba.vault.azure.net/x",
        "https://boveda-prueba.vault.azure.net.example/x",
    ],
)
def test_el_token_no_sale_a_otro_destino(boveda, ajeno):
    boveda.siguiente = ajeno
    with pytest.raises(ClavesNoDisponibles):
        boveda.gestor().llavero("documentos")
    assert all(str(p.url) != ajeno for p in boveda.pedidos)


def test_paginacion_sin_fin_se_corta(boveda):
    boveda.siguiente = f"{URL}/secrets/documentos-clave/versions?pagina=2"
    with pytest.raises(ClavesNoDisponibles):
        boveda.gestor().llavero("documentos")


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://boveda-prueba.vault.azure.net",
        "https://boveda-prueba.vault.azure.net.example",
        "https://u:p@boveda-prueba.vault.azure.net",
        "https://boveda-prueba.vault.azure.net/secrets",
        "https://boveda-prueba.vault.azure.net:8443",
    ],
)
def test_url_del_gestor_invalida(url):
    with pytest.raises(ClavesNoDisponibles):
        GestorKeyVault(url, identidad_url=IDENTIDAD, identidad_cabecera="x")


def test_sin_identidad_administrada_no_hay_gestor():
    with pytest.raises(ClavesNoDisponibles):
        GestorKeyVault(URL, identidad_url="", identidad_cabecera="")


def test_la_configuracion_elige_el_origen(monkeypatch, boveda):
    ajustes = Settings.model_construct(gestor_claves="configuracion")
    monkeypatch.setattr(claves, "get_settings", lambda: ajustes)
    assert claves.llavero("documentos") is None
    ajustes.gestor_claves = "keyvault"
    with pytest.raises(ClavesNoDisponibles):
        claves.llavero("documentos")
    monkeypatch.setattr(claves, "_gestor", lambda *_a: boveda.gestor())
    llavero = claves.llavero("documentos")
    assert llavero is not None and llavero.activa == V1


# --- Documentos ------------------------------------------------------------------


def test_rotar_no_pierde_documentos_y_lo_nuevo_usa_la_version_activa():
    almacen = AlmacenMemoria()
    sin_gestor = _documentos(None, almacen=almacen).guardar(PDF, origen="x")
    primera = _documentos(UNA, almacen=almacen).guardar(PDF, origen="x")
    rotado = _documentos(DOS, almacen=almacen)
    segunda = rotado.guardar(PDF, origen="x")

    for ref in (sin_gestor, primera, segunda):
        assert rotado.leer(ref.clave).contenido == PDF
    cifrados = [almacen.leer(r.clave, 1) for r in (sin_gestor, primera, segunda)]
    versiones = [claves.version_de(c.contenido) for c in cifrados]
    assert versiones == [None, V1, V2]


def test_ninguna_entidad_abre_lo_de_otra():
    servicio = _documentos(UNA, 2)
    cifrado = servicio.cifrar("doc", PDF, 2)
    assert servicio.descifrar("doc", cifrado, 2, 2) == PDF
    for clave, id_entidad in (("doc", 3), ("doc", 1), ("otro", 2)):
        with pytest.raises(InvalidTag):
            servicio.descifrar(clave, cifrado, id_entidad, id_entidad)


def test_cambiar_la_version_escrita_no_abre_el_contenido():
    # Aunque ambas versiones tuvieran la misma clave, la cabecera va autenticada
    misma = Llavero(V1, {V1: K1, V2: K1})
    cifrado = claves.sellar(misma, lambda c: c, PDF, b"dato")
    with pytest.raises(InvalidTag):
        claves.abrir(
            misma, lambda c: c, cifrado.replace(V1.encode(), V2.encode()), b"dato"
        )
    with pytest.raises(InvalidTag):
        claves.abrir(misma, lambda c: c, b"sin version", b"dato")


def test_version_retirada_no_se_entrega_y_una_nueva_se_vuelve_a_pedir(monkeypatch):
    servicio = _documentos(UNA)
    cifrado = _documentos(DOS).cifrar("doc", PDF, 1)
    monkeypatch.setattr(claves, "llavero", lambda _p, exige=None: UNA)
    with pytest.raises(claves.VersionDesconocida):
        servicio.descifrar("doc", cifrado, 1, 1)
    monkeypatch.setattr(claves, "llavero", lambda _p, exige=None: DOS)
    assert servicio.descifrar("doc", cifrado, 1, 1) == PDF


def test_gestor_caido_responde_no_disponible(monkeypatch):
    def cae(*_a: Any, **_k: Any) -> None:
        raise ClavesNoDisponibles()

    ref = (escribe := _documentos(DOS)).guardar(PDF, origen="x")
    lee = _documentos(UNA, almacen=escribe.almacen)
    monkeypatch.setattr(claves, "llavero", cae)
    with pytest.raises(AlmacenamientoNoDisponible):
        lee.leer(ref.clave)
    with entidad.en_entidad(entidad.Entidad(1)):
        with pytest.raises(AlmacenamientoNoDisponible):
            documentos.obtener_servicio()
        assert sobre_pin.obtener_servicio() is None


def test_obtener_servicio_usa_el_gestor(monkeypatch):
    monkeypatch.setattr(claves, "llavero", lambda _p, exige=None: UNA)
    monkeypatch.setattr(documentos, "coleccion", lambda _n: None)
    with entidad.en_entidad(entidad.Entidad(2)):
        with pytest.raises(AlmacenamientoNoDisponible):
            documentos.obtener_servicio()
        monkeypatch.setattr(documentos, "coleccion", lambda _n: Coleccion())
        servicio = documentos.obtener_servicio()
    assert servicio.llavero is UNA and servicio.id_entidad == 2


# --- Sobres de PIN ---------------------------------------------------------------


def test_rotar_no_pierde_sobres(monkeypatch):
    heredado = Cifrador(K1, 2).cifrar(301, "s", b"sobre")
    anterior = Cifrador(b"", 2, UNA).cifrar(301, "s", b"sobre")
    rotado = Cifrador(b"", 2, DOS)
    nuevo = rotado.cifrar(301, "s", b"sobre")

    for cifrado in (heredado, anterior, nuevo):
        assert rotado.descifrar(301, "s", cifrado, doc_entidad=2) == b"sobre"
        with pytest.raises(AlmacenNoDisponible):
            Cifrador(b"", 3, DOS).descifrar(301, "s", cifrado, doc_entidad=3)
        with pytest.raises(AlmacenNoDisponible):
            rotado.descifrar(302, "s", cifrado, doc_entidad=2)
    monkeypatch.setattr(claves, "llavero", lambda _p, exige=None: UNA)
    with pytest.raises(AlmacenNoDisponible):
        Cifrador(b"", 2, UNA).descifrar(301, "s", nuevo, doc_entidad=2)


# --- Recifrado -------------------------------------------------------------------


class Coleccion:
    def __init__(self) -> None:
        self.docs: dict[str, dict[str, Any]] = {}
        self.al_actualizar: Any = None

    def poner(self, clave: str, cifrado: bytes, id_entidad: int | None) -> None:
        self.docs[clave] = {
            "_id": clave,
            "contenido": cifrado,
            "sha256": hashlib.sha256(PDF).hexdigest(),
        }
        if id_entidad is not None:
            self.docs[clave]["idEntidad"] = id_entidad

    def create_index(self, *_a: Any, **_k: Any) -> None: ...

    def find(self, *_a: Any) -> list[dict[str, Any]]:
        return [{"_id": clave} for clave in self.docs]

    def find_one(self, filtro: dict[str, Any], *_a: Any) -> dict[str, Any] | None:
        doc = self.docs.get(filtro["_id"])
        return dict(doc) if doc else None

    def update_one(self, filtro: dict[str, Any], cambio: dict[str, Any]) -> Any:
        if self.al_actualizar:
            self.al_actualizar()
        doc = self.docs[filtro["_id"]]
        igual = doc["contenido"] == filtro["contenido"]
        if igual:
            doc.update(cambio["$set"])

        class Cambio:
            modified_count = int(igual)

        return Cambio()


@pytest.fixture
def con_historia() -> Coleccion:
    col = Coleccion()
    col.poner("heredado", _documentos(None).cifrar("heredado", PDF, 1), 1)
    col.poner("previo", _documentos(UNA).cifrar("previo", PDF, 2), 2)
    col.poner("actual", _documentos(DOS).cifrar("actual", PDF, 2), 2)
    return col


def test_recifrar_permite_retirar_la_version_anterior(con_historia):
    seco = recifrado.recifrar(con_historia, DOS, aplicar=False)
    assert (seco.pendientes, seco.al_dia, seco.recifrados) == (2, 1, 0)

    hecho = recifrado.recifrar(con_historia, DOS, aplicar=True)
    assert (hecho.recifrados, hecho.pendientes, hecho.ilegibles) == (2, 0, 0)
    assert recifrado.recifrar(con_historia, DOS, aplicar=True).al_dia == 3

    solo_nueva = _documentos(Llavero(V2, {V2: K2}))
    for clave, doc in con_historia.docs.items():
        entidad_doc = doc["idEntidad"]
        assert (
            solo_nueva.descifrar(clave, doc["contenido"], entidad_doc, entidad_doc)
            == PDF
        )


def test_recifrar_no_toca_lo_ilegible_ni_lo_que_cambio(con_historia):
    ajeno = _documentos(Llavero(V1, {V1: b"\x99" * 32})).cifrar("ajeno", PDF, 2)
    con_historia.poner("ajeno", ajeno, 2)
    con_historia.docs["previo"]["sha256"] = "0" * 64
    con_historia.al_actualizar = lambda: con_historia.docs["heredado"].update(
        contenido=b"otro"
    )

    total = recifrado.recifrar(con_historia, DOS, aplicar=True)

    assert (total.ilegibles, total.recifrados, total.pendientes) == (2, 0, 1)
    assert con_historia.docs["ajeno"]["contenido"] == ajeno
    assert con_historia.docs["heredado"]["contenido"] == b"otro"


def test_cli_de_recifrado(monkeypatch, con_historia):
    monkeypatch.setattr(recifrado, "coleccion", lambda _n: con_historia)
    monkeypatch.setattr(claves, "llavero", lambda _p, exige=None: DOS)
    assert recifrado.main([]) == 0
    assert recifrado.main(["--aplicar"]) == 0
    monkeypatch.setattr(claves, "llavero", lambda _p, exige=None: None)
    with pytest.raises(SystemExit):
        recifrado.main([])


def test_documento_inexistente_sigue_siendo_404():
    with pytest.raises(DocumentoNoEncontrado):
        _documentos(DOS).leer("nada")
