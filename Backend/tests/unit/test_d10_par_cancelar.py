"""D10 · PAR-CANCELAR sin base de datos: plan de cancelación, manejador E0-08 y ruta."""

import json
from datetime import date, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import causa
from app.modules.parametros import cancelacion, general
from app.modules.parametros import mantenimiento as m
from app.modules.parametros import service as parametros_servicio

HOY = date(2026, 12, 12)
CLAVE = "FUNCION_CAJA_RETIRO"
OBJETIVO = Objetivo("Parametro", CLAVE, "001")


def _valor(
    id_: int,
    desde: date,
    hasta: date | None = None,
    *,
    estado: str = "A",
    anterior: int | None = None,
    hasta_anterior: date | None = None,
    agencia: str | None = "001",
) -> dict[str, Any]:
    return {
        "IdParametroValor": id_,
        "IdAgencia": agencia,
        "Valor": "true",
        "VigenciaDesde": desde,
        "VigenciaHasta": hasta,
        "Estado": estado,
        "IdValorAnterior": anterior,
        "VigenciaHastaAnterior": hasta_anterior,
    }


V0 = _valor(1, HOY - timedelta(days=30), HOY + timedelta(days=9))
V1 = _valor(2, HOY + timedelta(days=10), HOY + timedelta(days=19), anterior=1)
V2 = _valor(3, HOY + timedelta(days=20), anterior=2)


@pytest.fixture
def historial(monkeypatch: pytest.MonkeyPatch):
    valores = [V2, V1, V0, _valor(9, HOY + timedelta(days=10), agencia=None)]
    monkeypatch.setattr(general, "historial", lambda *_a: valores)
    sensible = {"EsSensible": True, "IdParametro": 7}
    monkeypatch.setattr(general, "definicion", lambda *_a, **_k: sensible)
    monkeypatch.setattr(general, "version", lambda *_a: "v-1")
    return valores, sensible


def _codigo(funcion, *args) -> tuple[int, str]:
    with pytest.raises(HTTPException) as error:
        funcion(*args)
    return error.value.status_code, causa(error.value)[0]


# --- Plan ------------------------------------------------------------------------------


def test_plan_intermedio_restaura_el_fin_hasta_el_siguiente(historial) -> None:
    plan = cancelacion.planificar(MagicMock(), CLAVE, 2, "001", HOY)
    assert plan.anterior == V0 and plan.siguiente == V2
    assert plan.hasta_anterior == HOY + timedelta(days=19)


def test_plan_ultimo_devuelve_el_fin_original(historial) -> None:
    valores, _ = historial
    valores[0] = _valor(
        3, HOY + timedelta(days=20), anterior=1, hasta_anterior=HOY + timedelta(days=90)
    )
    valores[1] = {**V1, "Estado": "C"}
    valores[2] = {**V0, "VigenciaHasta": HOY + timedelta(days=19)}
    plan = cancelacion.planificar(MagicMock(), CLAVE, 3, "001", HOY)
    assert plan.siguiente is None
    assert plan.hasta_anterior == HOY + timedelta(days=90)


@pytest.mark.parametrize(
    ("id_", "agencia", "fecha", "esperado"),
    [
        (99, "001", HOY, (404, "VALOR_NO_ENCONTRADO")),
        (9, "001", HOY, (404, "VALOR_NO_ENCONTRADO")),  # global, no del alcance
        (1, "001", HOY, (409, "VALOR_YA_VIGENTE")),
        (2, "001", HOY + timedelta(days=10), (409, "VALOR_YA_VIGENTE")),
    ],
    ids=["inexistente", "otro_alcance", "vigente", "entro_en_vigor"],
)
def test_plan_rechaza_valores_fuera_de_regla(
    historial, id_, agencia, fecha, esperado
) -> None:
    assert (
        _codigo(cancelacion.planificar, MagicMock(), CLAVE, id_, agencia, fecha)
        == esperado
    )


