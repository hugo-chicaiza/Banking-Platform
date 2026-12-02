from unittest.mock import MagicMock

import pytest

from app.core.documentos.servicio import AlmacenamientoNoDisponible
from app.modules.creditos import recuperar_planes


@pytest.mark.parametrize(
    ("publicado", "falla"), [(False, False), (True, False), (False, True)]
)
def test_recuperacion_conserva_publicados_y_reintenta_fallos(
    monkeypatch, publicado, falla
):
    motor = MagicMock()
    lectura = motor.connect.return_value.__enter__.return_value
    lectura.execute.return_value.all.return_value = [(17, "a" * 32)]
    transaccion = motor.begin.return_value.__enter__.return_value
    transaccion.execute.return_value.scalar.side_effect = [1, int(publicado)]
    documentos = MagicMock()
    if falla:
        documentos.eliminar.side_effect = AlmacenamientoNoDisponible()
    monkeypatch.setattr(recuperar_planes, "get_engine", lambda _: motor)
    monkeypatch.setattr(recuperar_planes, "obtener_servicio", lambda: documentos)

    if falla:
        with pytest.raises(AlmacenamientoNoDisponible):
            recuperar_planes.recuperar()
    else:
        assert recuperar_planes.recuperar() == 1

    consultas = [
        str(consulta.args[0]) for consulta in transaccion.execute.call_args_list
    ]
    assert "WITH(UPDLOCK,HOLDLOCK)" in consultas[0]
    assert "Credito.CreditoFirmaSolicitud" in consultas[2]
    assert (
        any("DELETE FROM Credito.CreditoPlanPendiente" in sql for sql in consultas)
        is not falla
    )
    if publicado:
        documentos.eliminar.assert_not_called()
    else:
        documentos.eliminar.assert_called_once_with("a" * 32, estricto=True)
