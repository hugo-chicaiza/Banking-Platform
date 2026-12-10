"""CAJ · El mínimo de apertura en la dotación INICIAL, CAJ-01 y CAJ-04 (sin BD)."""

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest

from app.core.api.errors import problema
from app.modules.caja import dotaciones, limite_efectivo
from app.modules.caja.router import router
from tests.caja_contexto import BASE, JORNADA, Contexto, code, crear_contexto
from tests.unit.test_caj07 import CUERPO, RUTA, SOLICITUD, preparar_confirmacion

INSUFICIENTE = problema(
    409,
    "DOTACION_INICIAL_INSUFICIENTE",
    "La dotación inicial no alcanza el monto mínimo de apertura.",
    monto_requerido="5000.00",
)


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(monkeypatch, router)


def _solicitud(ctx: Contexto, tipo: str) -> Any:
    ctx.fake("id_fecha_contable", 20261104)
    ctx.fake("autorizadores_dotacion", [{"UsuarioID": 2}])
    ctx.fake("obtener_jornada", JORNADA)
    ctx.fake("_boveda", None, dotaciones)
    ctx.fake("_valores", {"1": "10.05"}, dotaciones)
    ctx.fake("exigir_minimo_inicial", INSUFICIENTE, limite_efectivo)
    ctx.conn.execute.return_value.mappings.return_value.first.return_value = None
    ctx.conn.execute.return_value.mappings.return_value.one.return_value = {
        **SOLICITUD,
        "TipoDotacion": tipo,
    }
    return ctx.cliente.post(
        f"{BASE}/jornadas/55/solicitudes-dotacion",
        json={**CUERPO, "tipoDotacion": tipo, "autorizadoPor": 2},
        headers={"Idempotency-Key": f"minimo-{tipo}"},
    )


def test_solicitud_inicial_bajo_el_minimo_se_rechaza_antes_de_registrar(
    ctx: Contexto,
) -> None:
    r = _solicitud(ctx, "INICIAL")
    assert r.status_code == 409, r.text
    assert code(r) == "DOTACION_INICIAL_INSUFICIENTE"
    assert r.json()["montoRequerido"] == "5000.00"
    [(agencia, caja, monto, _fecha)] = ctx.llamadas["exigir_minimo_inicial"]
    assert (agencia, caja, monto) == ("001", JORNADA["IdCajaFisica"], Decimal("100.50"))
    assert not any(
        "INSERT Caja.SolicitudDotacion" in str(c.args[0])
        for c in ctx.conn.execute.call_args_list
    )


def test_la_adicional_no_cuenta_para_el_minimo(ctx: Contexto) -> None:
    r = _solicitud(ctx, "ADICIONAL")
    assert r.status_code == 202, r.text
    assert not ctx.llamadas["exigir_minimo_inicial"]


def test_confirmacion_inicial_bajo_el_minimo_no_abre_la_jornada(
    ctx: Contexto,
) -> None:
    preparar_confirmacion(ctx)
    ctx.fake("exigir_minimo_inicial", INSUFICIENTE, limite_efectivo)
    r = ctx.cliente.post(RUTA)
    assert r.status_code == 409, r.text
    assert code(r) == "DOTACION_INICIAL_INSUFICIENTE"
    assert not ctx.llamadas["preparar_dotacion_inicial"]
    assert not ctx.llamadas["registrar_dotacion"]


def test_confirmacion_inicial_que_alcanza_el_minimo(ctx: Contexto) -> None:
    preparar_confirmacion(ctx)
    ctx.fake("exigir_minimo_inicial", None, limite_efectivo)
    ctx.fake("generar_asiento", 1, dotaciones)
    r = ctx.cliente.post(RUTA)
    assert r.status_code == 201, r.text
    [(agencia, caja, monto, _fecha)] = ctx.llamadas["exigir_minimo_inicial"]
    assert (agencia, caja, monto) == ("001", JORNADA["IdCajaFisica"], Decimal("100.50"))


def test_confirmacion_adicional_y_reintento_no_exigen_el_minimo(
    ctx: Contexto,
) -> None:
    preparar_confirmacion(ctx, {**SOLICITUD, "TipoDotacion": "ADICIONAL"})
    ctx.fake("exigir_minimo_inicial", INSUFICIENTE, limite_efectivo)
    ctx.fake("generar_asiento", 1, dotaciones)
    ctx.fake("calcular_totales", {})
    assert ctx.cliente.post(RUTA).status_code == 201
    # Una INICIAL ya confirmada responde igual aunque después suba el mínimo.
    preparar_confirmacion(
        ctx,
        {**SOLICITUD, "Estado": "CONFIRMADA", "IdDotacionCaja": 801},
    )
    assert ctx.cliente.post(RUTA).status_code == 200
    assert not ctx.llamadas["exigir_minimo_inicial"]


def test_caj01_informa_el_minimo_por_agencia(ctx: Contexto) -> None:
    ctx.como("ADMIN")
    caja = {
        "IdCajaFisica": 4,
        "CodigoCaja": "C04",
        "Estado": True,
        "DescripcionEstado": None,
        "LimiteEfectivoCaja": Decimal(8000),
    }
    ctx.fake(
        "listar_cajas_fisicas",
        [
            {**caja, "IdAgencia": "001"},
            {**caja, "IdCajaFisica": 5, "IdAgencia": "001"},
            {**caja, "IdCajaFisica": 6, "IdAgencia": "002"},
        ],
    )
    ctx.fake(
        "minimo_vigente",
        lambda _c, _f, agencia: Decimal(5000) if agencia == "001" else None,
        limite_efectivo,
    )
    r = ctx.cliente.get(f"{BASE}/cajas-fisicas")
    assert r.status_code == 200, r.text
    assert [c["montoMinimoApertura"] for c in r.json()] == [5000.0, 5000.0, None]
    assert [a[1] for a in ctx.llamadas["minimo_vigente"]] == ["001", "002"]


def test_caj04_informa_el_minimo_de_la_agencia(ctx: Contexto) -> None:
    ctx.fake("jornada_abierta_de_usuario", JORNADA)
    ctx.fake("minimo_vigente", Decimal(5000), limite_efectivo)
    r = ctx.cliente.get(f"{BASE}/jornadas/actual")
    assert r.status_code == 200, r.text
    assert r.json()["montoMinimoApertura"] == 5000.0
    assert ctx.llamadas["minimo_vigente"][0][1] == "001"
