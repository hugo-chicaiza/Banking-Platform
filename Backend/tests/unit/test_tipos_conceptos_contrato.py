"""Contrato de E2-04 (#373): tipos de asiento y conceptos contables.

Aquí van el OpenAPI, los roles, la validación de la entrada (400) y los criterios 2 y 3
del issue: los tipos no se crean y los conceptos no se eliminan. El servicio se simula
(la conexión es un Mock); sus reglas se prueban en test_tipos_conceptos_servicio.py.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.core.database.db import cooperativa
from app.core.security import plataforma
from app.main import app
from app.modules.contabilidad import tipos_conceptos
from tests.sesion import simular_sesion, usuario_con_roles

_BASE = "/api/v1/contabilidad"
_TIPOS = f"{_BASE}/tipos-asiento"
_TIPO = f"{_TIPOS}/{{idTipoAsiento}}"
_CONCEPTOS = f"{_BASE}/conceptos"
_CONCEPTO = f"{_CONCEPTOS}/{{idConceptoContable}}"
_CONTRATO = Path(__file__).resolve().parents[2] / "contract" / "contabilidad.json"

_LECTURA = ("CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR")
_EDICION = ("CONTADOR", "ADMIN", "SUPERVISOR")

# (método, url concreta, cuerpo válido, roles)
_OPERACIONES = [
    ("GET", _TIPOS, None, _LECTURA),
    ("PATCH", f"{_TIPOS}/7", {"nombre": "Depósito en ventanilla"}, _EDICION),
    ("GET", _CONCEPTOS, None, _LECTURA),
    ("POST", _CONCEPTOS, {"codigo": "AJUSTE_FX", "detalle": "Ajuste"}, _EDICION),
    ("PATCH", f"{_CONCEPTOS}/3", {"estado": "Inactivo"}, _EDICION),
]


_TIPO_RESPUESTA = {
    "id_tipo_asiento": 7,
    "codigo": "CAJA_DEPOSITO",
    "nombre": "Depósito en ventanilla",
    "descripcion": "Depósito",
    "es_manual": False,
    "origen": "AUTOMATICO",
    "modulo": "Caja",
    "requiere_aprobacion": False,
    "tiene_plantilla_vigente": True,
    "estado": "Activo",
}
_CONCEPTO_RESPUESTA = {
    "id_concepto_contable": 3,
    "codigo": "AJUSTE_FX",
    "detalle": "Ajuste",
    "estado": "Activo",
    "tiene_asientos": False,
}
_EXITO = {"GET": 200, "PATCH": 200, "POST": 201}


@pytest.fixture(autouse=True)
def _administrador_de_plataforma(monkeypatch: pytest.MonkeyPatch) -> None:
    """Varios catálogos de estas pruebas son comunes: los escribe plataforma."""
    monkeypatch.setattr(plataforma, "_consultar", lambda _id: True)


@pytest.fixture
def conn():
    return MagicMock()


@pytest.fixture
def servicio(monkeypatch):
    """Simula el servicio y anota cada llamada (nombre de la función)."""
    llamadas: list[str] = []

    def simular(nombre: str, respuesta: object) -> None:
        def falso(*_args: object) -> object:
            llamadas.append(nombre)
            return respuesta

        monkeypatch.setattr(tipos_conceptos, nombre, falso)

    simular("listar_tipos", [_TIPO_RESPUESTA])
    simular("editar_tipo", _TIPO_RESPUESTA)
    simular("listar_conceptos", [_CONCEPTO_RESPUESTA])
    simular("crear_concepto", _CONCEPTO_RESPUESTA)
    simular("editar_concepto", _CONCEPTO_RESPUESTA)
    return llamadas


@pytest.fixture
def client(conn):
    app.dependency_overrides[cooperativa] = lambda: conn
    simular_sesion(app, usuario_con_roles("CONTADOR"))
    yield TestClient(app)
    app.dependency_overrides.clear()


def _como(rol: str) -> None:
    simular_sesion(app, usuario_con_roles(rol))


# ---------------------------------------------------------------------------
# OpenAPI
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ruta", "metodo", "operation_id", "exito", "roles"),
    [
        (_TIPOS, "get", "E204TiposAsiento", "200", _LECTURA),
        (_TIPO, "patch", "E204EditarTipoAsiento", "200", _EDICION),
        (_CONCEPTOS, "get", "E204Conceptos", "200", _LECTURA),
        (_CONCEPTOS, "post", "E204CrearConcepto", "201", _EDICION),
        (_CONCEPTO, "patch", "E204EditarConcepto", "200", _EDICION),
    ],
)
def test_openapi_publica_la_operacion(ruta, metodo, operation_id, exito, roles):
    op = app.openapi()["paths"][ruta][metodo]

    assert op["operationId"] == operation_id
    assert exito in op["responses"]
    assert set(op["x-roles"]) == set(roles)
    # Con la lógica de E2-04 ya no responde 501 OPERACION_NO_HABILITADA
    assert "501" not in op["responses"]


def test_los_tipos_no_se_crean_ni_se_eliminan():
    """Criterio 2: no hay ninguna forma de crear un tipo desde la API."""
    paths = app.openapi()["paths"]

    assert set(paths[_TIPOS]) == {"get"}
    assert set(paths[_TIPO]) == {"patch"}
    editable = app.openapi()["components"]["schemas"]["TipoAsientoEditar"]
    assert set(editable["properties"]) == {
        "nombre",
        "descripcion",
        "estado",
        "requiereAprobacion",
    }
    assert editable["additionalProperties"] is False


def test_los_conceptos_no_se_eliminan():
    """Criterio 3: sin DELETE; el concepto se desactiva con estado Inactivo."""
    paths = app.openapi()["paths"]

    assert set(paths[_CONCEPTOS]) == {"get", "post"}
    assert set(paths[_CONCEPTO]) == {"patch"}
    estado = app.openapi()["components"]["schemas"]["ConceptoContableEditar"]
    assert "estado" in estado["properties"]


def test_reglas_documentadas_en_el_contrato():
    paths = app.openapi()["paths"]

    conflicto = paths[_TIPO]["patch"]["responses"]["409"]["description"]
    assert "TIPO_ASIENTO_CON_PLANTILLA_VIGENTE" in conflicto
    assert "TIPO_ASIENTO_PROTEGIDO" in conflicto
    assert (
        "APROBACION_SOLO_MANUAL"
        in (paths[_TIPO]["patch"]["responses"]["422"]["description"])
    )
    assert (
        "CONCEPTO_DUPLICADO"
        in (paths[_CONCEPTOS]["post"]["responses"]["409"]["description"])
    )


def test_el_tipo_publica_modulo_y_aprobacion():
    tipo = app.openapi()["components"]["schemas"]["TipoAsiento"]

    assert {"modulo", "requiereAprobacion", "tienePlantillaVigente", "esManual"} <= set(
        tipo["properties"]
    )


def test_contract_json_tiene_las_rutas_del_codigo():
    contrato = json.loads(_CONTRATO.read_text(encoding="utf-8"))
    codigo = app.openapi()

    for ruta in (_TIPOS, _TIPO, _CONCEPTOS, _CONCEPTO):
        assert contrato["paths"][ruta] == codigo["paths"][ruta]
    for esquema in (
        "TipoAsiento",
        "TipoAsientoEditar",
        "ConceptoContable",
        "ConceptoContableCrear",
        "ConceptoContableEditar",
    ):
        assert (
            contrato["components"]["schemas"][esquema]
            == codigo["components"]["schemas"][esquema]
        )


def test_textos_de_requiere_aprobacion_y_estado_del_concepto():
    esquemas = app.openapi()["components"]["schemas"]
    aprobacion = esquemas["TipoAsientoEditar"]["properties"]["requiereAprobacion"]
    tipo = esquemas["TipoAsiento"]["properties"]["requiereAprobacion"]

    assert aprobacion["description"] == (
        "true solo se acepta en tipos manuales; false se acepta siempre."
    )
    assert "el flujo sin aprobación va en otro issue" in tipo["description"]
    for esquema in ("ConceptoContable", "ConceptoContableEditar"):
        assert esquemas[esquema]["properties"]["estado"]["description"] == (
            "Inactivo impide crear plantillas nuevas con el concepto; no afecta las "
            "existentes ni los asientos automáticos."
        )


# ---------------------------------------------------------------------------
# Cada ruta llama a su función del servicio
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("metodo", "url", "cuerpo", "funcion", "respuesta"),
    [
        ("GET", _TIPOS, None, "listar_tipos", [_TIPO_RESPUESTA]),
        (
            "PATCH",
            f"{_TIPOS}/7",
            {"nombre": "Depósito"},
            "editar_tipo",
            _TIPO_RESPUESTA,
        ),
        ("GET", _CONCEPTOS, None, "listar_conceptos", [_CONCEPTO_RESPUESTA]),
        (
            "POST",
            _CONCEPTOS,
            {"codigo": "AJUSTE_FX", "detalle": "Ajuste"},
            "crear_concepto",
            _CONCEPTO_RESPUESTA,
        ),
        (
            "PATCH",
            f"{_CONCEPTOS}/3",
            {"estado": "Inactivo"},
            "editar_concepto",
            _CONCEPTO_RESPUESTA,
        ),
    ],
)
def test_la_ruta_llama_al_servicio(
    client, servicio, metodo, url, cuerpo, funcion, respuesta
):
    r = client.request(metodo, url, json=cuerpo)

    assert r.status_code == _EXITO[metodo]
    assert servicio == [funcion]
    cuerpo_respuesta = r.json()
    primero = (
        cuerpo_respuesta[0] if isinstance(cuerpo_respuesta, list) else cuerpo_respuesta
    )
    clave = "idTipoAsiento" if "tipos" in url else "idConceptoContable"
    assert clave in primero


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("metodo", "url", "cuerpo", "roles"), _OPERACIONES)
@pytest.mark.parametrize(
    "rol", ["CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR", "CAJERO"]
)
def test_roles(client, conn, servicio, metodo, url, cuerpo, roles, rol):
    _como(rol)

    r = client.request(metodo, url, json=cuerpo)

    if rol in roles:
        assert r.status_code == _EXITO[metodo]
        assert len(servicio) == 1
    else:
        assert r.status_code == 403
        assert servicio == []
    assert not conn.mock_calls


# ---------------------------------------------------------------------------
# Validación de la entrada: 400 antes del 501
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cuerpo",
    [
        {},
        {"nombre": None},
        {"codigo": "CAJA_DEPOSITO"},
        {"esManual": True},
        {"modulo": "Caja"},
        {"estado": "A"},
        {"nombre": ""},
        {"nombre": "x" * 81},
        {"descripcion": "x" * 251},
        {"requiereAprobacion": "true"},
    ],
)
def test_editar_tipo_rechaza_cuerpos_invalidos(client, conn, cuerpo):
    r = client.patch(f"{_TIPOS}/7", json=cuerpo)

    assert r.status_code == 400
    assert r.json()["code"] == "DATOS_INVALIDOS"
    assert not conn.mock_calls


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"codigo": "ajuste", "detalle": "Ajuste"},
        {"codigo": "1AJUSTE", "detalle": "Ajuste"},
        {"codigo": "A" * 31, "detalle": "Ajuste"},
        {"codigo": "AJUSTE"},
        {"codigo": "AJUSTE", "detalle": "x" * 201},
        {"codigo": "AJUSTE", "detalle": "Ajuste", "estado": "Activo"},
    ],
)
def test_crear_concepto_rechaza_cuerpos_invalidos(client, conn, cuerpo):
    r = client.post(_CONCEPTOS, json=cuerpo)

    assert r.status_code == 400
    assert not conn.mock_calls


@pytest.mark.parametrize(
    "cuerpo",
    [{}, {"estado": None}, {"codigo": "OTRO"}, {"estado": "Eliminado"}],
)
def test_editar_concepto_rechaza_cuerpos_invalidos(client, conn, cuerpo):
    r = client.patch(f"{_CONCEPTOS}/3", json=cuerpo)

    assert r.status_code == 400
    assert not conn.mock_calls


@pytest.mark.parametrize(
    ("metodo", "url"),
    [
        ("PATCH", f"{_TIPOS}/0"),
        ("PATCH", f"{_TIPOS}/2147483648"),
        ("PATCH", f"{_CONCEPTOS}/0"),
        ("GET", f"{_TIPOS}?estado=Activo"),
    ],
)
def test_parametros_invalidos(client, conn, metodo, url):
    r = client.request(metodo, url, json={"estado": "Activo"})

    assert r.status_code == 400
    assert not conn.mock_calls
