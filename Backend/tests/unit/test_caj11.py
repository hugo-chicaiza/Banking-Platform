"""CAJ-11 · POST /api/v1/caja/jornadas/{idJornada}/retiros (pruebas sin BD)."""

from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import Mock

import pytest

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.modules.caja import service
from app.modules.caja.router import router
from app.modules.transacciones import nucleo
from app.modules.transacciones import repository as trx_repo
from tests.caja_contexto import (
    BASE,
    ID_SUPERVISOR,
    JORNADA,
    TOTALES,
    Contexto,
    code,
    crear_contexto,
)
from tests.caja_ventanilla import (
    CUERPO_DEPOSITO,
    PRESENTANTE,
    DependenciasFalsas,
    preparar_ventanilla,
    solo_rechazos,
)


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(monkeypatch, router)


CUERPO_RETIRO = {
    "idCuenta": 501,
    "monto": 100.0,
    "registroUnico": "R1B2C3D4E5F6",
    "desglose": [{"idDenominacion": 1, "cantidad": 2}],
    **PRESENTANTE,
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


def test_caj11_retiro_completo(ctx: Contexto, monkeypatch: pytest.MonkeyPatch) -> None:
    preparar_retiro(ctx)
    # E7-05: la comisión sale del catálogo y se cobra por SIS en la misma transacción.
    cobros = [Mock(monto_cobrar=Decimal("0.50"))]
    monkeypatch.setattr(nucleo, "calcular_comisiones", Mock(return_value=cobros))
    monkeypatch.setattr(
        nucleo, "obtener_por_id", Mock(return_value={"fecha": date(2026, 11, 4)})
    )
    monkeypatch.setattr(
        nucleo.impuesto_comision, "aplicar", Mock(side_effect=lambda _c, c, *_: c)
    )
    r = ctx.cliente.post(f"{BASE}/jornadas/55/retiros", json=CUERPO_RETIRO)
    assert r.status_code == 201, r.text
    assert r.json()["denominaciones"] == [{"idDenominacion": 1, "cantidad": 2}]
    assert ctx.llamadas["autorizar_operacion"] == [(501, 4, "Retiro", Decimal("100.0"))]
    assert ctx.llamadas["aplicar_movimiento_cuenta"][0][2] == "D"
    cobrar = nucleo.cobro_ventanilla.registrar
    assert isinstance(cobrar, Mock)
    cobrar.assert_called_once_with(ctx.conn, 5001, cobros)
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
    assert ctx.llamadas["fijar_fecha_contable"] == [(instante,)]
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
    solo_rechazos(ctx)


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
    solo_rechazos(ctx)
    assert not deps.asientos


@pytest.mark.parametrize(
    ("respuesta", "capa", "estado", "codigo"),
    [
        ("61", "INSTITUCION", 422, "LIMITE_INSTITUCIONAL_EXCEDIDO"),
        ("61", "SUBPRODUCTO", 422, "OPERACION_RECHAZADA"),
        ("61", "CUENTA", 422, "OPERACION_RECHAZADA"),
        ("00", None, 201, None),
    ],
)
def test_caj11_tres_capas_en_el_autorizador(
    ctx: Contexto,
    monkeypatch: pytest.MonkeyPatch,
    respuesta: str,
    capa: str | None,
    estado: int,
    codigo: str | None,
) -> None:
    """E7-01: institución, subproducto y cuenta se evalúan en usp_AutorizarOperacion
    con la fecha contable, el cliente presente y la agencia; el núcleo traduce la capa."""
    deps = preparar_retiro(ctx)
    # La traducción rol → GrupoID es de E1-11 (parametros.limites); aquí se sustituye.
    monkeypatch.setattr(
        nucleo, "grupos_limite", lambda roles: (71,) if "CAJERO" in roles else ()
    )
    autorizar = Mock(
        return_value={
            "CodigoRespuesta": respuesta,
            "Mensaje": "Resultado",
            "Comision": Decimal(0),
            "RequiereAprobacion": False,
            "CapaLimite": capa,
        }
    )
    monkeypatch.setattr(trx_repo, "autorizar_operacion", autorizar)
    try:
        r = ctx.cliente.post(f"{BASE}/jornadas/55/retiros", json=CUERPO_RETIRO)
    finally:
        get_settings.cache_clear()

    assert r.status_code == estado, r.text
    capas = autorizar.call_args.kwargs["capas"]
    assert capas == trx_repo.CapasAutorizacion(
        id_fecha_contable=20261104,
        aplicar_limite_institucional=True,
        grupos_limite=(71,),
        id_agencia_limite="001",
        id_cliente_presentante=125,
    )
    if codigo is not None:
        assert code(r) == codigo
        solo_rechazos(ctx)
        assert not deps.asientos


@pytest.mark.parametrize("codigo_sp", ["00", "61"])
def test_e706_sobre_el_maximo_se_rechaza_sin_crear_solicitud(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch, codigo_sp: str
) -> None:
    """E7-06 AC4: la aprobación no sube el máximo. Con 00 sí se pide, como contraste."""
    preparar_retiro(ctx)
    ctx.fake(
        "autorizar_operacion",
        {"CodigoRespuesta": codigo_sp, "Comision": 0, "RequiereAprobacion": True},
        trx_repo,
    )
    solicitar = Mock(side_effect=problema(409, "SOLICITUD_DE_PRUEBA", "Prueba."))
    monkeypatch.setattr(service.aprobacion_monetaria, "solicitar", solicitar)

    r = ctx.cliente.post(f"{BASE}/jornadas/55/retiros", json=CUERPO_RETIRO)

    if codigo_sp == "00":
        solicitar.assert_called_once()
        return
    assert r.status_code == 422
    assert code(r) == "OPERACION_RECHAZADA"
    solicitar.assert_not_called()
    solo_rechazos(ctx)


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
    operaciones = _operaciones()
    assert operaciones[("POST", "/api/v1/caja/cajas-fisicas")] == "CAJ01CrearCajaFisica"
    ids = {op for (_, ruta), op in operaciones.items() if "/api/v1/caja" in ruta}
    assert ids == {f"CAJ{n:02d}" for n in range(1, 19)} | {
        "CAJSolicitudMonetaria",
        "CAJ09Prevalidacion",
        "CAJPagoCuotaCredito",
        "CAJ01CrearCajaFisica",
        "CAJ01LimiteEfectivo",
        "CAJ01Estado",
        "CAJ07Autorizadores",
        "CAJ07Solicitud",
        "CAJ07Solicitudes",
        "CAJ07Confirmacion",
        "CAJ07Rechazo",
        "CAJ15Solicitud",
        "CAJ15Solicitudes",
        "CAJ15CancelarSolicitud",
        "CAJ16ConsultarBorrador",
        "CAJ16GuardarBorrador",
        "CAJTransferenciaConsultarDestino",
        "CAJFichaConsultar",
        "CAJFichaFinalizar",
        "CAJFichaDesafio",
        "CAJFichaRevelar",
        "CAJFinDeDia",
        "CAJTransferenciaInterna",
        "CAJAporteCertificado",
        "CAJCertificadosConsulta",
        "CAJTiposPropios",
    }


def test_grupos_limite_delega_en_e111(monkeypatch: pytest.MonkeyPatch) -> None:
    """E1-11 es propietario de E111_GRUPOS_WORKOS; el núcleo E7 solo consume su traducción."""
    monkeypatch.setenv("E111_GRUPOS_WORKOS", '{"CAJERO": 71, "SUPERVISOR": 5}')
    get_settings.cache_clear()
    try:
        assert nucleo.grupos_limite(("CAJERO", "SUPERVISOR", "AUDITOR")) == (5, 71)
        assert nucleo.grupos_limite(("AUDITOR",)) == ()
    finally:
        monkeypatch.delenv("E111_GRUPOS_WORKOS")
        get_settings.cache_clear()


@pytest.mark.parametrize(
    ("ruta", "tipo", "cuerpo"),
    [
        ("depositos", "Deposito", CUERPO_DEPOSITO),
        ("retiros", "Retiro", CUERPO_RETIRO),
        (
            "operaciones/prevalidacion",
            "Retiro",
            {
                **{k: v for k, v in CUERPO_RETIRO.items() if k != "registroUnico"},
                "tipo": "Retiro",
            },
        ),
    ],
)
def test_ventanilla_fuera_de_corte_no_escribe(ctx, ruta, tipo, cuerpo):
    deps = preparar_ventanilla(ctx, tipo)
    ctx.fake(
        "id_fecha_contable",
        lambda conn, fecha=None: 1 if fecha == JORNADA["FechaHoraApertura"] else 2,
    )
    respuesta = ctx.cliente.post(f"{BASE}/jornadas/55/{ruta}", json=cuerpo)
    assert respuesta.status_code == 409, respuesta.text
    assert code(respuesta) == "JORNADA_FUERA_DE_CORTE"
    assert not ctx.llamadas["aplicar_movimiento_cuenta"]
    assert not ctx.llamadas["insertar_movimiento_caja"]
    assert not ctx.llamadas["insertar_transaccion"]
    assert not deps.asientos
