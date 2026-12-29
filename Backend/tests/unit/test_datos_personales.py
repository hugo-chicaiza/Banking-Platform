"""Control de datos personales del pipeline (.github/datos_personales.py).

Los números se arman al ejecutar: escritos enteros, el propio control los marcaría.
"""

import importlib.util
from pathlib import Path

import pytest

_RUTA = Path(__file__).resolve().parents[3] / ".github" / "datos_personales.py"
_spec = importlib.util.spec_from_file_location("datos_personales", _RUTA)
control = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(control)


def _cedula(cuerpo: str) -> str:
    return next(cuerpo + str(d) for d in range(10) if control.cedula(cuerpo + str(d)))


def _tarjeta(cuerpo: str) -> str:
    return next(cuerpo + str(d) for d in range(10) if control.luhn(cuerpo + str(d)))


CEDULA = _cedula("17" + "1234567")
TARJETA = _tarjeta("4" + "53201511283036"[:14])


@pytest.mark.parametrize(
    "linea",
    [
        f'cedula = "{CEDULA}"',
        f"ruc: {CEDULA}001",
        f"socio {CEDULA[:9]}-{CEDULA[9]}.",
        f"PAN={TARJETA}",
        "tarjeta " + " ".join(TARJETA[i : i + 4] for i in range(0, 16, 4)),
    ],
)
def test_marca_el_dato(linea):
    assert list(control.hallazgos(linea))


@pytest.mark.parametrize(
    "linea",
    [
        f'cedula = "99{CEDULA[2:]}"',  # provincia inexistente: la convención sintética
        f"cedula = {CEDULA[:9]}{(int(CEDULA[9]) + 1) % 10}",  # dígito verificador malo
        f'cedula = "{CEDULA}"  # {control.MARCA}',
        "PAN=" + "4" + "1" * 15,  # número de prueba de la marca
        f"sha-{CEDULA}abc",
        f"monto = 1.{CEDULA}",
        "cuenta = 0000000000",
    ],
)
def test_no_marca(linea):
    assert not list(control.hallazgos(linea))


def test_solo_lee_las_lineas_agregadas():
    diff = (
        "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +7,2 @@\n-vieja\n+una\n+++ dos\n"
        "diff --git a/package-lock.json b/package-lock.json\n+++ b/package-lock.json\n@@ -0,0 +1 @@\n+tres\n"
    )
    assert list(control.agregadas(diff)) == [("x.py", 7, "una"), ("x.py", 8, "++ dos")]
