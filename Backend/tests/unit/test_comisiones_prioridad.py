"""E7-05: selección de la regla de exoneración por Prioridad (sin base de datos)."""

from datetime import datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.modules.parametros import service


def _regla(id_: int, codigo: str, prioridad: int, **alcance):
    base = {
        "id_exoneracion": id_,
        "codigo": codigo,
        "prioridad": prioridad,
        "estado": "A",
        "porcentaje_exonerado": Decimal(100),
        "operaciones_gratis_mes": None,
        "vigencia_desde": datetime(2026, 1, 1).date(),
        "vigencia_hasta": None,
        "id_producto": None,
        "id_sub_producto": None,
        "tipo_cliente": None,
    }
    return {**base, **alcance}


def _calcular(monkeypatch, reglas):
    repo = service.repo
    monkeypatch.setattr(
        repo,
        "contexto_cuenta",
        lambda *_: {"id_sub_producto": 1, "id_producto": 1, "tipo_cliente": "Natural"},
    )
    monkeypatch.setattr(repo, "operaciones_previas", lambda *_: 0)
    monkeypatch.setattr(
        repo,
        "tarifas_vigentes",
        lambda *_: [
            {
                "id_comision": 1,
                "tipo_calculo": "Fijo",
                "valor": Decimal("0.45"),
                "monto_minimo": None,
                "monto_maximo": None,
            }
        ],
    )
    monkeypatch.setattr(repo, "listar_exoneraciones", lambda *_: reglas)
    return service.comision(
        None,  # type: ignore[arg-type]
        "Retiro",
        2,
        1,
        datetime(2026, 12, 15, 10),
        monto_operacion=Decimal(40),
    )[0]


def test_menor_prioridad_gana_aunque_otra_sea_mas_especifica(monkeypatch):
    cobro = _calcular(
        monkeypatch,
        [_regla(1, "GENERAL", 10), _regla(2, "SUBPRODUCTO", 50, id_sub_producto=1)],
    )
    assert cobro.id_exoneracion == 1 and cobro.codigo_exoneracion == "GENERAL"
    assert cobro.monto_cobrar == Decimal("0.00")


def test_misma_prioridad_desempata_por_especificidad(monkeypatch):
    cobro = _calcular(
        monkeypatch,
        [_regla(1, "GENERAL", 100), _regla(2, "SUBPRODUCTO", 100, id_sub_producto=1)],
    )
    assert cobro.codigo_exoneracion == "SUBPRODUCTO"


def test_misma_prioridad_y_alcance_es_ambigua(monkeypatch):
    with pytest.raises(HTTPException) as e:
        _calcular(monkeypatch, [_regla(1, "A", 100), _regla(2, "B", 100)])
    assert e.value.status_code == 409


def test_sin_regla_cobra_y_no_trae_codigo(monkeypatch):
    cobro = _calcular(monkeypatch, [])
    assert cobro.monto_cobrar == Decimal("0.45") and cobro.codigo_exoneracion is None
