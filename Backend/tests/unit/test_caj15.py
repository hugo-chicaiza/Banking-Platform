"""CAJ-15 · POST /api/v1/caja/jornadas/{idJornada}/devoluciones (pruebas sin BD)."""

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest

from app.modules.caja import service
from app.modules.caja.router import router
from app.modules.caja.schemas import DevolucionRequest
from tests.caja_contexto import (
    BASE,
    ID_CAJERO,
    ID_SUPERVISOR,
    JORNADA,
    TOTALES,
    Contexto,
    code,
    crear_contexto,
    cuadre,
    error_bd,
)
from tests.d10_apagadas import banderas  # noqa: F401  (D10: también con banderas apagadas)

pytestmark = pytest.mark.usefixtures("banderas")


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(monkeypatch, router)


CUERPO_DEVOLUCION = {
    "idCuadreCaja": 70,
    "idBovedaDestino": 2,
    "autorizadoPor": ID_SUPERVISOR,
    "desglose": [{"idDenominacion": 1, "cantidad": 15}],
}


CAB = {"Idempotency-Key": f"devolucion-{ID_SUPERVISOR}"}


def preparar_solicitud(
    ctx: Contexto, cuerpo: dict[str, Any], resultado: str | None = None
):
    datos = DevolucionRequest.model_validate(cuerpo)
    ctx.fake(
        "obtener_solicitud_devolucion",
        {
            "SolicitadoPor": ID_CAJERO,
            "AutorizadoPor": ID_SUPERVISOR,
            "Datos": service._datos_devolucion(datos, ID_SUPERVISOR),
            "Cancelada": False,
            "Resultado": resultado,
            "Monto": Decimal(150),
            "Clave": CAB["Idempotency-Key"],
        },
    )


def preparar_devolucion(ctx: Contexto) -> None:
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    ctx.fake("obtener_jornada", JORNADA)
    ctx.fake("autorizadores_dotacion", [{"UsuarioID": ID_SUPERVISOR}])
    ctx.fake("valores_denominaciones", {1: Decimal(10)})
    ctx.fake("completar_solicitud_devolucion")
    preparar_solicitud(ctx, CUERPO_DEVOLUCION)
    ctx.fake("calcular_totales", TOTALES)
    ctx.fake("vincular_asiento_devolucion")
    ctx.fake(
        "obtener_cuadre_de_jornada",
        cuadre(SaldoFinalFisico=Decimal("150.00"), DiferenciaDinero=Decimal(0)),
    )
    ctx.fake(
        "registrar_devolucion",
        {"IdDevolucionCaja": 33, "IdMovimientoBoveda": 9100, "SuperaLimiteMaximo": 0},
    )
    ctx.fake(
        "obtener_devolucion",
        {
            "IdDevolucionCaja": 33,
            "IdJornadaCaja": 55,
            "IdCuadreCaja": 70,
            "IdBovedaDestino": 2,
            "Monto": Decimal("150.00"),
            "IdMovimientoBoveda": 9100,
            "Estado": "REGISTRADA",
            "IdFechaContable": 5,
        },
    )


def test_caj15_devuelve_a_boveda(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    operaciones = []
    monkeypatch.setattr(
        service,
        "generar_asiento",
        lambda conn, operacion: operaciones.append(operacion) or 701,
    )
    preparar_devolucion(ctx)
    ctx.fake("vincular_asiento", None, service)
    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/devoluciones", json=CUERPO_DEVOLUCION, headers=CAB
    )
    assert r.status_code == 201, r.text
    assert [o.codigo_plantilla for o in operaciones] == ["DEV_CAJA"]
    assert operaciones[0].clave_evento == "DEVOLUCION_CAJA:33"
    assert ctx.llamadas["vincular_asiento"] == [(9100, 701)]
    assert ctx.llamadas["vincular_asiento_devolucion"] == [(33, 701)]
    assert r.json()["idDevolucionCaja"] == 33
    assert r.json()["idAsientoContable"] == 701
    assert r.json()["superaLimiteMaximo"] is False
    assert ctx.llamadas["registrar_devolucion"][0][:4] == (55, 70, 2, ID_SUPERVISOR)


@pytest.mark.parametrize(
    ("cambio", "fake", "status", "codigo"),
    [
        ({"idCuadreCaja": 71}, None, 422, "CUADRE_NO_CORRESPONDE"),
        ({"autorizadoPor": ID_CAJERO}, None, 409, "DOBLE_CUSTODIA_VIOLADA"),
        ({}, ("obtener_cuadre_de_jornada", None), 409, "CUADRE_NO_GENERADO"),
        ({}, ("registrar_devolucion", error_bd(51111)), 409, "DB_51111"),
        ({}, ("registrar_devolucion", error_bd(51112)), 422, "DB_51112"),
    ],
)
def test_caj15_reglas(
    ctx: Contexto, cambio: dict[str, Any], fake: Any, status: int, codigo: str
) -> None:
    preparar_devolucion(ctx)
    if fake:
        ctx.fake(*fake)
    preparar_solicitud(ctx, {**CUERPO_DEVOLUCION, **cambio})
    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/devoluciones",
        json={**CUERPO_DEVOLUCION, **cambio},
        headers=CAB,
    )
    assert r.status_code == status
    assert code(r) == codigo


