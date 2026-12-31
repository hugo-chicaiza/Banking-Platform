"""Exigencia de aprobación fija para probar lo demás sin configuración de crédito."""

import pytest

from app.modules.creditos import niveles


def fijar(monkeypatch: pytest.MonkeyPatch, nivel: int = 3, votos: int = 2) -> None:
    monkeypatch.setattr(niveles, "exigir", lambda *_: niveles.Exigencia(nivel, votos))
    # Sin aprobadores configurados: cuenta el nivel del rol
    monkeypatch.setattr(niveles, "_aprobadores", lambda *_: None)
