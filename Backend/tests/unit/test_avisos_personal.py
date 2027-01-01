from datetime import datetime
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.core.database import entidad
from app.modules.auth import avisos_personal as avisos


def test_sin_entidad_no_lee_pendientes(monkeypatch):
    monkeypatch.setattr(avisos, "get_engine", Mock(side_effect=AssertionError))
    monkeypatch.setattr(avisos, "actual", lambda: None)
    assert avisos.enviar_pendientes() == 0


# REQ asvs 6.3.5
# REQ asvs 6.3.7
@pytest.mark.parametrize("tipo", sorted(avisos._MENSAJES) + ["Datos"])
def test_un_fallo_conserva_el_pendiente_y_repite_la_misma_clave(monkeypatch, tipo):
    guardar = Mock(side_effect=[HTTPException(503), None])
    monkeypatch.setattr(avisos.eventos, "acceso_personal", guardar)
    monkeypatch.setattr(avisos, "get_engine", lambda _: MagicMock())
    aviso = avisos.AvisoPersonal(2, "event_x", 7, tipo, datetime(2026, 12, 29, 3, 30))
    monkeypatch.setattr(avisos, "pendientes", lambda *_: [aviso])
    confirmar = Mock(return_value=True)
    monkeypatch.setattr(avisos, "confirmar_encolado", confirmar)
    with entidad.en_entidad(entidad.Entidad(1)), pytest.raises(ValueError):
        avisos.enviar_pendientes()
    with entidad.en_entidad(entidad.Entidad(2)):
        assert avisos.enviar_pendientes() == 1
        confirmar.assert_not_called()
        assert avisos.enviar_pendientes() == 0
    confirmar.assert_called_once()
    uno, dos = (llamada.args[1:] for llamada in guardar.call_args_list)
    assert uno == dos
    clave, hecho, usuario = uno
    assert clave.startswith("SEG:2:") and usuario == 7
    # Hora de Ecuador, no UTC
    assert "28/12/2026 a las 22:30" in hecho and "event_x" not in hecho
