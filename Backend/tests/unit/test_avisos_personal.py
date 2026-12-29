from datetime import datetime
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.core.database import entidad
from app.modules.auth import avisos_personal as avisos
from app.modules.notificaciones import modelos


def test_sin_not_conserva_pendientes(monkeypatch):
    monkeypatch.setattr(avisos, "find_spec", lambda _: None)
    monkeypatch.setattr(avisos, "get_engine", Mock(side_effect=AssertionError))
    with entidad.en_entidad(entidad.Entidad(1)):
        assert avisos.enviar_pendientes() == 0


# REQ asvs 6.3.5
# REQ asvs 6.3.7
@pytest.mark.parametrize("tipo", ["Bloqueo", "Factor", "Datos", "Intento"])
def test_contrato_not(monkeypatch, tipo):
    servicio = MagicMock()
    servicio.encolar.side_effect = [HTTPException(409), 22]
    motor = MagicMock()
    monkeypatch.setattr(avisos, "find_spec", lambda _: True)
    monkeypatch.setattr(
        avisos,
        "import_module",
        lambda nombre: servicio if nombre.endswith(".service") else modelos,
    )
    monkeypatch.setattr(avisos, "get_engine", lambda _: motor)
    aviso = avisos.AvisoPersonal(2, "event_x", 7, tipo, datetime(2026, 12, 28))
    monkeypatch.setattr(avisos, "pendientes", lambda *_: [aviso])
    confirmar = Mock(return_value=True)
    monkeypatch.setattr(avisos, "confirmar_encolado", confirmar)
    with entidad.en_entidad(entidad.Entidad(1)), pytest.raises(ValueError):
        avisos.enviar_pendientes()
    destino = entidad.Entidad(2)
    with entidad.en_entidad(destino):
        assert avisos.enviar_pendientes() == 1
        confirmar.assert_not_called()
        servicio.despachar.assert_not_called()
        assert avisos.enviar_pendientes() == 0
        uno, dos = [llamada.args[1] for llamada in servicio.encolar.call_args_list]
        assert uno == dos and uno.clave.startswith("SEG:2:")
        assert uno.id_usuario == 7 and uno.categoria == "SEGURIDAD"
        assert "event_x" not in uno.texto
        confirmar.assert_called_once()
        servicio.despachar.assert_called_once_with(destino, 22)
