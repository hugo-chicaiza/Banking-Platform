"""Módulos contratados: toda ruta de un módulo no base los comprueba, el rol no basta, y
la consola respeta dependencias y base."""

from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import entidad
from app.core.security import modulos, plataforma
from app.main import app
from app.modules.atm import terminal_auth
from app.modules.atm.terminal_auth import require_terminal
from app.modules.plataforma import service
from app.modules.plataforma.schemas import ModulosEntrada
from tests.sesion import USUARIO, simular_sesion


def _llamadas(dependiente):
    for hija in dependiente.dependencies:
        yield hija.call
        yield from _llamadas(hija)


def test_toda_ruta_de_un_modulo_no_base_lo_comprueba():
    mal, revisadas = [], 0
    for contexto in iter_route_contexts(app.routes):
        ruta = getattr(contexto, "_effective_route", contexto)
        dependiente = getattr(ruta, "dependant", None)
        partes = getattr(dependiente and dependiente.call, "__module__", "").split(".")
        if partes[:2] != ["app", "modules"] or partes[2] == "plataforma":
            continue
        if partes[2] == "verificacion":
            continue  # pública y común: no es un módulo que se contrate
        # La carpeta auth (login y usuarios) es del módulo base "seguridad"
        modulo = modulos.POR_CODIGO["seguridad" if partes[2] == "auth" else partes[2]]
        if modulo.base:
            continue
        if contexto.path == "/api/v1/atm/logout":
            continue  # cerrar una sesión siempre se puede
        revisadas += 1
        llamadas = list(_llamadas(dependiente))
        exigidos = [getattr(f, "modulo", None) for f in llamadas]
        por_terminal = modulo.codigo == "atm" and require_terminal in llamadas
        if modulo.codigo not in exigidos and not por_terminal:
            mal.append(f"{sorted(contexto.methods or [])} {contexto.path}")
    assert revisadas > 100
    assert mal == []


def _vacia() -> dict[str, str]:
    return {}


@pytest.mark.parametrize("contratado,estado", [(set(), 403), ({"caja"}, 200)])
def test_ni_el_admin_de_plataforma_entra_sin_el_modulo(monkeypatch, contratado, estado):
    monkeypatch.setattr(modulos, "_leer", lambda _id: contratado)
    monkeypatch.setattr(plataforma, "_consultar", lambda _id: True)
    prueba = FastAPI()
    router = APIRouter()
    router.add_api_route("/x", _vacia)
    prueba.include_router(
        router, dependencies=[Depends(modulos.require_modulo("caja"))]
    )
    simular_sesion(prueba, USUARIO)
    respuesta = TestClient(prueba).get("/x")
    assert respuesta.status_code == estado


def test_sin_migrar_solo_la_entidad_uno_conserva_todos(monkeypatch):
    monkeypatch.setattr(modulos, "_leer", lambda _id: None)
    assert modulos.de_entidad(1) == tuple(modulos.POR_CODIGO)
    assert "caja" not in modulos.de_entidad(2)


def test_sin_lectura_y_sin_copia_responde_503(monkeypatch):
    def caido(_id):
        raise SQLAlchemyError

    monkeypatch.setattr(modulos, "_leer", caido)
    with pytest.raises(HTTPException) as error:
        modulos.de_entidad(1)
    assert error.value.status_code == 503


def test_cada_entidad_ve_los_suyos(monkeypatch):
    monkeypatch.setattr(modulos, "_leer", lambda i: {"caja"} if i == 2 else set())
    with entidad.en_entidad(entidad.Entidad(2)):
        assert "caja" in modulos.contratados()
    with entidad.en_entidad(entidad.Entidad(1)):
        assert "caja" not in modulos.contratados()


@pytest.fixture
def consola(monkeypatch):
    guardado: list[list[str]] = []
    monkeypatch.setattr(service, "_transaccion", lambda: nullcontext(None))
    monkeypatch.setattr(service, "_existente", lambda *_a, **_k: {})
    monkeypatch.setattr(service, "registrar_en_transaccion", lambda *_a: None)
    monkeypatch.setattr(service.repository, "modulos_contratados", lambda *_: set())
    monkeypatch.setattr(
        service.repository,
        "reemplazar_modulos",
        lambda _c, _i, nuevos: guardado.append(nuevos),
    )
    return guardado


@pytest.mark.parametrize(
    "pedidos,codigo",
    [(["nada"], "MODULO_DESCONOCIDO"), (["cuentas"], "DEPENDENCIA_DE_MODULO")],
)
def test_guardar_rechaza(consola, pedidos, codigo):
    with pytest.raises(HTTPException) as error:
        service.guardar_modulos(1, ModulosEntrada(modulos=pedidos), {})
    assert error.value.status_code == 422
    assert cast(dict, error.value.detail)["code"] == codigo
    assert consola == []


def test_guardar_incluye_los_base_y_solo_persiste_los_demas(consola):
    pedidos = ModulosEntrada(modulos=["clientes", "seguridad"])
    respuesta = service.guardar_modulos(1, pedidos, {"usuario": 1, "ip": None})
    assert consola == [["clientes"]]
    base = [m.codigo for m in modulos.CATALOGO if m.base]
    assert respuesta.modulos == [*base, "clientes"]


@pytest.mark.parametrize(
    "contratado,registro_caido,estado",
    [(set(), False, 403), ({"atm"}, True, 503)],
)
def test_la_terminal_exige_el_modulo(monkeypatch, contratado, registro_caido, estado):
    def caido():
        raise entidad.RegistroNoDisponible

    monkeypatch.setattr(modulos, "_leer", lambda _id: contratado)
    monkeypatch.setattr(terminal_auth, "autenticar_credencial", lambda _v: None)
    if registro_caido:
        monkeypatch.setattr(entidad, "entidades_activas", caido)
    peticion = SimpleNamespace(
        scope={"scheme": "https", "headers": [(b"x-atm-credential", b"a.b")]}
    )
    with pytest.raises(HTTPException) as error:
        require_terminal(cast(Any, peticion), None)
    assert error.value.status_code == estado
