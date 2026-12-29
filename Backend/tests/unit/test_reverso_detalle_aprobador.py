"""El aprobador del reverso ve motivo, operación original y piezas (pendiente del frontend).

Antes la ficha E0-08 solo mostraba `{"estado": "Reversada", "jornadaSolicitante": n}`."""

import json
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.modules.aprobaciones.registro import Objetivo
from app.modules.transacciones import reversos

_CONTENIDO: dict[str, Any] = {
    "motivo": "Monto digitado por error",
    "desglose": [
        {"idDenominacion": 3, "cantidad": 2},
        {"idDenominacion": 5, "cantidad": 1},
    ],
    "idSolicitante": 7,
    "organizacion": "org_ficticia",
    "ip": "::1",
}


def _preparar(
    monkeypatch: pytest.MonkeyPatch, contenido: dict[str, Any], **original: Any
) -> reversos.Plan:
    fila = {
        "TipoTransaccion": "Deposito",
        "NumeroComprobante": "VEN-001-0000001 ",
        "Monto": Decimal("250.00"),
        "IdCuenta": 1019,
        **original,
    }
    monkeypatch.setattr(reversos, "_validar_reverso", lambda *_: (fila, 55, None, []))
    monkeypatch.setattr(
        reversos.caja,
        "valores_denominaciones",
        lambda _c, ids: {3: Decimal(100), 5: Decimal("50.00")},
    )
    objetivo = Objetivo("Transaccion", "1", "001")
    plan = reversos.Reverso().preparar(
        MagicMock(), objetivo, contenido, date(2026, 12, 15)
    )
    json.dumps(plan.despues)  # se guarda como JSON en SolicitudAprobacion.Despues
    return plan


def test_detalle_para_el_aprobador(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = _preparar(monkeypatch, _CONTENIDO)
    assert plan.contenido is _CONTENIDO
    assert plan.despues == {
        "estado": "Reversada",
        "jornadaSolicitante": 55,
        "motivo": "Monto digitado por error",
        "tipoTransaccion": "Deposito",
        "numeroComprobante": "VEN-001-0000001",
        "monto": "250.00",
        "desglose": [
            {"idDenominacion": 3, "valor": "100.00", "cantidad": 2},
            {"idDenominacion": 5, "valor": "50.00", "cantidad": 1},
        ],
    }


def test_transferencia_sin_piezas_y_sin_datos_del_cliente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contenido = {k: v for k, v in _CONTENIDO.items() if k != "desglose"}
    despues = _preparar(
        monkeypatch, contenido, TipoTransaccion="Transferencia_Enviada"
    ).despues
    assert despues["desglose"] is None
    assert despues["tipoTransaccion"] == "Transferencia_Enviada"
    assert "IdCuenta" not in despues and "idCuenta" not in despues
    assert 1019 not in despues.values()


def test_motivo_configurado_persiste_el_nombre_aprobado(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def resolver(_conn, fecha, codigo):
        assert fecha == date(2026, 12, 15)
        assert codigo == "CAPTURA"
        return "Corrección de captura"

    monkeypatch.setattr(reversos, "nombre_vigente", resolver)
    plan = _preparar(
        monkeypatch,
        {**_CONTENIDO, "codigoMotivo": "CAPTURA", "motivo": "Texto cliente"},
    )
    assert plan.contenido["motivo"] == plan.despues["motivo"] == "Corrección de captura"
    assert plan.contenido["codigoMotivo"] == plan.despues["codigoMotivo"] == "CAPTURA"
