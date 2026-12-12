"""D10 · Variante "todas las banderas apagadas" para pruebas de cuadre, devolución y cierre.

Los módulos que solicitan `banderas` con `pytest.mark.usefixtures` ejecutan cada prueba
con las banderas encendidas y con las consultas de E0-09 simulando un 404
FUNCION_NO_DISPONIBLE. Las rutas que cuadran, devuelven efectivo o cierran la jornada
deben funcionar en los dos casos.
"""

import sys
from collections.abc import Iterator
from unittest.mock import Mock

import pytest

from app.core.api.errors import problema

APAGADA = problema(404, "FUNCION_NO_DISPONIBLE", "La funcion no esta disponible.")


@pytest.fixture(params=["encendidas", "apagadas"])
def banderas(request, monkeypatch: pytest.MonkeyPatch) -> Iterator[Mock | None]:
    if request.param == "encendidas":
        yield None
        return
    apagada = Mock(side_effect=APAGADA)
    for nombre, modulo in list(sys.modules.items()):
        if nombre.startswith("app.") and callable(
            getattr(modulo, "verificar_funcion", None)
        ):
            monkeypatch.setattr(modulo, "verificar_funcion", apagada)
    yield apagada
