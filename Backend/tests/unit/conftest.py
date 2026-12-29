import pytest

from app.modules.auth import agencias


@pytest.fixture(autouse=True)
def _agencia_matriz_de_prueba(monkeypatch):
    monkeypatch.setattr(agencias, "es_matriz_activa", lambda agencia: agencia == "001")


@pytest.fixture(autouse=True)
def almacen_exportaciones(monkeypatch):
    """En pruebas unitarias se sustituye solo la persistencia de SEG-032."""
    from functools import cache
    from unittest.mock import MagicMock

    from app.core.security import exportaciones

    @cache
    def motor(base):
        assert base == "seguridad"
        db = MagicMock()
        conn = db.begin.return_value.__enter__.return_value
        conn.execute.return_value.one.return_value = (0, False)
        conn.execute.return_value.mappings.return_value.first.return_value = None
        return db

    monkeypatch.setattr(exportaciones, "get_engine", motor)
    monkeypatch.setattr(
        exportaciones,
        "registrar_en_transaccion",
        lambda conn, evento: conn.registrar(evento),
    )
    return motor


@pytest.fixture
def reserva_exportacion_local(almacen_exportaciones):
    return almacen_exportaciones("seguridad").begin.return_value.__enter__.return_value
