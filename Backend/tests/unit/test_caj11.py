"""CAJ-11 · POST /api/v1/caja/jornadas/{idJornada}/retiros (pruebas sin BD)."""

from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import Mock

import pytest

from app.modules.caja import service
from app.modules.caja.router import router
from app.modules.cuentas import repository as cuentas_repo
from app.modules.transacciones import repository as trx_repo
from tests.caja_contexto import (
    BASE,
    ID_SUPERVISOR,
    TOTALES,
    Contexto,
    code,
    crear_contexto,
)
from tests.caja_ventanilla import (
    DependenciasFalsas,
    preparar_ventanilla,
)


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(monkeypatch, router)


CUERPO_RETIRO = {
    "idCuenta": 501,
    "monto": 100.0,
    "registroUnico": "R1B2C3D4E5F6",
    "desglose": [{"idDenominacion": 1, "cantidad": 2}],
}


def preparar_retiro(ctx: Contexto, codigo: str = "00") -> DependenciasFalsas:
    deps = preparar_ventanilla(ctx, "Retiro")
    ctx.fake(
        "autorizar_operacion",
        {"CodigoRespuesta": codigo, "Mensaje": "Aprobada", "Comision": Decimal("0.50")},
        trx_repo,
    )
    ctx.fake("calcular_totales", TOTALES)  # esperado en caja: 150.00
    return deps


def test_caj11_retiro_completo(ctx: Contexto) -> None:
    deps = preparar_retiro(ctx)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/retiros", json=CUERPO_RETIRO)
    assert r.status_code == 201, r.text
    assert r.json()["denominaciones"] == [{"idDenominacion": 1, "cantidad": 2}]
    assert ctx.llamadas["autorizar_operacion"] == [(501, 4, "Retiro", Decimal("100.0"))]
    assert ctx.llamadas["aplicar_movimiento_cuenta"][0][2] == "D"
    assert deps.comisiones == [(5001, Decimal("0.50"))]
    assert ctx.llamadas["id_tipo_movimiento_caja"] == [("RET_E", "E")]


def test_retiro_comparte_instante_con_autorizacion_y_calendario(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    preparar_retiro(ctx)
    instante = datetime(2026, 11, 6, 19)
    reloj = Mock(side_effect=[instante, AssertionError("Se volvió a leer el reloj")])
    monkeypatch.setattr(service, "ahora_ecuador", reloj)
    autorizar = Mock(wraps=trx_repo.autorizar_operacion)
    monkeypatch.setattr(trx_repo, "autorizar_operacion", autorizar)

    r = ctx.cliente.post(f"{BASE}/jornadas/55/retiros", json=CUERPO_RETIRO)

    assert r.status_code == 201, r.text
    reloj.assert_called_once_with()
    assert autorizar.call_args.kwargs["fecha_hora"] == instante
    assert ctx.llamadas["id_fecha_contable"] == [(instante,)]
    assert ctx.llamadas["insertar_transaccion"][0][0]["fecha_hora"] == instante


@pytest.mark.parametrize(
    ("codigo_sp", "status", "codigo"),
    [
        ("51", 422, "FONDOS_INSUFICIENTES"),
        ("05", 409, "CUENTA_NO_ACTIVA"),
        ("61", 422, "OPERACION_RECHAZADA"),
    ],
)
def test_caj11_rechazos_de_autorizacion(
    ctx: Contexto, codigo_sp: str, status: int, codigo: str
) -> None:
    preparar_retiro(ctx, codigo_sp)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/retiros", json=CUERPO_RETIRO)
    assert r.status_code == status
    assert code(r) == codigo
    assert not ctx.llamadas["insertar_transaccion"]


def test_caj11_fondos_insuficientes_indica_monto_mas_comision(ctx: Contexto) -> None:
    deps = preparar_retiro(ctx, "51")
    ctx.fake(
        "autorizar_operacion",
        {"CodigoRespuesta": "51", "Comision": Decimal("0.45")},
        trx_repo,
    )
    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/retiros",
        json={**CUERPO_RETIRO, "monto": 50, "desglose": None},
    )
    assert r.status_code == 422
    assert code(r) == "FONDOS_INSUFICIENTES"
    assert r.json()["montoRequerido"] == "50.45"
    assert not ctx.llamadas["insertar_transaccion"] and not deps.asientos


