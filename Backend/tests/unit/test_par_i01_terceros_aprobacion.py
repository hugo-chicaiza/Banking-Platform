"""PAR-I01 · El tipo de cooperativa y la autorización de terceros los aprueban dos personas."""

from datetime import date
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.registro import Objetivo
from app.modules.organizacion import aprobacion, repository, service
from app.modules.organizacion.schemas import EntidadUpdate

OBJETIVO = Objetivo("OperacionTerceros", "1", None)
ACTUAL = {
    "id_entidad": 1,
    "tipo_cooperativa": "Abierta",
    "referencia_autorizacion_terceros": None,
}


def _contenido(**cambios: object) -> dict[str, object]:
    return {
        "tipoCooperativa": "Abierta",
        "referenciaAutorizacionTerceros": "SEPS-AUT-1",
        "motivo": "Resolución recibida",
        "actor": 7,
        **cambios,
    }


@pytest.fixture(autouse=True)
def _entidad(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repository, "obtener_entidad", lambda *_, **__: dict(ACTUAL))


def test_muestra_al_aprobador_lo_que_rige_y_lo_pedido() -> None:
    plan = aprobacion.OperacionTerceros().preparar(
        MagicMock(), OBJETIVO, _contenido(), date(2026, 12, 29)
    )
    assert plan.antes["referenciaAutorizacionTerceros"] is None
    assert plan.despues["referenciaAutorizacionTerceros"] == "SEPS-AUT-1"
    assert plan.despues["motivo"] == "Resolución recibida"


@pytest.mark.parametrize(
    "contenido, objetivo, codigo",
    [
        (_contenido(referenciaAutorizacionTerceros=None), OBJETIVO, "SIN_CAMBIOS"),
        (
            _contenido(),
            Objetivo("OperacionTerceros", "2", None),
            "ENTIDAD_NO_ENCONTRADA",
        ),
    ],
)
def test_rechaza_la_solicitud(
    contenido: dict[str, object], objetivo: Objetivo, codigo: str
) -> None:
    with pytest.raises(HTTPException) as error:
        aprobacion.OperacionTerceros().preparar(
            MagicMock(), objetivo, contenido, date(2026, 12, 29)
        )
    assert codigo in str(error.value.detail)


def test_al_aprobar_guarda_solo_los_dos_campos(monkeypatch: pytest.MonkeyPatch) -> None:
    guardar = MagicMock()
    monkeypatch.setattr(repository, "actualizar_entidad", guardar)
    aprobacion.OperacionTerceros().aplicar(MagicMock(), OBJETIVO, _contenido(), "x", 9)
    assert guardar.call_args.args[1:] == (
        {
            "tipo_cooperativa": "Abierta",
            "referencia_autorizacion_terceros": "SEPS-AUT-1",
        },
        7,
    )


@pytest.mark.parametrize(
    "cambio",
    [{"tipoCooperativa": "Cerrada"}, {"referenciaAutorizacionTerceros": "SEPS-AUT-1"}],
)
def test_la_edicion_directa_ya_no_los_cambia(
    monkeypatch: pytest.MonkeyPatch, cambio: dict[str, str]
) -> None:
    actual = MagicMock(
        tipo_cooperativa="Abierta", referencia_autorizacion_terceros=None
    )
    monkeypatch.setattr(service, "obtener_entidad", lambda *_, **__: actual)
    guardar = MagicMock()
    monkeypatch.setattr(repository, "actualizar_entidad", guardar)
    with pytest.raises(HTTPException) as error:
        service.editar_entidad(MagicMock(), EntidadUpdate.model_validate(cambio), 7)
    assert "REQUIERE_APROBACION" in str(error.value.detail)
    guardar.assert_not_called()