def test_plan_rechaza_cancelado_cadena_rota_y_vigencia_desactualizada(
    historial,
) -> None:
    valores, _ = historial
    valores[1] = {**V1, "Estado": "C"}
    assert _codigo(cancelacion.planificar, MagicMock(), CLAVE, 2, "001", HOY) == (
        409,
        "VALOR_CANCELADO",
    )
    valores[1] = V1
    valores.append(_valor(4, HOY + timedelta(days=25), anterior=2))
    assert _codigo(cancelacion.planificar, MagicMock(), CLAVE, 2, "001", HOY) == (
        409,
        "CADENA_VIGENCIAS_INVALIDA",
    )
    valores.pop()
    valores[2] = {**V0, "VigenciaHasta": None}
    assert _codigo(cancelacion.planificar, MagicMock(), CLAVE, 2, "001", HOY) == (
        409,
        "VIGENCIA_DESACTUALIZADA",
    )


def test_cancelar_futuro_no_borra_y_reenlaza(historial) -> None:
    conn = MagicMock()
    cancelacion.cancelar_futuro(conn, CLAVE, 2, "001", HOY)
    sentencias = [str(c.args[0]) for c in conn.execute.call_args_list]
    parametros = [c.args[1] for c in conn.execute.call_args_list]
    assert not any("DELETE" in s.upper() for s in sentencias)
    assert "Estado='C'" in sentencias[0] and parametros[0] == {"id": 2}
    assert parametros[1] == {"id": 1, "hasta": HOY + timedelta(days=19)}
    assert parametros[2] == {"id": 3, "anterior": 1, "hasta": None}


def test_cancelar_futuro_valida_antes_de_escribir(historial) -> None:
    valores, _ = historial
    valores[2] = {**V0, "VigenciaHasta": None}
    conn = MagicMock()
    with pytest.raises(HTTPException):
        cancelacion.cancelar_futuro(conn, CLAVE, 2, "001", HOY)
    conn.execute.assert_not_called()


def test_mantenimiento_reexporta_la_misma_funcion() -> None:
    assert m.cancelar_futuro is cancelacion.cancelar_futuro


# --- Manejador E0-08 -------------------------------------------------------------------


def test_preparar_congela_antes_despues_y_version(historial) -> None:
    plan = cancelacion.CancelarValor().preparar(
        MagicMock(), OBJETIVO, {"idParametroValor": 2}, HOY
    )
    assert plan.contenido == {"idParametroValor": 2}
    assert plan.version == "v-1"
    assert plan.antes["cancelado"]["estado"] == "A"
    assert plan.despues["cancelado"]["estado"] == "C"
    assert (
        plan.antes["anterior"]["vigenciaHasta"] == (HOY + timedelta(days=9)).isoformat()
    )
    assert (
        plan.despues["anterior"]["vigenciaHasta"]
        == (HOY + timedelta(days=19)).isoformat()
    )
    assert json.dumps(plan.antes) and json.dumps(plan.despues)


def test_preparar_sin_anterior(historial) -> None:
    valores, _ = historial
    valores[1] = {**V1, "IdValorAnterior": None}
    plan = cancelacion.CancelarValor().preparar(
        MagicMock(), OBJETIVO, {"idParametroValor": 2}, HOY
    )
    assert plan.antes["anterior"] is None and plan.despues["anterior"] is None


@pytest.mark.parametrize(
    "contenido",
    [
        {},
        {"idParametroValor": "2"},
        {"idParametroValor": 0},
        {"idParametroValor": 2, "x": 1},
    ],
)
def test_contenido_invalido(historial, contenido) -> None:
    manejador = cancelacion.CancelarValor()
    assert _codigo(manejador.preparar, MagicMock(), OBJETIVO, contenido, HOY) == (
        422,
        "CONTENIDO_INVALIDO",
    )
    assert _codigo(
        manejador.aplicar, MagicMock(), OBJETIVO, contenido, "user_a", 5
    ) == (422, "CONTENIDO_INVALIDO")


def test_no_sensible_no_usa_la_cola(historial) -> None:
    _, definicion = historial
    definicion["EsSensible"] = False
    manejador = cancelacion.CancelarValor()
    esperado = (409, "APROBACION_NO_REQUERIDA")
    contenido = {"idParametroValor": 2}
    assert (
        _codigo(manejador.preparar, MagicMock(), OBJETIVO, contenido, HOY) == esperado
    )
    assert (
        _codigo(manejador.aplicar, MagicMock(), OBJETIVO, contenido, "user_a", 5)
        == esperado
    )