@pytest.mark.parametrize(
    ("por_operacion", "por_dia", "usado", "estado"),
    [(99, 200, 0, 422), (200, 150, 51, 422), (100, 150, 50, 201)],
)
def test_caj11_aplica_maximos_institucionales_antes_del_retiro(
    ctx: Contexto,
    monkeypatch: pytest.MonkeyPatch,
    por_operacion,
    por_dia,
    usado,
    estado,
) -> None:
    deps = preparar_retiro(ctx)
    limite = Mock(
        return_value={
            "MontoMaximoOperacion": por_operacion,
            "MontoMaximoDiario": por_dia,
        }
    )
    monkeypatch.setattr(cuentas_repo, "limite_institucional", limite)
    ctx.fake("monto_diario_operaciones", Decimal(usado), trx_repo)

    r = ctx.cliente.post(f"{BASE}/jornadas/55/retiros", json=CUERPO_RETIRO)

    assert r.status_code == estado, r.text
    assert limite.call_args.kwargs == {
        "tipo": "Retiro",
        "agencia": "001",
        "grupo": None,
    }
    if estado == 422:
        assert code(r) == "LIMITE_INSTITUCIONAL_EXCEDIDO"
        assert not ctx.llamadas["insertar_transaccion"] and not deps.asientos


def test_caj11_efectivo_insuficiente_en_caja(ctx: Contexto) -> None:
    preparar_retiro(ctx)
    cuerpo = {k: v for k, v in CUERPO_RETIRO.items() if k != "desglose"}
    r = ctx.cliente.post(f"{BASE}/jornadas/55/retiros", json={**cuerpo, "monto": 200.0})
    assert r.status_code == 409
    assert code(r) == "EFECTIVO_INSUFICIENTE_EN_CAJA"


def test_consumo_diario_de_retiro_usa_el_dia_operativo_y_solo_movimientos_normales():
    conn = Mock()
    conn.execute.return_value.scalar_one.return_value = Decimal("50.25")

    assert trx_repo.monto_diario_operaciones(
        conn, 501, 4, "Retiro", date(2026, 11, 30)
    ) == Decimal("50.25")

    sql, parametros = conn.execute.call_args.args
    assert "Estado='Completada' AND TipoOperacion='Normal'" in str(sql)
    assert "FechaHoraSistema>=:desde AND FechaHoraSistema<:hasta" in str(sql)
    assert parametros == {
        "cuenta": 501,
        "canal": 4,
        "tipo": "Retiro",
        "desde": date(2026, 11, 30),
        "hasta": date(2026, 12, 1),
    }


def test_caj11_solo_cajero(ctx: Contexto) -> None:
    preparar_retiro(ctx)
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/retiros", json=CUERPO_RETIRO)
    assert r.status_code == 403


def _operaciones() -> dict[tuple[str, str], str]:
    """(método, ruta) → operationId según el OpenAPI que genera main.py."""
    from app.main import app

    return {
        (metodo.upper(), ruta): operacion.get("operationId", "")
        for ruta, metodos in app.openapi()["paths"].items()
        for metodo, operacion in metodos.items()
    }


def test_main_expone_las_operaciones_de_caja() -> None:
    ids = {op for (_, ruta), op in _operaciones().items() if "/api/v1/caja" in ruta}
    assert ids == {f"CAJ{n:02d}" for n in range(1, 19)} | {
        "CAJSolicitudMonetaria",
        "CAJ07Autorizadores",
        "CAJ07Solicitud",
        "CAJ07Solicitudes",
        "CAJ07Confirmacion",
        "CAJ07Rechazo",
    }
