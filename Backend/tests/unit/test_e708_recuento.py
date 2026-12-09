"""E7-08 · vigencia del conteo, recuento e invalidación (pruebas sin BD)."""

from collections.abc import Iterator
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.modules.caja import inventario, recuento, service
from app.modules.caja.router import router
from tests.caja_contexto import (
    BASE,
    CUADRE,
    ID_SUPERVISOR,
    JORNADA,
    TOTALES,
    Contexto,
    code,
    crear_contexto,
    cuadre,
)

RUTA = f"{BASE}/jornadas/55/cuadre/conteo"
BORRADOR = {"desglose": [{"idDenominacion": 1, "cantidad": 3}]}
GUARDADO = '{"desglose":[{"idDenominacion":1,"cantidad":3}]}'
CONTADO = cuadre(
    SaldoFinalFisico=Decimal(140),
    DiferenciaDinero=Decimal(-10),
    EstadoCuadre="FALTANTE",
)
AUTORIZADO = {**CONTADO, "IdAutorizadoPor": ID_SUPERVISOR}
DOTADA = {**TOTALES, "TotalDotaciones": Decimal(70)}


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    contexto = crear_contexto(monkeypatch, router)
    contexto.fake("obtener_jornada", JORNADA)
    contexto.fake("calcular_totales", TOTALES)
    contexto.fake("devolucion_final_pendiente", False)
    contexto.fake("registrar_conteo", True)
    contexto.fake("obtener_cuadre", CONTADO)
    contexto.fake("monto_de_desglose", Decimal(30), service)
    yield contexto


@pytest.mark.parametrize(
    ("cambios", "esperado"),
    [
        ({}, True),
        ({"TotalDotaciones": Decimal(51)}, False),
        # Se compensan en el saldo neto y aun así desactualizan el conteo.
        ({"TotalDepositos": Decimal(40), "TotalRetiros": Decimal(40)}, False),
        (
            {
                "TotalDevolucionesBoveda": Decimal(150),
                "TotalDevolucionFinal": Decimal(150),
            },
            True,
        ),
    ],
)
def test_vigencia_compara_cada_total(cambios: dict[str, Any], esperado: bool) -> None:
    assert recuento.vigente({**TOTALES, **cambios}, CUADRE) is esperado


@pytest.mark.parametrize(
    ("estado", "fila", "totales", "pendiente", "codigo"),
    [
        ("ABIERTA", CONTADO, TOTALES, False, None),
        ("ABIERTA", AUTORIZADO, DOTADA, False, None),
        ("ABIERTA", AUTORIZADO, TOTALES, False, "BORRADOR_CONTEO_NO_EDITABLE"),
        ("CERRADA", CONTADO, TOTALES, False, "BORRADOR_CONTEO_NO_EDITABLE"),
        ("ABIERTA", CONTADO, TOTALES, True, "DEVOLUCIONES_PENDIENTES"),
        (
            "ABIERTA",
            CONTADO,
            {**TOTALES, "TotalDevolucionFinal": Decimal(140)},
            False,
            "CUADRE_YA_DEVUELTO",
        ),
    ],
)
def test_borrador_editable_hasta_la_autorizacion(
    ctx: Contexto,
    estado: str,
    fila: Any,
    totales: Any,
    pendiente: bool,
    codigo: str | None,
) -> None:
    ctx.fake("obtener_jornada", {**JORNADA, "Estado": estado})
    ctx.fake("obtener_cuadre_de_jornada", fila)
    ctx.fake("calcular_totales", totales)
    ctx.fake("devolucion_final_pendiente", pendiente)
    r = ctx.cliente.put(f"{RUTA}/borrador", json=BORRADOR)
    assert (code(r) if codigo else r.status_code) == (codigo or 200), r.text


@pytest.mark.parametrize(
    ("trazada", "monto", "codigo"),
    [
        (True, 140, "DESGLOSE_REQUERIDO"),
        (False, 140, "CONTEO_NO_COINCIDE_CON_BORRADOR"),
        (True, 30, None),
        (True, 0, None),
        (False, 0, None),
    ],
)
def test_borrador_anterior_no_bloquea_el_recuento(
    ctx: Contexto, trazada: bool, monto: int, codigo: str | None
) -> None:
    ctx.fake("obtener_cuadre_de_jornada", {**CONTADO, "BorradorConteo": GUARDADO})
    ctx.fake("existe", trazada, inventario)
    ctx.fake("conteo_confirmado", {"1": 14}, inventario)
    ctx.fake("confirmar_conteo", None, inventario)
    r = ctx.cliente.put(RUTA, json={"saldoFinalFisico": monto})
    assert (code(r) if codigo else r.status_code) == (codigo or 200), r.text


def test_recuento_sobre_autorizacion_desactualizada(ctx: Contexto) -> None:
    ctx.fake("obtener_cuadre_de_jornada", AUTORIZADO)
    ctx.fake("calcular_totales", DOTADA)
    ctx.fake(
        "buscar_asiento_evento",
        {"IdAsientoContable": 700, "Estado": "CONTABILIZADO"},
        recuento.contable,
    )
    ctx.fake("reversar", 701, recuento)
    ctx.fake("invalidar_conteo")
    r = ctx.cliente.put(RUTA, json={"saldoFinalFisico": 170})
    assert r.status_code == 200, r.text
    assert ctx.llamadas["reversar"][0][0] == 700
    assert ctx.llamadas["invalidar_conteo"] == [(70,)]


def test_clave_nueva_si_el_asiento_se_reverso(monkeypatch: pytest.MonkeyPatch) -> None:
    base = "DIFERENCIA_CUADRE_CAJA:70"
    existentes = {
        base: {"IdAsientoContable": 1, "Estado": "REVERSADO"},
        f"{base}:2": {"IdAsientoContable": 2, "Estado": "REVERSADO"},
    }
    monkeypatch.setattr(
        recuento.contable, "buscar_asiento_evento", lambda c, k: existentes.get(k)
    )
    assert recuento.asiento_diferencia(MagicMock(), 70) == (f"{base}:3", None)
    existentes[f"{base}:3"] = {"IdAsientoContable": 3, "Estado": "CONTABILIZADO"}
    assert recuento.asiento_diferencia(MagicMock(), 70) == (f"{base}:3", 3)


def test_invalidar_conserva_la_evidencia_y_reversa_el_asiento(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Jornada trazada con diferencia autorizada: piezas, asiento y su reversión."""
    conn = MagicMock()
    conn.scalar.return_value = GUARDADO
    llamadas: list[Any] = []
    monkeypatch.setattr(inventario, "existe", lambda *_: True)
    monkeypatch.setattr(recuento, "asiento_diferencia", lambda *_: ("CLAVE", 501))
    monkeypatch.setattr(
        recuento,
        "reversar",
        lambda _c, asiento, motivo, actor: (asiento, motivo, actor),
    )
    monkeypatch.setattr(
        recuento.repo, "invalidar_conteo", lambda _c, cuadre: llamadas.append(cuadre)
    )

    evidencia = recuento.invalidar(conn, 55, AUTORIZADO, 9, "Dotación adicional")

    assert evidencia["piezas"] == {"desglose": [{"idDenominacion": 1, "cantidad": 3}]}
    assert evidencia["idAsientoReversado"] == 501
    assert evidencia["idAsientoReversion"] == (501, "Dotación adicional", 9)
    assert evidencia["idAutorizadoPor"] == ID_SUPERVISOR
    assert llamadas == [AUTORIZADO["IdCuadreCaja"]]
    anulacion = conn.execute.call_args.args[0].text
    assert "ConteoConfirmado=NULL" in anulacion
