from datetime import datetime
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest

from app.modules.transacciones import nucleo, repository


@pytest.mark.parametrize(("hora", "fila"), [(8, None), (17, 1), (18, 1)])
def test_horario_usa_reloj_de_la_operacion_entidad_y_limites(hora, fila):
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = fila
    ahora = datetime(2026, 12, 28, hora)
    assert repository.canal_fuera_de_horario(conn, 3, ahora) == (fila == 1)
    consulta, params = conn.execute.call_args.args
    assert params == {"canal": 3, "dia": 1, "minuto": hora * 60}
    assert "SESSION_CONTEXT(N'IdEntidad')" in str(consulta)
    assert "AbreMinuto IS NULL" in str(consulta)
    assert ":minuto<AbreMinuto OR :minuto>=CierraMinuto" in str(consulta)


@pytest.mark.parametrize("prevalidacion", [False, True])
def test_fuera_de_horario_no_aplica_activacion_ni_autorizacion(
    monkeypatch, prevalidacion
):
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = 1
    adaptador = Mock(spec=nucleo.AdaptadorCanal)
    adaptador.bloquear_contexto.return_value = None
    adaptador.cuentas_relacionadas.return_value = ()
    peticion = nucleo.Peticion(Mock(), 7, "ip", "clave", b"huella")
    peticion.fecha_hora = datetime(2026, 12, 28, 18)
    monkeypatch.setattr(nucleo, "fecha_contable", lambda *_: 7)
    monkeypatch.setattr(nucleo, "fijar_fecha_contable", lambda *_: 7)
    monkeypatch.setattr(nucleo, "tipo_configurado", lambda *_: {"Naturaleza": "C"})
    monkeypatch.setattr(nucleo.cuentas_repo, "obtener_titular_cuenta", lambda *_: None)
    monkeypatch.setattr(
        repository, "obtener_cuenta", lambda *_: {"Estado": "PendienteDeposito"}
    )
    activar = Mock()
    autorizar = Mock()
    monkeypatch.setattr(nucleo, "activar_si_corresponde", activar)
    monkeypatch.setattr(nucleo, "autorizar", autorizar)

    with pytest.raises(nucleo.Rechazo) as rechazo:
        nucleo._validar(
            conn,
            adaptador,
            peticion,
            "Deposito",
            3,
            8,
            Decimal("15.00"),
            prevalidacion=prevalidacion,
        )

    assert rechazo.value.error.status_code == 409
    detalle = cast(object, rechazo.value.error.detail)
    assert isinstance(detalle, dict)
    assert detalle["code"] == "CANAL_FUERA_DE_HORARIO"
    assert rechazo.value.codigo == "05"
    adaptador.validar.assert_not_called()
    activar.assert_not_called()
    autorizar.assert_not_called()