def test_caj15_parcial_confirmada_y_reintento(ctx: Contexto) -> None:
    preparar_devolucion(ctx)
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    ctx.fake("vincular_asiento", None, service)
    ctx.fake("generar_asiento", 701, service)
    fila = {
        "IdDevolucionCaja": 33,
        "IdJornadaCaja": 55,
        "IdCuadreCaja": None,
        "IdBovedaDestino": 2,
        "Monto": Decimal(150),
        "IdMovimientoBoveda": 9100,
        "IdFechaContable": 5,
        "IdAsientoContable": 701,
    }
    ctx.fake("obtener_devolucion", fila)
    cuerpo = {
        k: v
        for k, v in CUERPO_DEVOLUCION.items()
        if k not in ("idCuadreCaja", "autorizadoPor")
    }
    url = f"{BASE}/jornadas/55/devoluciones"
    headers = {"Idempotency-Key": "parcial-55-1"}
    preparar_solicitud(ctx, cuerpo)
    primera = ctx.cliente.post(url, json=cuerpo, headers=headers)
    assert primera.status_code == 201, primera.text
    assert primera.json()["idCuadreCaja"] is None
    assert ctx.llamadas["registrar_devolucion"][0][-2] == headers["Idempotency-Key"]
    preparar_solicitud(ctx, cuerpo, primera.text)
    segunda = ctx.cliente.post(url, json=cuerpo, headers=headers)
    assert segunda.json() == primera.json()
    assert len(ctx.llamadas["generar_asiento"]) == 1
    assert len(ctx.eventos) == 1


@pytest.mark.parametrize(
    ("actor", "rol", "agencia", "custodios", "codigo"),
    [
        (ID_CAJERO, "CAJERO", "001", [], 403),
        (ID_SUPERVISOR + 1, "SUPERVISOR", "001", [], 403),
        (ID_SUPERVISOR, "SUPERVISOR", "002", [], 404),
        (ID_SUPERVISOR, "SUPERVISOR", "001", [], 403),
    ],
)
def test_caj15_rechaza_confirmacion_sin_custodio_valido(
    ctx, actor, rol, agencia, custodios, codigo
):
    preparar_devolucion(ctx)
    ctx.como(rol, id_interno=actor, agencia=agencia)
    ctx.fake("autorizadores_dotacion", custodios)
    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/devoluciones", json=CUERPO_DEVOLUCION, headers=CAB
    )
    assert r.status_code == codigo
    assert not ctx.llamadas["registrar_devolucion"]


def test_caj15_admin_asignado_confirma_y_lista(ctx, monkeypatch):
    """El autorizador elegido puede ser ADMIN: lista y confirma la devolución asignada."""
    monkeypatch.setattr(service, "generar_asiento", lambda conn, operacion: 701)
    preparar_devolucion(ctx)
    ctx.fake("vincular_asiento", None, service)
    ctx.como("ADMIN", id_interno=ID_SUPERVISOR)
    ctx.fake("solicitudes_devolucion", [])
    assert (
        ctx.cliente.get(f"{BASE}/jornadas/55/solicitudes-devolucion").status_code == 200
    )
    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/devoluciones", json=CUERPO_DEVOLUCION, headers=CAB
    )
    assert r.status_code == 201, r.text
    assert ctx.llamadas["registrar_devolucion"]


def test_caj15_rechaza_cuerpo_distinto_y_solicitud_inexistente(ctx):
    preparar_devolucion(ctx)
    url = f"{BASE}/jornadas/55/devoluciones"
    r = ctx.cliente.post(
        url, headers=CAB, json={**CUERPO_DEVOLUCION, "idBovedaDestino": 3}
    )
    assert code(r) == "SOLICITUD_DEVOLUCION_NO_COINCIDE"
    ctx.fake("obtener_solicitud_devolucion", None)
    r = ctx.cliente.post(url, headers=CAB, json=CUERPO_DEVOLUCION)
    assert code(r) == "SOLICITUD_DEVOLUCION_REQUERIDA"
    assert not ctx.llamadas["registrar_devolucion"]


def test_nadie_confirma_su_propia_devolucion(ctx: Contexto) -> None:
    preparar_devolucion(ctx)
    ctx.como("SUPERVISOR", id_interno=ID_CAJERO)
    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/devoluciones", json=CUERPO_DEVOLUCION, headers=CAB
    )
    assert code(r) == "DOBLE_CUSTODIA_VIOLADA"
    assert not ctx.llamadas["registrar_devolucion"]
