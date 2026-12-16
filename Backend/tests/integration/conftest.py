import pytest


@pytest.fixture(autouse=True)
def _contabilidad_iniciada(monkeypatch):
    """Los laboratorios SQL parten de una base sin asiento de apertura (#386) y prueban
    otras operaciones: se dan por iniciados. El control se prueba en
    tests/unit/test_apertura_contable.py."""
    from app.modules.contabilidad import repository

    monkeypatch.setattr(repository, "estado_apertura", lambda conn, p: (True, False))
