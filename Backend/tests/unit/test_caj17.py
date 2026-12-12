"""CAJ-17 · POST /api/v1/caja/jornadas/{idJornada}/cuadre/autorizacion (pruebas sin BD)."""

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest

from app.modules.caja import recuento, service
from app.modules.caja.router import router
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
)
from tests.d10_apagadas import banderas  # noqa: F401  (D10: también con banderas apagadas)

pytestmark = pytest.mark.usefixtures("banderas")


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(monkeypatch, router)


def preparar_autorizacion(ctx: Contexto, **cambios: Any) -> None:
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    ctx.fake("obtener_jornada", JORNADA)
    contado = cuadre(
        SaldoFinalFisico=Decimal("149.99"),
        DiferenciaDinero=Decimal("-0.01"),
        EstadoCuadre="FALTANTE",
    )
    ctx.fake("obtener_cuadre_de_jornada", {**contado, **cambios})
    ctx.fake("autorizar_cuadre", True)
    ctx.fake("generar_asiento", 701, service)
    ctx.fake("buscar_asiento_evento", None, recuento.contable)
    # Sin movimientos después del conteo: los totales actuales son los del cuadre
    ctx.fake("calcular_totales", TOTALES)
    ctx.fake("obtener_cuadre", {**contado, "IdAutorizadoPor": ID_SUPERVISOR})


@pytest.mark.parametrize("enviar_id", [True, False])
@pytest.mark.parametrize(
    ("diferencia", "plantilla"),
    [
        (Decimal("-0.01"), "CAJA_FALTANTE"),
        (Decimal("0.01"), "CAJA_SOBRANTE"),
        (Decimal("0.00"), None),
    ],
)
def test_caj17_autoriza_con_observacion(
    ctx: Contexto, enviar_id: bool, diferencia: Decimal, plantilla: str | None
) -> None:
    preparar_autorizacion(
        ctx,
        DiferenciaDinero=diferencia,
        EstadoCuadre=plantilla.removeprefix("CAJA_") if plantilla else "CUADRADO",
    )
    cuerpo: dict[str, Any] = {"observaciones": "Diferencia verificada"}
    if enviar_id:
        cuerpo["autorizadoPor"] = ID_SUPERVISOR
    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/cuadre/autorizacion",
        json=cuerpo,
    )
    assert r.status_code == 200, r.text
    assert r.json()["idAutorizadoPor"] == ID_SUPERVISOR
    assert ctx.llamadas["autorizar_cuadre"] == [
        (70, ID_SUPERVISOR, "Diferencia verificada")
    ]
    asientos = ctx.llamadas["generar_asiento"]
    if plantilla:
        asiento = asientos[0][0]
        assert asiento.codigo_plantilla == plantilla
        assert asiento.importes == {"DIFERENCIA": abs(diferencia)}
        assert asiento.id_usuario == ID_SUPERVISOR
        assert asiento.clave_evento == "DIFERENCIA_CUADRE_CAJA:70"
    else:
        assert not asientos


@pytest.mark.parametrize(
    ("cuerpo", "cambios", "status", "codigo"),
    [
        (
            {"autorizadoPor": 99, "observaciones": "x"},
            {},
            422,
            "AUTORIZADOR_NO_COINCIDE",
        ),
        (
            {"autorizadoPor": ID_SUPERVISOR, "observaciones": "x"},
            {"IdUsuario": ID_SUPERVISOR},
            409,
            "DOBLE_CUSTODIA_VIOLADA",
        ),
        (
            {"autorizadoPor": ID_SUPERVISOR},
            {"SaldoFinalFisico": None},
            409,
            "CUADRE_PENDIENTE_DE_CONTEO",
        ),
        ({"autorizadoPor": ID_SUPERVISOR}, {}, 422, "OBSERVACION_REQUERIDA"),
        (
            {"autorizadoPor": ID_SUPERVISOR, "observaciones": "x"},
            {"IdAutorizadoPor": 10},
            409,
            "CUADRE_YA_AUTORIZADO",
        ),
    ],
)
def test_caj17_reglas(
    ctx: Contexto,
    cuerpo: dict[str, Any],
    cambios: dict[str, Any],
    status: int,
    codigo: str,
) -> None:
    preparar_autorizacion(ctx, **cambios)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/cuadre/autorizacion", json=cuerpo)
    assert r.status_code == status
    assert code(r) == codigo
    assert not ctx.llamadas["autorizar_cuadre"]


def test_caj17_sin_vinculo_y_cajero(ctx: Contexto) -> None:
    preparar_autorizacion(ctx)
    ctx.id_interno = None
    cuerpo = {"autorizadoPor": ID_SUPERVISOR, "observaciones": "x"}
    r = ctx.cliente.post(f"{BASE}/jornadas/55/cuadre/autorizacion", json=cuerpo)
    assert code(r) == "USUARIO_INTERNO_NO_VINCULADO"
    ctx.como("CAJERO", id_interno=ID_CAJERO)
    r = ctx.cliente.post(f"{BASE}/jornadas/55/cuadre/autorizacion", json=cuerpo)
    assert r.status_code == 403


def test_caj17_fallo_contable_no_confirma_auditoria(ctx: Contexto) -> None:
    preparar_autorizacion(ctx)
    ctx.fake(
        "generar_asiento",
        service.problema(409, "PLANTILLA_NO_DEFINIDA", "Sin plantilla"),
        service,
    )
    r = ctx.cliente.post(
        f"{BASE}/jornadas/55/cuadre/autorizacion", json={"observaciones": "Verificado"}
    )
    assert code(r) == "PLANTILLA_NO_DEFINIDA"
    assert ctx.conn.begin.return_value.__exit__.call_args.args[0] is not None
    assert [evento.resultado for evento in ctx.eventos] == ["Fallido"]
