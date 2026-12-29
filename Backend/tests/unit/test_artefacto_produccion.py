"""El paquete de producción arranca y no lleva pruebas ni funciones de desarrollo (ASVS 15.2.3)."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

_RUTA = Path(__file__).resolve().parents[3] / ".github" / "empaquetar.py"
_spec = importlib.util.spec_from_file_location("empaquetar", _RUTA)
empaquetar = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(empaquetar)

_SOLO_DESARROLLO = ("/atm/simulador/", "/pruebas/", "/smoke-test", "/instrumentos-demo")


def _rutas(paquete: Path) -> set[str]:
    """Rutas que publica la aplicación importada desde el paquete, en otro proceso."""
    codigo = (
        "import json, app.main as m\n"
        "def r(rs, p=''):\n"
        "    for x in rs:\n"
        "        o = getattr(x, 'original_router', None)\n"
        "        if o: yield from r(o.routes, p + x.include_context.prefix)\n"
        "        else: yield p + x.path\n"
        "print(json.dumps(sorted(r(m.app.routes))))"
    )
    salida = subprocess.run(
        [sys.executable, "-c", codigo],
        cwd=paquete,
        env={**os.environ, "APP_ENV": "production", "PYTHONPATH": str(paquete)},
        capture_output=True,
        text=True,
        check=True,
    )
    return set(json.loads(salida.stdout.splitlines()[-1]))


def _de_desarrollo(rutas: set[str]) -> set[str]:
    return {r for r in rutas if any(marca in r for marca in _SOLO_DESARROLLO)}


def test_paquete_de_produccion_sin_funciones_de_desarrollo(tmp_path):
    paquete = tmp_path / "paquete"
    empaquetar.empaquetar(paquete, produccion=True)

    assert empaquetar.problemas(paquete) == []
    rutas = _rutas(paquete)
    assert "/api/v1/auth/me" in rutas
    assert _de_desarrollo(rutas) == set()


def test_el_control_detecta_lo_que_sobra(tmp_path):
    paquete = tmp_path / "paquete"
    empaquetar.empaquetar(paquete, produccion=False)
    (paquete / "app" / "tests").mkdir()
    (paquete / "app" / "tests" / "x.py").write_text("")

    malos = empaquetar.problemas(paquete)
    assert "app/tests/x.py" in malos
    assert "app/smoke_test.py" in malos
    # El paquete de desarrollo sí publica los simuladores
    assert _de_desarrollo(_rutas(paquete))
