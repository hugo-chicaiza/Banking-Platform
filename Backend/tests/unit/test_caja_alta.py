from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.identidad import Actor
from app.modules.caja import service
from app.modules.caja.router import router
from app.modules.seguridad import funciones
from tests.caja_contexto import BASE, Contexto, crear_contexto

RUTA = f"{BASE}/cajas-fisicas"
ACTOR = Actor("user_admin", "org_1", "Administrador", 7, ("ADMIN",), frozenset(), ())
DATOS = {"idAgencia": "001", "codigoCaja": "  caja-02  "}
FILA = {
    "IdCajaFisica": 31,
    "IdAgencia": "001",
    "CodigoCaja": "CAJA-02",
    "Estado": True,
    "DescripcionEstado": None,
    "LimiteEfectivoCaja": None,
}


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Contexto:
    monkeypatch.setattr(funciones, "efectivos", lambda u: funciones.resolver({}, u))
    ctx = crear_contexto(monkeypatch, router, roles=("ADMIN",))
    ctx.app.dependency_overrides[aprobaciones.actual] = lambda: ACTOR
    ctx.fake("bloquear_agencia", {"estado": "A"}, modulo=service)
    ctx.fake("insertar_caja_fisica", FILA)
    return ctx


def test_alta_registra_agencia_estado_y_traza(ctx: Contexto, monkeypatch) -> None:
    encolar = MagicMock()
    monkeypatch.setattr(service, "encolar", encolar)
    r = ctx.cliente.post(RUTA, json=DATOS, headers={"X-Request-Id": "caja-alta-123"})
    assert r.status_code == 201, r.text
    assert r.headers["X-Request-Id"] == "caja-alta-123"
    assert r.json()["limiteEfectivoCaja"] is None
    assert ctx.llamadas["insertar_caja_fisica"] == [("001", "CAJA-02", True, None)]
    assert encolar.call_args.args[1:5] == ("CAJ_CAJA_CREADA", ACTOR, None, "001")
    assert encolar.call_args.args[5].correlacion == r.headers["X-Request-Id"]
    assert encolar.call_args.kwargs["objetivo"] == "31"


@pytest.mark.parametrize(
    ("datos", "status"),
    [
        ({"codigoCaja": "CAJA-02"}, 400),
        ({"idAgencia": "001"}, 400),
        ({**DATOS, "idAgencia": "AAA"}, 400),
        ({**DATOS, "codigoCaja": "  "}, 400),
        ({**DATOS, "codigoCaja": "A" * 31}, 400),
        ({**DATOS, "estado": "true"}, 400),
        ({**DATOS, "estado": False}, 422),
        ({**DATOS, "estado": False, "descripcionEstado": "  "}, 400),
        ({**DATOS, "limiteEfectivoCaja": "400.00"}, 400),
    ],
)
def test_alta_valida_datos_y_reserva_el_limite_para_e008(
    ctx: Contexto, datos, status
) -> None:
    r = ctx.cliente.post(RUTA, json=datos)
    assert r.status_code == status, r.text
    assert ctx.llamadas["insertar_caja_fisica"] == []


@pytest.mark.parametrize(
    ("agencia", "status", "codigo"),
    [
        (None, 404, "AGENCIA_NO_ENCONTRADA"),
        ({"estado": "I"}, 409, "AGENCIA_INACTIVA"),
    ],
)
def test_alta_exige_agencia_activa(ctx: Contexto, agencia, status, codigo) -> None:
    ctx.fake("bloquear_agencia", agencia, modulo=service)
    r = ctx.cliente.post(RUTA, json=DATOS)
    assert r.status_code == status
    assert r.json()["code"] == codigo
    assert ctx.llamadas["insertar_caja_fisica"] == []


def test_alta_rechaza_codigo_duplicado_en_agencia(ctx: Contexto) -> None:
    ctx.fake(
        "insertar_caja_fisica",
        IntegrityError(None, None, Exception("2627 UQ_CajaFisica_Agencia_Codigo")),
    )
    r = ctx.cliente.post(RUTA, json=DATOS)
    assert r.status_code == 409
    assert r.json()["code"] == "CODIGO_CAJA_DUPLICADO"


def test_alta_rechaza_agencia_fuera_del_alcance_operativo(ctx: Contexto) -> None:
    actor = Actor(
        "user_admin", "org_1", None, 7, ("ADMIN", "CAJERO"), frozenset(), ("001", "002")
    )
    ctx.app.dependency_overrides[aprobaciones.actual] = lambda: actor
    r = ctx.cliente.post(RUTA, json={**DATOS, "idAgencia": "002"})
    assert r.status_code == 404
    assert ctx.llamadas["bloquear_agencia"] == []
    assert ctx.llamadas["insertar_caja_fisica"] == []


@pytest.mark.parametrize("rol", ["CAJERO", "SUPERVISOR"])
def test_alta_solo_admin(ctx: Contexto, rol: str) -> None:
    ctx.como(rol)
    r = ctx.cliente.post(RUTA, json=DATOS)
    assert r.status_code == 403
    assert ctx.llamadas["insertar_caja_fisica"] == []


@pytest.mark.parametrize(
    ("metodo", "sufijo", "datos"),
    [
        ("POST", "", DATOS),
        ("PATCH", "/31/estado", {"activa": False, "motivo": "Reserva"}),
        ("PUT", "/31/limite-efectivo", {"limiteEfectivoCaja": "500.00"}),
    ],
)
@pytest.mark.parametrize("matriz", [True, False])
def test_administracion_exige_matriz_y_funcion(
    ctx, monkeypatch, metodo, sufijo, datos, matriz
):
    if matriz:
        monkeypatch.setattr(
            funciones,
            "efectivos",
            lambda u: funciones.resolver({("agencias.editar", "ADMIN"): False}, u),
        )
    else:
        ctx.como("ADMIN", agencia="002")
    r = ctx.cliente.request(metodo, RUTA + sufijo, json=datos)
    assert r.status_code == 403, r.text
    assert r.json()["code"] == (
        "FUNCION_NO_AUTORIZADA" if matriz else "ACCESO_EXCLUSIVO_MATRIZ"
    )
    assert not ctx.llamadas["insertar_caja_fisica"]
