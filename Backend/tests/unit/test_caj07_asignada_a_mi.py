"""CAJ-07 · `asignadaAMi` en GET /jornadas/{idJornada}/solicitudes-dotacion (sin BD).

El indicador lo calcula el backend con el id interno de la sesión. Solo orienta la
bandeja del supervisor: confirmar y rechazar siguen validando rol, agencia,
asignación, doble custodia y habilitación.
"""

from collections.abc import Iterator
from typing import Any

import pytest

from app.modules.caja import dotaciones
from app.modules.caja.router import router
from tests.caja_contexto import (
    BASE,
    ID_CAJERO,
    ID_SUPERVISOR,
    JORNADA,
    Contexto,
    code,
    crear_contexto,
)
from tests.unit.test_caj07 import SOLICITUD, preparar_confirmacion

LISTA = f"{BASE}/jornadas/55/solicitudes-dotacion"
OTRO_SUPERVISOR = 12
HOY = 20261104

CAMPOS_PREVIOS = {
    "idSolicitud",
    "idJornada",
    "idBoveda",
    "idAgencia",
    "idFechaContable",
    "solicitadoPor",
    "autorizadoPor",
    "fechaSolicitud",
    "tipoDotacion",
    "desglose",
    "monto",
    "observacion",
    "estado",
    "resueltoPor",
    "fechaResolucion",
    "motivo",
    "idDotacionCaja",
}


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(monkeypatch, router)


def fila(id_solicitud: int, **cambios: Any) -> dict[str, Any]:
    return {**SOLICITUD, "IdSolicitud": id_solicitud, **cambios}


def listar(ctx: Contexto, filas: list[dict[str, Any]]) -> Any:
    ctx.fake("obtener_jornada", JORNADA)
    ctx.fake("id_fecha_contable", HOY)
    ctx.fake("autorizadores_dotacion", [])
    ctx.conn.execute.return_value.mappings.return_value = filas
    return ctx.cliente.get(LISTA)


def indicadores(respuesta: Any) -> dict[int, bool]:
    assert respuesta.status_code == 200, respuesta.text
    return {s["idSolicitud"]: s["asignadaAMi"] for s in respuesta.json()}


def test_supervisor_ve_marcadas_solo_las_propias(ctx: Contexto) -> None:
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    r = listar(
        ctx,
        [fila(1), fila(2, AutorizadoPor=OTRO_SUPERVISOR)],
    )
    assert indicadores(r) == {1: True, 2: False}


def test_asignada_a_otro_supervisor_es_false(ctx: Contexto) -> None:
    ctx.como("SUPERVISOR", id_interno=OTRO_SUPERVISOR)
    r = listar(ctx, [fila(1), fila(2)])
    assert indicadores(r) == {1: False, 2: False}


@pytest.mark.parametrize(
    "cambios",
    [
        {"IdFechaContable": HOY - 1},  # CADUCADA: ya no se puede confirmar
        {"Estado": "CONFIRMADA", "ResueltoPor": ID_SUPERVISOR},
        {"Estado": "RECHAZADA", "ResueltoPor": ID_SUPERVISOR},
    ],
)
def test_solo_las_pendientes_vigentes(ctx: Contexto, cambios: dict[str, Any]) -> None:
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    assert indicadores(listar(ctx, [fila(1, **cambios)])) == {1: False}


def test_el_cajero_solicitante_nunca_la_tiene_asignada(ctx: Contexto) -> None:
    ctx.como("CAJERO", id_interno=ID_CAJERO)
    r = listar(ctx, [fila(1), fila(2, AutorizadoPor=ID_CAJERO)])
    assert indicadores(r) == {1: False, 2: False}


def test_doble_custodia_solicitante_y_autorizador_iguales(ctx: Contexto) -> None:
    """Un dato heredado con SolicitadoPor = AutorizadoPor no se ofrece ni se confirma."""
    autoasignada = fila(1, SolicitadoPor=ID_SUPERVISOR)
    ctx.como("CAJERO", "SUPERVISOR", id_interno=ID_SUPERVISOR)
    assert indicadores(listar(ctx, [autoasignada])) == {1: False}

    ctx.fake("_fila", autoasignada, dotaciones)
    r = ctx.cliente.post(f"{BASE}/solicitudes-dotacion/1/confirmacion")
    assert r.status_code == 403
    assert code(r) == "DOBLE_CUSTODIA"


def test_otra_agencia_no_recibe_solicitudes(ctx: Contexto) -> None:
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR, agencia="002")
    r = listar(ctx, [fila(1)])
    assert r.status_code == 404  # la jornada ajena no se revela
    assert not ctx.conn.execute.called


def test_indicador_true_no_sustituye_la_validacion(ctx: Contexto) -> None:
    """Asignada en la lista, pero la habilitación revocada se rechaza al confirmar."""
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    assert indicadores(listar(ctx, [fila(8)])) == {8: True}

    preparar_confirmacion(ctx)
    ctx.fake("autorizadores_dotacion", [])
    r = ctx.cliente.post(f"{BASE}/solicitudes-dotacion/8/confirmacion")
    assert r.status_code == 403
    assert code(r) == "AUTORIZADOR_NO_VALIDO"
    assert not ctx.llamadas["registrar_dotacion"]


def test_otro_supervisor_no_puede_confirmar(ctx: Contexto) -> None:
    preparar_confirmacion(ctx)
    ctx.como("SUPERVISOR", id_interno=OTRO_SUPERVISOR)
    r = ctx.cliente.post(f"{BASE}/solicitudes-dotacion/8/confirmacion")
    assert r.status_code == 403
    assert code(r) == "AUTORIZADOR_NO_ASIGNADO"
    assert not ctx.llamadas["registrar_dotacion"]


def test_sin_consultas_por_fila_ni_campos_nuevos(ctx: Contexto) -> None:
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    filas = [
        fila(i, AutorizadoPor=ID_SUPERVISOR if i % 2 else OTRO_SUPERVISOR)
        for i in range(1, 51)
    ]
    r = listar(ctx, filas)
    assert sum(indicadores(r).values()) == 25
    assert ctx.conn.execute.call_count == 1  # una sola lectura de solicitudes
    assert not ctx.llamadas["autorizadores_dotacion"]  # sin SeguridadDB por fila
    assert len(ctx.llamadas["id_fecha_contable"]) == 1
    assert set(r.json()[0]) == CAMPOS_PREVIOS | {"asignadaAMi"}


def test_respuestas_de_escritura_conservan_el_campo(ctx: Contexto) -> None:
    respuesta = dotaciones._respuesta(SOLICITUD, HOY)
    assert respuesta.asignada_a_mi is False
    assert respuesta.model_dump(by_alias=True)["asignadaAMi"] is False