def test_aplicar_reevalua_la_fecha_actual(historial, monkeypatch) -> None:
    manejador = cancelacion.CancelarValor()
    monkeypatch.setattr(parametros_servicio, "hoy", lambda: HOY + timedelta(days=10))
    conn = MagicMock()
    assert _codigo(
        manejador.aplicar, conn, OBJETIVO, {"idParametroValor": 2}, "user_a", 5
    ) == (409, "VALOR_YA_VIGENTE")
    conn.execute.assert_not_called()
    monkeypatch.setattr(parametros_servicio, "hoy", lambda: HOY)
    manejador.aplicar(conn, OBJETIVO, {"idParametroValor": 2}, "user_a", 5)
    assert conn.execute.call_count == 3


def test_operacion_registrada_con_las_reglas_de_par_editar() -> None:
    registro = registro_inicial()
    cancelar = registro.obtener("PAR-CANCELAR", "Parametro")
    editar = registro.obtener("PAR-EDITAR", "Parametro")
    assert cancelar is cancelacion.OPERACION
    assert (cancelar.base, cancelar.roles_ejecucion, cancelar.permiso_aprobacion) == (
        editar.base,
        editar.roles_ejecucion,
        editar.permiso_aprobacion,
    )
    assert cancelar.evento_ejecucion == "PAR_VALOR_CANCELADO"
    assert cancelar.tabla_auditada == "Parametros.Parametro"
    assert cancelar.solicitud_directa is False
    assert cancelar.codigos_excluyentes == {"PAR-EDITAR"}
    assert editar.codigos_excluyentes == {"PAR-CANCELAR"}
    assert cancelar.rechazos_transitorios == frozenset()


# --- Ruta DELETE -----------------------------------------------------------------------


@pytest.fixture
def ruta(monkeypatch: pytest.MonkeyPatch, historial):
    monkeypatch.setattr(m.aprobaciones, "alcance_operativo", lambda *_a: None)
    monkeypatch.setattr(m.aprobaciones, "contexto", lambda *_a: "ctx")
    monkeypatch.setattr(m, "hoy", lambda: HOY)
    auditar = MagicMock()
    monkeypatch.setattr(m, "auditar", auditar)
    actor = MagicMock(roles=("ADMIN",))
    cola = MagicMock()
    cola.solicitar.return_value = 77
    return actor, cola, auditar, historial[1]


def test_delete_sensible_encola_y_responde_202(ruta) -> None:
    actor, cola, auditar, _ = ruta
    conn = MagicMock()
    r = m.cancelar(CLAVE, 2, conn, actor, cola, MagicMock(), MagicMock(), "001")
    assert r.status_code == 202
    assert json.loads(bytes(r.body)) == {
        "idSolicitud": 77,
        "estado": "Pendiente",
        "requiereAprobacion": True,
    }
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    auditar.assert_not_called()
    args = cola.solicitar.call_args.args
    assert args[1:5] == (
        "PAR-CANCELAR",
        Objetivo("Parametro", CLAVE, "001"),
        {"idParametroValor": 2},
        HOY,
    )


def test_delete_no_sensible_conserva_204(ruta) -> None:
    actor, cola, auditar, definicion = ruta
    definicion["EsSensible"] = False
    conn = MagicMock()
    r = m.cancelar(CLAVE, 2, conn, actor, cola, MagicMock(), MagicMock(), "001")
    assert r.status_code == 204
    cola.solicitar.assert_not_called()
    conn.commit.assert_called_once()
    assert auditar.call_args.args[1] == "PAR_VALOR_CANCELADO"


def test_delete_exige_admin(ruta) -> None:
    _, cola, _, _ = ruta
    actor = MagicMock(roles=("SUPERVISOR",))
    assert _codigo(
        m.cancelar, CLAVE, 2, MagicMock(), actor, cola, MagicMock(), MagicMock(), "001"
    ) == (403, "SIN_PERMISO")
    cola.solicitar.assert_not_called()
