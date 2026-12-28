"""AIS-01: los catálogos comunes a todas las cooperativas solo los escribe el
administrador de plataforma. Sin BD."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.migraciones.archivos import descubrir
from app.core.security import plataforma
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.catalogos import administracion
from app.modules.catalogos.router import router
from app.modules.contabilidad.tipos_conceptos_api import edicion
from scripts import revisar_filtro_entidad
from tests.sesion import simular_sesion, usuario_con_roles

MIGRACIONES = Path(__file__).parents[2] / "migrations" / "cooperativa"
BASE = "/api/v1/catalogos"
COMUNES = sorted(c.clave for c in administracion.CATALOGOS.values() if c.comun)


def _conceder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plataforma, "_consultar", lambda _id: True)


def _cliente() -> tuple[TestClient, MagicMock]:
    conn = MagicMock()
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.include_router(edicion, prefix="/api/v1/contabilidad")
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("ADMIN"))
    return TestClient(app, raise_server_exceptions=False), conn


def test_comun_coincide_con_el_grupo_que_declaran_las_migraciones():
    archivos = [(m.archivo, m.contenido) for m in descubrir(MIGRACIONES)]
    grupos = revisar_filtro_entidad._evaluar(archivos).grupos
    for catalogo in administracion.CATALOGOS.values():
        esquema, tabla = catalogo.tabla.casefold().split(".")
        assert catalogo.comun == (grupos[(esquema, tabla)] == "Común"), catalogo.clave


def test_el_descriptor_publica_los_reservados():
    reservados = {
        d["clave"] for d in administracion.descriptores() if d["soloPlataforma"]
    }
    assert reservados == set(COMUNES)
    assert {"paises", "ciudades", "denominaciones", "canales"} <= reservados


def _escrituras(clave: str) -> list[tuple[str, str]]:
    return [
        ("POST", f"{BASE}/administracion/{clave}"),
        ("POST", f"{BASE}/administracion/{clave}/confirmacion"),
        ("PATCH", f"{BASE}/administracion/{clave}/1"),
        ("DELETE", f"{BASE}/administracion/{clave}/1"),
    ]


@pytest.mark.parametrize(
    "metodo,url",
    [e for clave in COMUNES for e in _escrituras(clave)]
    + [
        ("POST", f"{BASE}/tipos-documento"),
        ("PATCH", f"{BASE}/tipos-documento/PAS"),
        ("PATCH", "/api/v1/contabilidad/tipos-asiento/1"),
    ],
)
def test_el_admin_de_una_cooperativa_no_escribe_un_catalogo_comun(metodo, url):
    cliente, conn = _cliente()
    cuerpo = None if metodo == "DELETE" else {"estado": "I"}
    respuesta = cliente.request(metodo, url, json=cuerpo)
    # Un cuerpo que no cumple el esquema no llega a escribir: da igual el 422
    assert respuesta.status_code in (403, 422), respuesta.text
    conn.execute.assert_not_called()


def test_el_administrador_de_plataforma_pasa(monkeypatch):
    _conceder(monkeypatch)
    cliente, _ = _cliente()
    respuesta = cliente.post(f"{BASE}/administracion/canales/confirmacion")
    assert respuesta.status_code == 200, respuesta.text


def test_un_catalogo_propio_no_pide_la_concesion():
    cliente, _ = _cliente()
    respuesta = cliente.post(f"{BASE}/administracion/comisiones/confirmacion")
    # Llega a la regla del catálogo (no pide código), no al control de plataforma
    assert respuesta.json()["code"] == "CONFIRMACION_NO_APLICA", respuesta.text


@pytest.mark.parametrize(
    "codigo,tipo",
    [
        ("CAT-CANAL", "Canal"),
        ("CAT-DENOMINACION", "Denominacion"),
        ("CAT-EDITAR-DOCUMENTO", "TipoDocumentoIdentidad"),
    ],
)
def test_aprobar_un_catalogo_comun_exige_la_concesion(monkeypatch, codigo, tipo):
    operacion = registro_inicial().obtener(codigo, tipo)
    actor = Actor(
        "u", "org", None, 7, ("ADMIN",), frozenset({"parametros:aprobar"}), ()
    )
    assert not operacion.permite_aprobar(actor)
    _conceder(monkeypatch)
    assert operacion.permite_aprobar(actor)
