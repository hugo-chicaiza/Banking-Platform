"""Regla de excepciones de dependencias (.github/plazos.py), sin red."""

import runpy
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

_RUTA = Path(__file__).resolve().parents[3] / ".github" / "plazos.py"
plazos = SimpleNamespace(**runpy.run_path(str(_RUTA)))

HOY = date(2026, 12, 29)
ID = "GHSA-2222-3333-4444"


def _buscar(_identificador):
    return date(2026, 12, 9), "alta"


def _entrada(vence="2027-01-08", notas="#12 severidad=alta sin parche"):
    return [{ID: {"active": True, "expiry": vence, "notes": notas}}]


def test_excepcion_dentro_del_plazo_vale_aunque_no_haya_parche():
    assert plazos.excepciones(_entrada(), HOY, _buscar) == ([ID], [])


@pytest.mark.parametrize(
    "entradas",
    [
        _entrada(vence="2026-12-28"),  # vencida
        _entrada(vence="2027-01-09"),  # más allá de publicación + 30 días
        _entrada(notas="severidad=alta"),  # sin issue
        _entrada(notas="#12"),  # sin severidad
        _entrada(vence="pronto"),
        _entrada(notas="#12 severidad=media"),  # rebaja la del aviso
        [ID],  # formato sin datos
    ],
)
def test_excepcion_que_bloquea(entradas):
    validas, problemas = plazos.excepciones(entradas, HOY, _buscar)
    assert validas == [] and problemas


@pytest.mark.parametrize(
    ("severidad", "bloquea"), [("high", False), ("critical", True)]
)
def test_aviso_de_npm_segun_su_plazo(severidad, bloquea):
    informe = {
        "vulnerabilities": {
            "x": {"via": [{"url": f"x/{ID}", "severity": severidad, "name": "x"}, "y"]}
        }
    }
    assert bool(plazos.vencidos(informe, HOY, _buscar)) is bloquea
