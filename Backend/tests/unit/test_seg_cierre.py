from datetime import time
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones import servicio
from app.modules.auditoria import service
from app.modules.seguridad import politicas


@pytest.mark.parametrize("sujeto,interno", [("solicitante", 99), ("otra", 20)])
def test_retiro_no_admite_firma_propia(monkeypatch, sujeto, interno):
    motor = MagicMock()
    actor = Mock(sujeto=sujeto, id_interno=interno)
    monkeypatch.setattr(
        servicio.repo,
        "obtener",
        lambda *a: {
            "IdAgencia": "001",
            "SolicitadoPor": "solicitante",
            "IdInternoSolicitante": 20,
            "TipoObjetivo": "Retiro",
        },
    )
    with pytest.raises(HTTPException) as exc:
        servicio.Servicio.aprobar(motor, actor, 15, None, Mock())
    assert exc.value.status_code == 403 and "APROBADOR_ES_SOLICITANTE" in str(
        exc.value.detail
    )
    motor._intento_propio.assert_called_once()
    motor.registro.obtener.assert_not_called()


def test_campo_en_todas_las_filas():
    datos = [{"secreto": "una"}, {"datos": {"secreto": "dos"}}]
    assert politicas.campos(datos, {"secreto"}, ocultar=True)
    assert datos == [{"secreto": None}, {"datos": {"secreto": None}}]


def test_denegar_horario_y_escritura(monkeypatch):
    monkeypatch.setattr(politicas, "id_actual", lambda: 1)
    usuario = Mock(roles=["CAJERO"])
    request = Mock(method="PATCH", _json={"montoMaximo": 100})
    conn = Mock()
    conn.execute.side_effect = [
        [("CAJERO", 0, time(8), time(10))],
        [],
        [("CAJERO", "monto_maximo", True, False)],
    ]
    for codigo in ["FUERA_HORARIO", "CAMPO_RESTRINGIDO"]:
        with pytest.raises(HTTPException) as exc:
            politicas.aplicar(conn, request, usuario, "tarjetas.emitir")
        assert codigo in str(exc.value.detail)


def test_busqueda_ajena_no_se_convierte_en_busqueda_global(monkeypatch):
    from app.core.database import entidad

    monkeypatch.setattr(entidad, "id_actual", lambda: 2)
    conn = Mock()
    conn.execute.return_value = []
    assert service._con_historial(conn, {"cedula": "0101010101"})["_objetivos"] == "[]"
    assert conn.execute.call_args.args[1]["e"] == 2
