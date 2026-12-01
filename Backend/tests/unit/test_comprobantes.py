from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.core.pdf.institucion import Institucion
from app.modules.transacciones import comprobantes
from tests.caja_contexto import usuario


@pytest.mark.parametrize("reimpresion", [False, True])
def test_pdf_registra_impresion_y_auditoria(
    monkeypatch: pytest.MonkeyPatch, reimpresion: bool
) -> None:
    actor = replace(usuario("CAJERO"), id_interno=7)
    conn = MagicMock()
    instante = datetime(2026, 11, 30, 12)
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "NumeroComprobante": "COMP-001",
        "TipoTransaccion": "Deposito",
        "Monto": Decimal("100.00"),
        "FechaHoraSistema": instante,
        "FechaContable": date(2026, 11, 30),
        "Terminacion": "1234",
        "Cajero": "Ana",
        "Reimpresion": reimpresion,
        "ImpresoEn": instante,
    }
    auditoria = MagicMock()
    monkeypatch.setattr(comprobantes, "auditar", auditoria)
    monkeypatch.setattr(
        comprobantes, "institucion_actual", lambda _: Institucion("Lab")
    )
    monkeypatch.setattr(comprobantes, "comision_de", lambda *_: Decimal("0.00"))

    contenido = comprobantes.imprimir(conn, actor, 1, "127.0.0.1")

    assert contenido.startswith(b"%PDF")
    assert conn.execute.call_args.args[1] == {
        "id": 1,
        "tipo": "Reimpresion" if reimpresion else "Original",
        "actor": 7,
    }
    assert auditoria.call_args.args[0] == (
        "TRX_COMPROBANTE_REIMPRESO" if reimpresion else "TRX_COMPROBANTE_IMPRESO"
    )
    registro = auditoria.return_value.__enter__.return_value
    registro.confirmar.assert_called_once_with(conn)
