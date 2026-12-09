from datetime import date, datetime
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos import devengo


@pytest.mark.parametrize(
    ("capital", "tasa", "resultado"),
    [
        ("1200", "0.16", "0.533333"),
        ("75", "0.10", "0.020833"),
        ("0", "0.16", "0.000000"),
    ],
)
def test_devengo_seis_decimales(capital: str, tasa: str, resultado: str) -> None:
    assert devengo.interes_diario(Decimal(capital), Decimal(tasa)) == Decimal(resultado)


def test_devengo_segundo_intento_no_abre_asiento(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = 1
    asiento = Mock()
    monkeypatch.setattr(devengo, "generar_asiento", asiento)
    monkeypatch.setattr(devengo.repository, "bloquear_contabilizacion", Mock())
    assert (
        devengo.contabilizar_dia(
            conn, date(2026, 12, 9), 4, 7, datetime(2026, 12, 9, 16), []
        )
        == 0
    )
    asiento.assert_not_called()
    assert conn.execute.call_count == 1


@pytest.mark.parametrize("asiento_incorrecto", [False, True])
def test_resumen_agrupa_auxiliares_y_valida_movimientos(
    monkeypatch: pytest.MonkeyPatch, asiento_incorrecto: bool
) -> None:
    fecha = date(2026, 12, 9)
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = None
    generar = Mock(return_value=12)
    monkeypatch.setattr(devengo, "generar_asiento", generar)
    monkeypatch.setattr(devengo.repository, "bloquear_contabilizacion", Mock())
    monkeypatch.setattr(
        devengo.repository, "obtener_por_id", lambda *_: {"fecha": fecha}
    )
    monkeypatch.setattr(devengo.repository, "dia_cerrado", lambda *_: False)
    monkeypatch.setattr(
        devengo,
        "cuenta_contable",
        lambda _conn, _sub, rol, _fecha, **_: 16 if rol == "INTERES_POR_COBRAR" else 51,
    )
    monkeypatch.setattr(
        devengo.repository,
        "cuenta_para_plantilla",
        lambda _conn, cuenta: {"CodigoCuenta": "160310" if cuenta == 16 else "510410"},
    )
    monto = Decimal("0.55")
    monkeypatch.setattr(
        devengo.repository,
        "movimientos_asiento",
        lambda *_: [
            {"tipo_movimiento": "DEBITO", "id_cuenta_contable": 16, "monto": monto},
            {
                "tipo_movimiento": "CREDITO",
                "id_cuenta_contable": 51,
                "monto": Decimal("0.56") if asiento_incorrecto else monto,
            },
        ],
    )
    bases = [
        devengo.BaseDevengo(1, "001", 4, "ORIGINAL", Decimal(1200), Decimal("0.16")),
        devengo.BaseDevengo(2, "001", 4, "REFINANCIADA", Decimal(75), Decimal("0.10")),
    ]
    instante = datetime(2026, 12, 9, 16)
    if asiento_incorrecto:
        with pytest.raises(HTTPException) as error:
            devengo.contabilizar_dia(conn, fecha, 4, 7, instante, bases)
        assert error.value.status_code == 409
        assert conn.execute.call_count == 1
        return

    assert devengo.contabilizar_dia(conn, fecha, 4, 7, instante, bases) == 2
    asiento = generar.call_args.args[1]
    assert asiento.importes == {"INTERES": monto}
    assert asiento.distribuciones["PRODUCTO", "INTERES_POR_COBRAR", "INTERES"] == {
        16: monto
    }
    assert asiento.distribuciones["PRODUCTO", "INTERES_GANADO", "INTERES"] == {
        51: monto
    }
    filas = conn.execute.call_args_list[1].args[1]
    assert [f["interes"] for f in filas] == [Decimal("0.533333"), Decimal("0.020833")]
