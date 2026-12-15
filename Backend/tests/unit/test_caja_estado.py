"""Activar/desactivar caja física (sin BD)."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.caja import estado_caja as ec

CTX = ContextoAuditoria()


def _conn(caja_estado: bool, *hallazgos: object, agencia: str = "A") -> MagicMock:
    conn = MagicMock()
    caja = {
        "IdCajaFisica": 4,
        "IdAgencia": "001",
        "CodigoCaja": "C04",
        "Estado": caja_estado,
    }
    primero = MagicMock()
    primero.mappings.return_value.first.return_value = caja
    resto = []
    for h in hallazgos:
        r = MagicMock()
        r.first.return_value = h
        r.scalar_one_or_none.return_value = agencia
        resto.append(r)
    conn.execute.side_effect = [primero, *resto, MagicMock()]
    return conn


def _cambiar(conn, activa, motivo: str | None = "Mantenimiento"):
    return ec.cambiar(
        conn,
        4,
        ec.CajaEstadoEntrada(activa=activa, motivo=motivo),  # type: ignore[arg-type]
        MagicMock(),
        CTX,
        lambda _a: None,
    )


def test_desactivar_sin_motivo_422() -> None:
    with pytest.raises(HTTPException) as e:
        _cambiar(_conn(True), False, None)
    assert e.value.status_code == 422


@pytest.mark.parametrize(
    "hallazgos,codigo", [((1,), "CAJA_CON_JORNADA"), ((None, 1), "CAJA_CON_EFECTIVO")]
)
def test_desactivar_bloqueada(hallazgos, codigo) -> None:
    with pytest.raises(HTTPException) as e:
        _cambiar(_conn(True, *hallazgos), False)
    assert e.value.status_code == 409 and e.value.detail["code"]  # type: ignore[index] == codigo


def test_desactivar_audita(monkeypatch) -> None:
    encolar = MagicMock()
    monkeypatch.setattr(ec, "encolar", encolar)
    r = _cambiar(_conn(True, None, None), False)
    assert r.activa is False and r.activa_anterior is True
    assert encolar.call_args.args[1] == "CAJ_CAJA_ESTADO"
    assert encolar.call_args.kwargs["cambios"]["antes"] == {"activa": True}


def test_reactivar_requiere_agencia_activa() -> None:
    with pytest.raises(HTTPException) as e:
        _cambiar(_conn(False, 1, agencia="I"), True, None)
    assert e.value.detail["code"]  # type: ignore[index] == "AGENCIA_INACTIVA"


def test_idempotente_no_audita(monkeypatch) -> None:
    encolar = MagicMock()
    monkeypatch.setattr(ec, "encolar", encolar)
    assert _cambiar(_conn(True), True, None).activa is True
    encolar.assert_not_called()
