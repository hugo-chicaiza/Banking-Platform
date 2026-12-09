from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos import cartera_devengo, reverso_cartera
from app.modules.creditos.interes_suspenso import saldo_previo_fifo

FECHA = date(2026, 12, 11)
REACTIVACION = date(2026, 12, 10)


def test_detecta_reactivacion_posterior_al_asiento_del_pago() -> None:
    conn = Mock()
    conn.execute.return_value.scalar.return_value = 1
    conn.execute.return_value.one_or_none.return_value = None
    assert reverso_cartera.detectar_reactivacion(conn, 41, 707) is None
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        IdAsientoContable=33,
        Suspendida=False,
        Fecha=REACTIVACION,
        UltimoCambio=REACTIVACION,
        IdAsientoInteres=None,
        FechaSuspension=None,
    )
    assert reverso_cartera.detectar_reactivacion(conn, 41, 707) == (
        reverso_cartera.CobroSuspendidoReactivado(33, REACTIVACION)
    )
    _, parametros = conn.execute.call_args.args
    assert parametros == {
        "credito": 41,
        "transaccion": 707,
        "plantilla": cartera_devengo.PLANTILLA_COBRO_SUSPENDIDO,
    }


@pytest.mark.parametrize("suspendida", [False, True])
def test_otro_ciclo_no_utiliza_los_auxiliares_de_una_reactivacion_anterior(
    suspendida: bool,
) -> None:
    conn = Mock()
    conn.execute.return_value.scalar.return_value = 1
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        IdAsientoContable=33,
        Suspendida=suspendida,
        Fecha=REACTIVACION,
        UltimoCambio=FECHA,
    )
    with pytest.raises(HTTPException, match="REVERSO_SUSPENSO_NUEVO_CICLO"):
        reverso_cartera.detectar_reactivacion(conn, 41, 707)


def test_reverso_reactivado_traslada_capital_y_restituye_interes_desde_el_espejo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    cabecera = Mock()
    cabecera.one_or_none.return_value = SimpleNamespace(
        IdSubProducto=1,
        Agencia="001",
        Condicion="Original",
        EstadoCartera="PorVencer",
        FechaHoraSistema=datetime(2026, 12, 11, 8),
    )
    cuotas = Mock()
    cuotas.all.return_value = [
        SimpleNamespace(Vencimiento=date(2026, 11, 30), Capital=Decimal("14.20"))
    ]
    gasto = Mock()
    gasto.one_or_none.return_value = None
    conn.execute.side_effect = [cabecera, cuotas, gasto]
    codigos = {
        11: "145005",
        14: "140210",
        31: "710910",
        32: "7209",
        43: "160310",
        44: "510410",
    }
    monkeypatch.setattr(
        reverso_cartera.repository,
        "cuenta_para_plantilla",
        lambda _c, id_: {"CodigoCuenta": codigos[id_]},
    )
    movimientos = Mock(
        return_value=[
            {
                "tipo_movimiento": "CREDITO",
                "id_cuenta_contable": 11,
                "monto": Decimal("14.20"),
            },
            {
                "tipo_movimiento": "CREDITO",
                "id_cuenta_contable": 31,
                "monto": Decimal("0.02"),
            },
            {
                "tipo_movimiento": "DEBITO",
                "id_cuenta_contable": 32,
                "monto": Decimal("0.02"),
            },
            {
                "tipo_movimiento": "CREDITO",
                "id_cuenta_contable": 44,
                "monto": Decimal("0.05"),
            },
        ]
    )
    monkeypatch.setattr(reverso_cartera.repository, "movimientos_asiento", movimientos)
    banda = Mock(return_value=14)
    monkeypatch.setattr(cartera_devengo, "_auxiliar_cuota", banda)
    monkeypatch.setattr(cartera_devengo, "_bandas_vigentes", lambda *_: {})
    monkeypatch.setattr(
        cartera_devengo, "_cartera_origen", lambda *_: {11: Decimal("14.20")}
    )
    monkeypatch.setattr(
        reverso_cartera,
        "cuenta_contable",
        lambda _c, _s, rol, _f, **_: {"INTERES_POR_COBRAR": 43, "INTERES_GANADO": 44}[
            rol
        ],
    )
    asientos = Mock()
    monkeypatch.setattr(cartera_devengo, "_asentar", asientos)

    reverso_cartera.ajustar_reverso_reactivado(
        conn,
        reverso_cartera.CobroSuspendidoReactivado(
            33, REACTIVACION, 21, date(2026, 12, 1)
        ),
        41,
        707,
        708,
        88,
        FECHA,
        91,
    )

    movimientos.assert_called_once_with(conn, 33)
    assert banda.call_args.kwargs["fecha"] == REACTIVACION
    assert banda.call_args.kwargs["suspendida"] is False
    _, capital, lineas_capital = asientos.call_args_list[0].args
    _, interes, lineas_interes = asientos.call_args_list[1].args
    assert capital.id_transaccion == interes.id_transaccion == 708
    assert capital.clave_evento == "CRE-REV-CARTERA:708"
    assert interes.clave_evento == "CRE-REV-SUSPENSO:708"
    assert lineas_capital == {
        ("DEBITO", 14): Decimal("14.20"),
        ("CREDITO", 11): Decimal("14.20"),
    }
    assert lineas_interes == {
        ("DEBITO", 43): Decimal("0.02"),
        ("CREDITO", 44): Decimal("0.02"),
        ("DEBITO", 32): Decimal("0.02"),
        ("CREDITO", 31): Decimal("0.02"),
    }


