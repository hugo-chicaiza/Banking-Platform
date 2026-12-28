"""Fuga entre entidades, sin base de datos: toda ruta publicada está clasificada.

Una ruta nueva falla aquí hasta que se anote, a mano, en `rutas_inventario.txt`
(`entidad` o `plataforma`) o en `PUBLICAS`, con su motivo. La clase nunca se deduce del
código: este solo comprueba que lo anotado sea cierto. Que los datos no se crucen lo
prueba `scripts/probar_fuga.py`, que necesita SQL Server.
"""

from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.routing import iter_route_contexts

from app.core.database import db
from app.core.security.auth import usuario_actual
from app.core.security.plataforma import require_administrador_plataforma
from app.main import app
from app.modules.atm.session import autenticar_sesion_atm
from app.modules.atm.terminal_auth import require_terminal

_ARCHIVO = Path(__file__).with_name("rutas_inventario.txt")

# Sin sesión a propósito
PUBLICAS = {
    "POST /api/v1/auth/eventos-workos": "WorkOS autentica el cuerpo con su firma y fecha",
    "GET /api/v1/auth/login": "inicia el acceso",
    "GET /api/v1/auth/callback": "vuelta del proveedor de identidad; crea la sesión",
    "POST /api/v1/auth/refresh": "trabaja con la cookie dentro del manejador",
    "POST /api/v1/auth/logout": "cerrar sesión es idempotente, con o sin sesión",
    "GET /api/v1/institucion": "presentación para la pantalla de acceso",
    "GET /smoke-test": "comprobación temporal del despliegue, sin datos de entidad",
}
# Documentación de la API: solo existe fuera de producción
_DOCUMENTACION = {"/api/docs", "/docs/oauth2-redirect", "/api/openapi.json"}
# Cada una fija la entidad de la petición a partir de una credencial verificada
_FIJAN_ENTIDAD = (usuario_actual, autenticar_sesion_atm, require_terminal)


def _llamadas(dependiente: Any) -> Iterator[Callable[..., Any]]:
    """Las dependencias en el orden en que FastAPI las resuelve."""
    for hija in dependiente.dependencies:
        yield from _llamadas(hija)
        yield hija.call


def _rutas(aplicacion: FastAPI) -> Iterator[tuple[str, list[Callable[..., Any]]]]:
    """(«MÉTODO ruta», dependencias) de todo lo publicado, también lo que no es API."""
    for contexto in iter_route_contexts(aplicacion.routes):
        ruta: Any = getattr(contexto, "_effective_route", contexto)
        camino = contexto.path or ruta.path
        if camino in _DOCUMENTACION:
            continue
        dependiente = getattr(ruta, "dependant", None)
        llamadas = list(_llamadas(dependiente)) if dependiente else []
        # Sin métodos: WebSocket o aplicación montada
        for metodo in sorted(contexto.methods or {"*"}):
            yield f"{metodo} {camino}", llamadas


def _inventario() -> dict[str, str]:
    clases: dict[str, str] = {}
    for linea in _ARCHIVO.read_text(encoding="utf-8").splitlines():
        if not linea or linea.startswith("#"):
            continue
        clase, ruta = linea.split(" ", 1)
        assert clase in ("entidad", "plataforma"), linea
        assert ruta not in clases, f"repetida: {ruta}"
        clases[ruta] = clase
    return clases


def revisar_rutas(
    aplicacion: FastAPI, clases: Mapping[str, str], publicas: Mapping[str, str]
) -> list[str]:
    fallos = [f"clasificada dos veces: {r}" for r in clases.keys() & publicas.keys()]
    publicadas = set()
    for ruta, llamadas in _rutas(aplicacion):
        publicadas.add(ruta)
        clase = "publica" if ruta in publicas else clases.get(ruta)
        con_sesion = any(f in llamadas for f in _FIJAN_ENTIDAD)
        de_plataforma = require_administrador_plataforma in llamadas
        if clase is None:
            fallos.append(f"sin clasificar (ver {_ARCHIVO.name}): {ruta}")
            continue
        if clase == "publica":
            if con_sesion:
                fallos.append(f"anotada como pública y exige sesión: {ruta}")
            if not publicas[ruta].strip():
                fallos.append(f"pública sin motivo: {ruta}")
        elif not con_sesion:
            fallos.append(f"sin sesión, terminal ni sesión ATM: {ruta}")
        if de_plataforma != (clase == "plataforma"):
            fallos.append(f"clase de plataforma equivocada: {ruta}")
        # Orden acordado: primero la sesión ATM y después la terminal
        if (
            autenticar_sesion_atm in llamadas
            and require_terminal in llamadas
            and llamadas.index(require_terminal) < llamadas.index(autenticar_sesion_atm)
        ):
            fallos.append(f"la terminal se resuelve antes que la sesión ATM: {ruta}")
        bases = [
            i for i, f in enumerate(llamadas) if f in (db.cooperativa, db.seguridad)
        ]
        fijan = [i for i, f in enumerate(llamadas) if f in _FIJAN_ENTIDAD]
        if bases and fijan and min(bases) < min(fijan):
            fallos.append(f"abre la conexión antes de fijar la entidad: {ruta}")
    sobran = (clases.keys() | publicas.keys()) - publicadas
    fallos += [f"ya no se publica: {r}" for r in sobran]
    return sorted(fallos)


def test_toda_ruta_publicada_esta_clasificada():
    assert revisar_rutas(app, _inventario(), PUBLICAS) == []


def _nada() -> None:
    return None


@pytest.mark.parametrize(
    "clases,publicas,dependencias,esperado",
    [
        ({}, {}, [], "sin clasificar"),
        ({"GET /x": "entidad"}, {}, [], "sin sesión"),
        ({}, {"GET /x": "motivo"}, [usuario_actual], "exige sesión"),
        ({}, {"GET /x": " "}, [], "sin motivo"),
        ({"GET /x": "plataforma"}, {}, [usuario_actual], "de plataforma"),
        (
            {"GET /x": "entidad"},
            {},
            [require_administrador_plataforma],
            "de plataforma",
        ),
        (
            {"GET /x": "entidad"},
            {},
            [require_terminal, autenticar_sesion_atm],
            "antes que la sesión",
        ),
        ({"GET /x": "entidad"}, {}, [db.seguridad, usuario_actual], "antes de fijar"),
        ({"GET /x": "entidad", "GET /y": "entidad"}, {}, [usuario_actual], "ya no"),
    ],
)
def test_el_comprobador_detecta(clases, publicas, dependencias, esperado):
    prueba = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    prueba.add_api_route("/x", _nada, dependencies=[Depends(f) for f in dependencias])
    fallos = revisar_rutas(prueba, clases, publicas)
    assert any(esperado in f for f in fallos), fallos


def test_lo_que_no_es_api_tambien_se_clasifica():
    prueba = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    prueba.mount("/archivos", FastAPI())
    prueba.add_api_websocket_route("/ws", _nada)
    assert len(revisar_rutas(prueba, {}, {})) == 2
