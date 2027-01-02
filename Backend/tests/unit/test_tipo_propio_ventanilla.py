"""PAR-I04 (#872): depósito y retiro hechos con un tipo de transacción propio."""

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.caja import aprobacion_monetaria, schemas
from app.modules.caja.router import router
from app.modules.transacciones import repository as trx_repo
from app.modules.transacciones import tipos_propios
from tests.caja_contexto import BASE, TRANSACCION, Contexto, code, crear_contexto
from tests.caja_ventanilla import (
    CUERPO_DEPOSITO,
    PRESENTANTE,
    DependenciasFalsas,
    preparar_ventanilla,
)

DEPOSITOS = f"{BASE}/jornadas/55/depositos"
PROPIO = {"codigoTipoPropio": "DEP_REMESA"}
TIPO = tipos_propios.TipoPropio("DEP_REMESA", "Depósito de remesas")


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    yield crear_contexto(monkeypatch, router)


@pytest.fixture
def deps(ctx: Contexto) -> DependenciasFalsas:
    return preparar_ventanilla(ctx)


@pytest.fixture
def reglas(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    exigir, registrar = Mock(return_value=TIPO), Mock()
    monkeypatch.setattr(tipos_propios, "exigir_utilizable", exigir)
    monkeypatch.setattr(tipos_propios, "registrar", registrar)
    return SimpleNamespace(exigir=exigir, registrar=registrar)


def test_deposito_con_tipo_propio_contabiliza_el_tipo_base(
    ctx: Contexto, deps: DependenciasFalsas, reglas: SimpleNamespace
) -> None:
    r = ctx.cliente.post(DEPOSITOS, json={**CUERPO_DEPOSITO, **PROPIO})
    assert r.status_code == 201, r.text
    assert r.json()["nombreTipoPropio"] == "Depósito de remesas"
    reglas.exigir.assert_called_once_with(ctx.conn, "DEP_REMESA", "Deposito", 4, 501)
    reglas.registrar.assert_called_once()
    assert reglas.registrar.call_args.args[2] == TIPO
    assert [a.tipo_transaccion for a in deps.asientos] == ["Deposito"]


def test_sin_tipo_propio_nada_cambia(
    ctx: Contexto, deps: DependenciasFalsas, reglas: SimpleNamespace
) -> None:
    r = ctx.cliente.post(DEPOSITOS, json=CUERPO_DEPOSITO)
    assert r.status_code == 201, r.text
    assert "nombreTipoPropio" not in r.json()
    reglas.exigir.assert_not_called()
    reglas.registrar.assert_not_called()
    # Un reintento guardado antes de este campo conserva la misma huella.
    datos = schemas.DepositoVentanilla.model_validate(CUERPO_DEPOSITO)
    assert "codigo_tipo_propio" not in schemas.peticion_estable(datos)
    con_tipo = schemas.DepositoVentanilla.model_validate({**CUERPO_DEPOSITO, **PROPIO})
    assert schemas.peticion_estable(con_tipo)["codigo_tipo_propio"] == "DEP_REMESA"


def test_tipo_no_disponible_no_registra(
    ctx: Contexto, deps: DependenciasFalsas, reglas: SimpleNamespace
) -> None:
    reglas.exigir.side_effect = HTTPException(
        422, {"code": "TIPO_PROPIO_NO_DISPONIBLE"}
    )
    r = ctx.cliente.post(DEPOSITOS, json={**CUERPO_DEPOSITO, **PROPIO})
    assert (r.status_code, code(r)) == (422, "TIPO_PROPIO_NO_DISPONIBLE")
    assert not deps.asientos and not ctx.llamadas.get("insertar_transaccion")
    reglas.registrar.assert_not_called()


def test_repeticion_conserva_el_nombre_de_ese_dia(
    ctx: Contexto,
    deps: DependenciasFalsas,
    reglas: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    viejo = tipos_propios.TipoPropio("DEP_REMESA", "Remesas del exterior")
    monkeypatch.setattr(tipos_propios, "de_transaccion", Mock(return_value=viejo))
    ctx.fake("buscar_por_clave", TRANSACCION, trx_repo)
    r = ctx.cliente.post(DEPOSITOS, json={**CUERPO_DEPOSITO, **PROPIO})
    assert r.status_code == 200, r.text
    assert r.json()["nombreTipoPropio"] == "Remesas del exterior"
    reglas.registrar.assert_not_called()


def test_prevalidacion_aplica_las_mismas_reglas(
    ctx: Contexto, deps: DependenciasFalsas, reglas: SimpleNamespace
) -> None:
    cuerpo = {k: v for k, v in CUERPO_DEPOSITO.items() if k != "registroUnico"}
    ruta = f"{BASE}/jornadas/55/operaciones/prevalidacion"
    r = ctx.cliente.post(ruta, json={"tipo": "Deposito", **cuerpo, **PROPIO})
    assert r.status_code == 200, r.text
    reglas.exigir.assert_called_once()
    reglas.registrar.assert_not_called()
    aporte = ctx.cliente.post(
        ruta, json={"tipo": "Aporte_Certificado", **cuerpo, **PROPIO}
    )
    assert aporte.status_code == 400


@pytest.mark.parametrize(
    ("modelo", "extra"),
    [
        (schemas.AporteVentanilla, {}),
        (schemas.RetiroVentanilla, {**PRESENTANTE, "idRedencion": 8}),
        (
            schemas.TransferenciaVentanilla,
            {**PRESENTANTE, "numeroCuentaDestino": "0001", "desglose": None},
        ),
    ],
)
def test_solo_deposito_y_retiro_admiten_tipo_propio(
    modelo: Any, extra: dict[str, Any]
) -> None:
    cuerpo = {**CUERPO_DEPOSITO, **extra}
    modelo.model_validate(cuerpo)
    with pytest.raises(ValidationError, match="no admite un tipo de transacción"):
        modelo.model_validate({**cuerpo, **PROPIO})
    visibles = modelo.model_json_schema()["properties"]
    assert ("codigoTipoPropio" in visibles) == (modelo is schemas.RetiroVentanilla)


@pytest.mark.parametrize(
    ("fila", "codigo"),
    [
        (None, "TIPO_PROPIO_NO_DISPONIBLE"),
        ({"Estado": "I"}, "TIPO_PROPIO_NO_DISPONIBLE"),
        ({"CodigoTipoBase": "Retiro"}, "TIPO_PROPIO_NO_DISPONIBLE"),
        ({"EnCanal": 0}, "TIPO_PROPIO_NO_PERMITIDO_EN_CANAL"),
        ({"AdmiteProducto": 0}, "TIPO_PROPIO_NO_ADMITE_PRODUCTO"),
        ({}, None),
    ],
)
def test_reglas_de_uso(fila: dict[str, Any] | None, codigo: str | None) -> None:
    conn = MagicMock()
    vigente = {
        "Codigo": "DEP_REMESA",
        "Nombre": "Depósito de remesas",
        "CodigoTipoBase": "Deposito",
        "Estado": "A",
        "EnCanal": 1,
        "AdmiteProducto": 1,
    }
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = (
        None if fila is None else vigente | fila
    )
    if codigo is None:
        assert (
            tipos_propios.exigir_utilizable(conn, "dep_remesa", "Deposito", 4, 501)
            == TIPO
        )
        return
    with pytest.raises(HTTPException) as error:
        tipos_propios.exigir_utilizable(conn, "DEP_REMESA", "Deposito", 4, 501)
    assert error.value.detail["code"] == codigo  # type: ignore[index]


def test_el_aprobador_ve_el_tipo_propio() -> None:
    contenido = {
        "tipo": "Deposito",
        "peticion": {"id_cuenta": 501, "monto": "150.00"},
    }
    objetivo: Any = SimpleNamespace(id="55:clave")
    hoy: Any = None
    operacion = aprobacion_monetaria.Monetaria()
    sin_tipo = operacion.preparar(MagicMock(), objetivo, contenido, hoy)
    assert "tipoPropio" not in sin_tipo.despues
    contenido["peticion"]["codigo_tipo_propio"] = "DEP_REMESA"  # type: ignore[index]
    plan = operacion.preparar(MagicMock(), objetivo, contenido, hoy)
    assert plan.despues["tipoPropio"] == "DEP_REMESA"


def test_tipos_que_admite_la_cuenta(ctx: Contexto) -> None:
    ctx.conn.execute.return_value.mappings.return_value = [
        {
            "Codigo": "DEP_REMESA",
            "Nombre": "Depósito de remesas",
            "CodigoTipoBase": "Deposito",
        }
    ]
    ruta = f"{BASE}/cuentas/501/tipos-propios"
    r = ctx.cliente.get(ruta)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.json() == [
        {
            "codigo": "DEP_REMESA",
            "nombre": "Depósito de remesas",
            "tipoBase": "Deposito",
        }
    ]
    assert ctx.conn.execute.call_args.args[1] == {"cuenta": 501, "canal": "VENT"}
    assert ctx.como("ADMIN", id_interno=1).cliente.get(ruta).status_code == 403
