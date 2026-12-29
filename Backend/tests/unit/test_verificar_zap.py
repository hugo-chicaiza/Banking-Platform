"""El pipeline bloquea un hallazgo alto de ZAP y un escaneo que no corrió (.github/verificar_zap.py)."""

import importlib.util
from pathlib import Path

import pytest

_RUTA = Path(__file__).resolve().parents[3] / ".github" / "verificar_zap.py"
_spec = importlib.util.spec_from_file_location("verificar_zap", _RUTA)
verificar = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verificar)

API = "http://localhost:8471"


def _informe(riesgo: str) -> dict:
    return {"site": [{"@name": API, "alerts": [{"alert": "x", "riskcode": riesgo}]}]}


def test_un_aviso_medio_pasa():
    assert verificar.problemas(_informe("2"), API) == []


@pytest.mark.parametrize(
    "informe", [_informe("3"), {}, {"site": []}, _informe("0") | {"site": []}]
)
def test_bloquea(informe):
    assert verificar.problemas(informe, API)
