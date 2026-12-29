"""El pipeline bloquea un hallazgo alto de ZAP y un escaneo que no corrió (.github/verificar_zap.py)."""

import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

_RUTA = Path(__file__).resolve().parents[3] / ".github" / "verificar_zap.py"
verificar = SimpleNamespace(**runpy.run_path(str(_RUTA)))

API = "http://localhost:8471"


def _informe(riesgo: str) -> dict:
    return {"site": [{"@name": API, "alerts": [{"alert": "x", "riskcode": riesgo}]}]}


def test_un_aviso_medio_pasa():
    assert verificar.problemas(_informe("2"), API) == []


@pytest.mark.parametrize(
    "informe",
    [
        _informe("3"),
        {},
        {"site": []},
        {"site": [{"@name": API, "alerts": [{"alert": "sin riskcode"}]}]},
    ],
)
def test_bloquea(informe):
    assert verificar.problemas(informe, API)