def test_no_se_restituye_interes_si_el_asiento_original_no_cuadra(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        reverso_cartera.repository,
        "cuenta_para_plantilla",
        lambda *_: {"CodigoCuenta": "710910"},
    )
    monkeypatch.setattr(
        reverso_cartera.repository,
        "movimientos_asiento",
        lambda *_: [
            {
                "tipo_movimiento": "CREDITO",
                "id_cuenta_contable": 31,
                "monto": Decimal("0.02"),
            }
        ],
    )
    with pytest.raises(HTTPException, match="DEVENGO_CARTERA_NO_CONCILIADA"):
        reverso_cartera._cuentas_originales(Mock(), 33)


def test_traslado_netea_cuentas_coincidentes() -> None:
    assert reverso_cartera._traslado(
        {10: Decimal(6), 20: Decimal(4)}, {20: Decimal(6), 30: Decimal(4)}
    ) == ({20: Decimal(2), 30: Decimal(4)}, {10: Decimal(6)})


def test_fifo_restituye_la_porcion_exacta_del_cobro_reversado() -> None:
    assert saldo_previo_fifo(
        Decimal(10),
        [(30, None, Decimal(10)), (31, None, Decimal(5)), (32, 30, Decimal(-10))],
    ) == Decimal(10)
    with pytest.raises(HTTPException, match="DEVENGO_CARTERA_NO_CONCILIADA"):
        saldo_previo_fifo(
            Decimal(10), [(31, None, Decimal(5)), (32, 31, Decimal(-4))]
        )


def test_reverso_otro_ejercicio_rechaza_gasto_de_suspension_previo() -> None:
    conn = Mock()
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        IdCuentaContable=47, Monto=Decimal(10)
    )
    conn.execute.return_value.all.return_value = []
    origen = reverso_cartera.CobroSuspendidoReactivado(
        33, REACTIVACION, 21, date(2026, 12, 1)
    )
    orden = {"7109": (71, Decimal(3))}
    assert reverso_cartera._parte_ejercicio_anterior(
        conn, origen, 41, FECHA, orden
    ) == (47, Decimal(3))
    with pytest.raises(HTTPException, match="REVERSO_SUSPENSO_OTRO_EJERCICIO"):
        reverso_cartera._parte_ejercicio_anterior(
            conn, origen, 41, date(2027, 1, 1), orden
        )


def test_reversion_mixta_conserva_el_auxiliar_del_gasto_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    cabecera = SimpleNamespace(
        IdSubProducto=1,
        Agencia="001",
        Condicion="Original",
        FechaHoraSistema=datetime(2026, 12, 11, 8),
    )
    codigos = {43: "160310", 44: "510410"}
    monkeypatch.setattr(
        reverso_cartera.repository,
        "cuenta_para_plantilla",
        lambda _c, id_: {"CodigoCuenta": codigos[id_]},
    )
    monkeypatch.setattr(
        reverso_cartera,
        "cuenta_contable",
        lambda _c, _p, rol, _f, **_: {"INTERES_POR_COBRAR": 43, "INTERES_GANADO": 44}[
            rol
        ],
    )
    asentar = Mock()
    monkeypatch.setattr(cartera_devengo, "_asentar", asentar)
    reverso_cartera._restablecer_interes(
        conn,
        708,
        88,
        FECHA,
        91,
        cabecera,
        {"7109": (71, Decimal("0.05")), "7209": (72, Decimal("0.05"))},
        (207, Decimal("0.03")),
    )
    _, operacion, contrapartidas = asentar.call_args.args
    assert operacion.codigo_plantilla == "CREDITO_REACTIVA_EJERCICIOS"
    assert operacion.importes["INTERES_ANTERIOR"] == Decimal("0.03")
    assert contrapartidas == {
        ("DEBITO", 43): Decimal("0.05"),
        ("CREDITO", 207): Decimal("0.03"),
        ("DEBITO", 72): Decimal("0.05"),
        ("CREDITO", 71): Decimal("0.05"),
        ("CREDITO", 44): Decimal("0.02"),
    }
