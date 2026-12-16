"""E7-12 · GET /caja/agencias/{idAgencia}/fin-de-dia (pruebas sin BD)."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.modules.aprobaciones import router as router_aprobaciones
from app.modules.caja import fin_de_dia
from app.modules.caja.router import router
from tests.caja_contexto import Contexto, code, crear_contexto

RUTA = "/api/v1/caja/agencias/001/fin-de-dia"
HOY = date(2026, 12, 8)


def jornada(id_: int = 10, **cambios: Any) -> dict[str, Any]:
    return {
        "IdJornadaCaja": id_,
        "Estado": "CERRADA",
        "SaldoFinalFisico": Decimal("100.00"),
        "DiferenciaDinero": Decimal("0.00"),
        "IdAutorizadoPor": None,
        "Devuelto": Decimal("100.00"),
        "DevolucionesPendientes": 0,
        **cambios,
    }


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Contexto:
    c = crear_contexto(monkeypatch, router, fin_de_dia, roles=("SUPERVISOR",))
    c.usuario = replace(c.usuario, id_organizacion="org_1")
    monkeypatch.setattr(fin_de_dia, "resolver_id_fecha_contable", lambda *_: 1)
    monkeypatch.setattr(
        fin_de_dia.contabilidad, "obtener_por_id", lambda *_: {"fecha": HOY}
    )
    monkeypatch.setattr(
        fin_de_dia.cierre,
        "dia_por_fecha",
        lambda _c, f: {"id_fecha_contable": 1, "fecha": f, "estado_cierre": None},
    )
    c.fake("jornadas", [])
    c.fake("bovedas_descuadradas", [])
    c.fake("solicitudes_efectivo", [])
    c.fake("aprobaciones", [])
    return c


def consultar(ctx: Contexto, **params: Any) -> dict[str, Any]:
    r = ctx.cliente.get(RUTA, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def punto(datos: dict[str, Any], codigo: str) -> dict[str, Any]:
    return next(p for p in datos["puntos"] if p["codigo"] == codigo)


def test_agencia_lista(ctx: Contexto) -> None:
    ctx.fake("jornadas", [jornada()])
    datos = consultar(ctx)
    assert datos["listo"] is True
    assert datos["diaCerrado"] is False
    assert datos["fecha"] == "2026-12-08"
    assert [p["estado"] for p in datos["puntos"]] == ["OK"] * 5
    assert ctx.llamadas["jornadas"] == [("001", HOY)]


def test_jornada_abierta_en_rojo_con_enlace(ctx: Contexto) -> None:
    ctx.fake(
        "jornadas",
        [jornada(10), jornada(11, Estado="ABIERTA", SaldoFinalFisico=None)],
    )
    datos = consultar(ctx)
    assert datos["listo"] is False
    p = punto(datos, "JORNADAS_CERRADAS")
    assert (p["estado"], p["cantidad"]) == ("FALLIDO", 1)
    assert p["pendientes"] == [
        {"tipo": "JORNADA", "id": 11, "enlace": "/api/v1/caja/jornadas/11"}
    ]


@pytest.mark.parametrize(
    ("cambios", "codigo", "estado"),
    [
        ({"SaldoFinalFisico": None}, "CONTEOS_AUTORIZADOS", "FALLIDO"),
        ({"DiferenciaDinero": Decimal(-1)}, "CONTEOS_AUTORIZADOS", "FALLIDO"),
        (
            {"DiferenciaDinero": Decimal(-1), "IdAutorizadoPor": 9},
            "CONTEOS_AUTORIZADOS",
            "OK",
        ),
        ({"Devuelto": Decimal("99.99")}, "EFECTIVO_DEVUELTO", "FALLIDO"),
        ({"Devuelto": Decimal("100.01")}, "EFECTIVO_DEVUELTO", "FALLIDO"),
        # Mismo importe con otra escala: se compara por valor
        ({"Devuelto": Decimal(100)}, "EFECTIVO_DEVUELTO", "OK"),
        ({"DevolucionesPendientes": 1}, "EFECTIVO_DEVUELTO", "FALLIDO"),
    ],
)
def test_conteo_y_efectivo(
    ctx: Contexto, cambios: dict[str, Any], codigo: str, estado: str
) -> None:
    ctx.fake("jornadas", [jornada(**cambios)])
    assert punto(consultar(ctx), codigo)["estado"] == estado


def test_boveda_descuadrada(ctx: Contexto) -> None:
    ctx.fake("bovedas_descuadradas", [{"Id": 3}])
    p = punto(consultar(ctx), "BOVEDA_CUADRADA")
    assert p["estado"] == "FALLIDO"
    assert p["pendientes"][0]["enlace"] == "/api/v1/boveda/bovedas/3"


def test_solicitudes_pendientes_con_enlaces_existentes(ctx: Contexto) -> None:
    ctx.fake(
        "solicitudes_efectivo",
        [
            {"Tipo": "SOLICITUD_DOTACION", "Id": 4, "IdJornada": 11},
            {"Tipo": "SOLICITUD_BOVEDA", "Id": 5, "IdJornada": None},
        ],
    )
    ctx.fake("aprobaciones", [{"Tipo": "SOLICITUD_APROBACION", "Id": 6}])
    p = punto(consultar(ctx), "SOLICITUDES_RESUELTAS")
    assert p["cantidad"] == 3
    assert [x["enlace"] for x in p["pendientes"]] == [
        "/api/v1/caja/jornadas/11/solicitudes-dotacion",
        "/api/v1/boveda/solicitudes-movimiento/5",
        "/api/v1/aprobaciones/6",
    ]
    assert ctx.llamadas["aprobaciones"] == [("001", HOY)]


def test_los_enlaces_apuntan_a_rutas_de_la_api() -> None:
    import re

    from app.main import app

    rutas = [
        re.sub(r"\{\w+\}", "7", r)
        for r, m in app.openapi()["paths"].items()
        if "get" in m
    ]
    for construir in fin_de_dia._RUTAS.values():
        assert construir(7) in rutas


def test_limite_de_pendientes_conserva_el_total(ctx: Contexto) -> None:
    ctx.fake("jornadas", [jornada(i, Estado="ABIERTA") for i in range(1, 61)])
    p = punto(consultar(ctx), "JORNADAS_CERRADAS")
    assert p["cantidad"] == 60
    assert len(p["pendientes"]) == 50


def test_sin_organizacion_no_da_un_falso_verde(ctx: Contexto) -> None:
    ctx.usuario = replace(ctx.usuario, id_organizacion=None)
    p = punto(consultar(ctx), "SOLICITUDES_RESUELTAS")
    assert (p["estado"], p["cantidad"]) == ("NO_DISPONIBLE", None)


def test_si_falla_seguridad_no_responde_listo(ctx: Contexto) -> None:
    ctx.fake("aprobaciones", RuntimeError("SeguridadDB"))
    cliente = TestClient(ctx.app, raise_server_exceptions=False)
    assert cliente.get(RUTA).status_code >= 500


def test_aprobaciones_compara_en_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    seguridad = MagicMock()
    seg = seguridad.connect.return_value.__enter__.return_value
    seg.execute.return_value.mappings.return_value = []
    monkeypatch.setattr(
        router_aprobaciones, "servicio", lambda: SimpleNamespace(seguridad=seguridad)
    )
    assert fin_de_dia.aprobaciones("org_1", "001", HOY) == []
    assert seg.execute.call_args.args[1]["hasta"] == datetime(2026, 12, 9, 5)


@pytest.mark.parametrize("rol", ["CONTADOR", "AUDITOR"])
def test_roles_de_consulta(ctx: Contexto, rol: str) -> None:
    ctx.usuario = replace(ctx.usuario, roles=(rol,))
    consultar(ctx)


def test_cajero_403(ctx: Contexto) -> None:
    ctx.como("CAJERO")
    assert ctx.cliente.get(RUTA).status_code == 403


def test_otra_agencia_403(ctx: Contexto) -> None:
    r = ctx.cliente.get(RUTA.replace("001", "002"))
    assert (r.status_code, code(r)) == (403, "SIN_ACCESO_AGENCIA")


def test_fecha_futura_400(ctx: Contexto) -> None:
    r = ctx.cliente.get(RUTA, params={"fecha": "2026-12-09"})
    assert (r.status_code, code(r)) == (400, "FECHA_FUTURA")


def test_fecha_fuera_del_calendario_404(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fin_de_dia.cierre, "dia_por_fecha", lambda *_: None)
    r = ctx.cliente.get(RUTA, params={"fecha": "2020-01-01"})
    assert (r.status_code, code(r)) == (404, "FECHA_NO_ENCONTRADA")


@pytest.mark.parametrize(
    "ruta",
    [RUTA + "?dia=1", RUTA + "?fecha=x", RUTA.replace("001", "1")],
)
def test_parametros_400(ctx: Contexto, ruta: str) -> None:
    assert ctx.cliente.get(ruta).status_code == 400


def test_retirada_interbancaria_conserva_liquidacion_atm():
    from app.core.tareas.registro import codigos
    from app.main import app
    from app.modules.aprobaciones.manejadores import registro_inicial
    from app.modules.atm.redes import OPERACION_LIQUIDACION
    from app.modules.interbancarias.aprobaciones import (
        OPERACION_RECEPCION,
        OPERACION_TRANSITO,
        OPERACIONES,
    )

    rutas = app.openapi()["paths"]
    assert not any(ruta.startswith("/api/v1/interbancarias") for ruta in rutas)
    assert any(
        ruta.startswith("/api/v1/atm") and "liquidacion" in ruta for ruta in rutas
    )
    assert not any(codigo.startswith("TIB_") for codigo in codigos())
    registro = registro_inicial()
    for operacion in (*OPERACIONES, OPERACION_RECEPCION, OPERACION_TRANSITO):
        assert registro.buscar(operacion.codigo, operacion.tipo_objetivo) is None
    assert registro.buscar(
        OPERACION_LIQUIDACION.codigo, OPERACION_LIQUIDACION.tipo_objetivo
    )
