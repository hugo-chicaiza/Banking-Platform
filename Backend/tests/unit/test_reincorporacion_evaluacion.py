"""La reincorporación aprobada deja habilitada una nueva evaluación de riesgo."""

from unittest.mock import MagicMock

import pytest

from app.modules.clientes import aprobacion_reincorporacion as reincorporacion
from app.modules.clientes import repository


@pytest.fixture
def registrar(monkeypatch):
    registrar = MagicMock()
    monkeypatch.setattr(repository, "registrar_reevaluacion_riesgo", registrar)
    return registrar


def _estado(monkeypatch, evaluado: bool, id_apertura: int | None) -> None:
    monkeypatch.setattr(
        repository,
        "estado_evaluacion_riesgo",
        lambda conn, id_cliente: {"evaluado": evaluado, "id_apertura": id_apertura},
    )


def test_cliente_ya_evaluado_recibe_un_turno_con_la_solicitud(monkeypatch, registrar):
    _estado(monkeypatch, evaluado=True, id_apertura=None)
    conn = MagicMock()

    assert reincorporacion.habilitar_evaluacion_reincorporado(conn, 43, 87, 8)

    registrar.assert_called_once_with(
        conn,
        43,
        motivo="Reincorporación (solicitud 87)",
        solicitado_por=8,
        id_solicitud=87,
    )


@pytest.mark.parametrize(
    ("evaluado", "id_apertura"),
    [
        (False, None),  # la primera evaluación es libre
        (True, 5),  # ya hay una apertura sin usar: nunca dos a la vez
    ],
)
def test_sin_turno_usado_o_con_apertura_abierta_no_abre_otra(
    monkeypatch, registrar, evaluado, id_apertura
):
    _estado(monkeypatch, evaluado=evaluado, id_apertura=id_apertura)

    assert not reincorporacion.habilitar_evaluacion_reincorporado(
        MagicMock(), 43, 87, 8
    )
    registrar.assert_not_called()
