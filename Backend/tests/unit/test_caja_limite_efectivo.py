"""CAJ · Máximo de efectivo por caja (E1-10) y mínimo de la dotación INICIAL (sin BD)."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.core.api.errors import problema
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.caja import limite_efectivo as le
from app.modules.caja.router import router
from app.modules.seguridad import funciones
from tests.caja_contexto import BASE, Contexto, code, crear_contexto, detalle

HOY = date(2026, 12, 10)
OBJETIVO = Objetivo("CajaFisica", "4", "001")
CAJA = {
    "IdCajaFisica": 4,
    "CodigoCaja": "C04",
    "IdAgencia": "001",
    "Estado": True,
    "LimiteEfectivoCaja": Decimal("8000.00"),
}


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return detalle(error.value)["code"]


@pytest.mark.parametrize(
    "codigo",
    ["PARAMETRO_NO_ENCONTRADO", "PARAMETRO_NO_DISPONIBLE", "VALOR_NO_DISPONIBLE"],
)
def test_sin_valor_vigente_no_se_exige_minimo(
    monkeypatch: pytest.MonkeyPatch, codigo: str
) -> None:
    monkeypatch.setattr(
        le.general, "valor", MagicMock(side_effect=problema(404, codigo, "x"))
    )
    assert le.minimo_vigente(MagicMock(), HOY, "001") is None


def test_minimo_vigente_por_agencia_y_matriz(monkeypatch: pytest.MonkeyPatch) -> None:
    valor = MagicMock(return_value=Decimal(5000))
    monkeypatch.setattr(le.general, "valor", valor)
    assert le.minimo_vigente(MagicMock(), HOY, "001") == Decimal(5000)
    assert le.minimo_vigente(MagicMock(), HOY, "000") == Decimal(5000)
    assert [c.args[3] for c in valor.call_args_list] == ["001", None]


@pytest.mark.parametrize("bruto", [Decimal(0), Decimal(-1), "x", Decimal("NaN")])
def test_minimo_ilegible_falla_cerrado(
    monkeypatch: pytest.MonkeyPatch, bruto: object
) -> None:
    monkeypatch.setattr(le.general, "valor", MagicMock(return_value=bruto))
    with pytest.raises(HTTPException) as error:
        le.minimo_vigente(MagicMock(), HOY, "001")
    assert error.value.status_code == 503
    assert _codigo(error) == "CONFIGURACION_INCOMPLETA"


def test_otros_errores_del_parametro_se_propagan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        le.general,
        "valor",
        MagicMock(side_effect=problema(422, "AGENCIA_INVALIDA", "x")),
    )
    with pytest.raises(HTTPException) as error:
        le.minimo_vigente(MagicMock(), HOY, "001")
    assert _codigo(error) == "AGENCIA_INVALIDA"


def _minimo(
    monkeypatch: pytest.MonkeyPatch, minimo: str | None, limite: str | None
) -> None:
    monkeypatch.setattr(
        le, "minimo_vigente", lambda *_: None if minimo is None else Decimal(minimo)
    )
    monkeypatch.setattr(
        le.repo,
        "limite_efectivo_caja",
        lambda *_: None if limite is None else Decimal(limite),
    )


@pytest.mark.parametrize(
    ("minimo", "limite", "monto"),
    [
        (None, "8000", "1"),
        ("5000", "8000", "5000"),
        ("5000", None, "6000"),
        ("5000", "5000", "5000"),
    ],
)
def test_dotacion_inicial_que_alcanza_el_minimo(
    monkeypatch: pytest.MonkeyPatch, minimo: str | None, limite: str | None, monto: str
) -> None:
    _minimo(monkeypatch, minimo, limite)
    le.exigir_minimo_inicial(MagicMock(), "001", 4, Decimal(monto), HOY)


def test_dotacion_inicial_insuficiente_informa_el_minimo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _minimo(monkeypatch, "5000", "8000")
    with pytest.raises(HTTPException) as error:
        le.exigir_minimo_inicial(MagicMock(), "001", 4, Decimal("4999.99"), HOY)
    assert error.value.status_code == 409
    assert error.value.detail == {
        "code": "DOTACION_INICIAL_INSUFICIENTE",
        "message": "La dotación inicial no alcanza el monto mínimo de apertura.",
        "montoRequerido": "5000.00",
    }


def test_minimo_mayor_que_el_maximo_no_abre(monkeypatch: pytest.MonkeyPatch) -> None:
    _minimo(monkeypatch, "5000", "4000")
    with pytest.raises(HTTPException) as error:
        le.exigir_minimo_inicial(MagicMock(), "001", 4, Decimal(4000), HOY)
    assert error.value.status_code == 503
    assert _codigo(error) == "CONFIGURACION_INCOMPLETA"


# --- Manejador E1-10 -------------------------------------------------------------------


@pytest.fixture
def caja(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    fila = dict(CAJA)
    llamadas: dict[str, list[Any]] = {"bloqueo": [], "maximo": []}
    monkeypatch.setattr(
        le.general,
        "definicion",
        lambda _c, clave, bloquear: llamadas["bloqueo"].append((clave, bloquear)),
    )
    monkeypatch.setattr(
        le.minimo_apertura,
        "validar_maximo",
        lambda _c, caja, hoy: llamadas["maximo"].append((caja, hoy)),
    )
    fila["_llamadas"] = llamadas
    yield fila


def _conn(fila: dict[str, Any] | None) -> MagicMock:
    conn = MagicMock()
    datos = None if fila is None else {k: v for k, v in fila.items() if k[0] != "_"}
    conn.execute.return_value.mappings.return_value.first.return_value = datos
    return conn


def test_preparar_registra_antes_y_despues_y_valida_el_minimo(
    caja: dict[str, Any],
) -> None:
    plan = le.ManejadorLimiteEfectivo().preparar(
        _conn(caja), OBJETIVO, {"limiteEfectivoCaja": "6000.00"}, HOY
    )
    assert plan.contenido == {"limiteEfectivoCaja": "6000.00"}
    assert plan.antes == {"codigoCaja": "C04", "limiteEfectivoCaja": "8000.00"}
    assert plan.despues == {"codigoCaja": "C04", "limiteEfectivoCaja": "6000.00"}
    assert caja["_llamadas"]["bloqueo"] == [("CAJ_MONTO_MINIMO_APERTURA", True)]
    [(maximo, hoy)] = caja["_llamadas"]["maximo"]
    assert (maximo.agencia, maximo.limite, hoy) == ("001", Decimal("6000.00"), HOY)


@pytest.mark.parametrize(
    ("contenido", "fila", "codigo"),
    [
        ({"limiteEfectivoCaja": "0"}, CAJA, "CONTENIDO_INVALIDO"),
        ({"limiteEfectivoCaja": "1.001"}, CAJA, "CONTENIDO_INVALIDO"),
        ({"limiteEfectivoCaja": "6000", "otro": 1}, CAJA, "CONTENIDO_INVALIDO"),
        ({"limiteEfectivoCaja": "8000"}, CAJA, "CAMBIO_INVALIDO"),
        ({"limiteEfectivoCaja": "6000"}, None, "CAJA_FISICA_NO_ENCONTRADA"),
        (
            {"limiteEfectivoCaja": "6000"},
            {**CAJA, "IdAgencia": "002"},
            "OBJETIVO_INVALIDO",
        ),
    ],
)
def test_preparar_rechaza(
    caja: dict[str, Any],
    contenido: dict[str, Any],
    fila: dict[str, Any] | None,
    codigo: str,
) -> None:
    with pytest.raises(HTTPException) as error:
        le.ManejadorLimiteEfectivo().preparar(_conn(fila), OBJETIVO, contenido, HOY)
    assert _codigo(error) == codigo


def test_version_cambia_con_el_limite_y_el_estado(caja: dict[str, Any]) -> None:
    manejador = le.ManejadorLimiteEfectivo()
    base = manejador.version(_conn(CAJA), OBJETIVO)
    assert base == manejador.version(_conn({**CAJA, "IdAgencia": "001 "}), OBJETIVO)
    otras = {
        manejador.version(_conn({**CAJA, "LimiteEfectivoCaja": None}), OBJETIVO),
        manejador.version(_conn({**CAJA, "Estado": False}), OBJETIVO),
    }
    assert base not in otras and len(otras) == 2


def test_aplicar_revalida_y_actualiza(
    caja: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.modules.parametros.service.hoy", lambda: HOY)
    conn = _conn(caja)
    le.ManejadorLimiteEfectivo().aplicar(
        conn, OBJETIVO, {"limiteEfectivoCaja": "6000.00"}, "user_x", 9
    )
    sql, params = conn.execute.call_args.args
    assert "UPDATE Caja.CajaFisica SET LimiteEfectivoCaja" in str(sql)
    assert params == {"limite": Decimal("6000.00"), "id": 4}
    assert len(caja["_llamadas"]["maximo"]) == 1


def test_aplicar_sin_parametro_del_minimo(monkeypatch: pytest.MonkeyPatch) -> None:
    def definicion(*_: Any, **__: Any) -> None:
        raise problema(404, "PARAMETRO_NO_ENCONTRADO", "x")

    monkeypatch.setattr(le.general, "definicion", definicion)
    monkeypatch.setattr(le.minimo_apertura, "validar_maximo", lambda *_: None)
    monkeypatch.setattr("app.modules.parametros.service.hoy", lambda: HOY)
    le.ManejadorLimiteEfectivo().aplicar(
        _conn(CAJA), OBJETIVO, {"limiteEfectivoCaja": "6000.00"}, "user_x", 9
    )


def test_bloqueo_propaga_otros_errores(monkeypatch: pytest.MonkeyPatch) -> None:
    def definicion(*_: Any, **__: Any) -> None:
        raise problema(503, "BD", "x")

    monkeypatch.setattr(le.general, "definicion", definicion)
    with pytest.raises(HTTPException):
        le.ManejadorLimiteEfectivo().version(_conn(CAJA), OBJETIVO)


def test_operacion_registrada_con_auditoria() -> None:
    operacion = registro_inicial().obtener("PAR-EDITAR", "CajaFisica")
    assert operacion is le.OPERACION
    assert operacion.roles_ejecucion == frozenset({"ADMIN"})
    assert operacion.permiso_aprobacion == "parametros:aprobar"
    assert operacion.tabla_auditada == "Caja.CajaFisica"
    assert not operacion.solicitud_directa


def test_objetivo_desde_la_caja() -> None:
    conn = MagicMock()
    conn.scalar.return_value = "001"
    assert le.objetivo(conn, 4) == OBJETIVO
    conn.scalar.return_value = None
    with pytest.raises(HTTPException) as error:
        le.objetivo(conn, 4)
    assert _codigo(error) == "CAJA_FISICA_NO_ENCONTRADA"


# --- Endpoint ---------------------------------------------------------------------------


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    monkeypatch.setattr(funciones, "efectivos", lambda u: funciones.resolver({}, u))
    yield crear_contexto(monkeypatch, router, roles=("ADMIN",))


RUTA = f"{BASE.rsplit('/caja', 1)[0]}/caja/cajas-fisicas/4/limite-efectivo"


def test_endpoint_encola_la_solicitud(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.caja import router as caja_router

    cola = MagicMock()
    cola.solicitar.return_value = 77
    actor = MagicMock(roles=("ADMIN",))
    ctx.app.dependency_overrides[aprobaciones.servicio] = lambda: cola
    ctx.app.dependency_overrides[aprobaciones.actual] = lambda: actor
    monkeypatch.setattr(le, "objetivo", lambda _c, id_: OBJETIVO)
    monkeypatch.setattr(caja_router, "hoy", lambda: HOY)
    alcance = MagicMock()
    monkeypatch.setattr(caja_router, "alcance_operativo", alcance)
    r = ctx.cliente.put(RUTA, json={"limiteEfectivoCaja": "6000.00"})
    assert r.status_code == 202, r.text
    assert r.json()["idSolicitud"] == 77
    args = cola.solicitar.call_args.args
    assert args[1:5] == ("PAR-EDITAR", OBJETIVO, {"limiteEfectivoCaja": "6000.00"}, HOY)
    assert alcance.call_args.args[2] == "001"
    ctx.conn.rollback.assert_called_once()


@pytest.mark.parametrize("rol", ["CAJERO", "SUPERVISOR"])
def test_endpoint_solo_admin(ctx: Contexto, rol: str) -> None:
    ctx.como(rol)
    r = ctx.cliente.put(RUTA, json={"limiteEfectivoCaja": "6000.00"})
    assert r.status_code == 403
    assert code(r) in {"SIN_PERMISO", "FORBIDDEN", "ROL_NO_AUTORIZADO"}
