from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.modules.creditos import vencimientos_cuotas
from app.modules.creditos.vencimientos_cuotas import dias_mora


@pytest.mark.parametrize(
    ("fecha", "vencimiento", "gracia", "esperado"),
    [
        (date(2026, 12, 4), date(2026, 12, 4), 0, 0),
        (date(2026, 12, 5), date(2026, 12, 4), 0, 1),
        (date(2026, 12, 7), date(2026, 12, 4), 3, 0),
        (date(2026, 12, 8), date(2026, 12, 4), 3, 1),
        (date(2026, 12, 3), date(2026, 12, 4), 0, 0),
        (date(2026, 12, 8), None, 0, 0),
    ],
)
def test_dias_mora_respeta_vencimiento_y_gracia(
    fecha: date, vencimiento: date | None, gracia: int, esperado: int
) -> None:
    assert dias_mora(fecha, vencimiento, gracia) == esperado


def test_dias_mora_satura_en_el_limite_del_esquema() -> None:
    assert dias_mora(date(2200, 1, 1), date(1900, 1, 1), 0) == 32767


def test_rechaza_gracia_negativa() -> None:
    with pytest.raises(ValueError, match="no pueden ser negativos"):
        dias_mora(date(2026, 12, 5), date(2026, 12, 4), -1)


def test_no_usa_condiciones_pendientes_de_confirmacion(monkeypatch) -> None:
    conn = Mock()
    llamada = Mock(return_value=None)
    monkeypatch.setattr(vencimientos_cuotas.configuracion, "vigente", llamada)

    gracia = vencimientos_cuotas._gracia_confirmada(conn, 120, date(2026, 12, 4))

    assert gracia is None
    llamada.assert_called_once_with(
        conn,
        "condiciones",
        120,
        date(2026, 12, 4),
        solo_confirmadas=True,
    )


def _condiciones(dias_gracia=2):
    return [
        {
            "plazoMinimoMeses": 1,
            "plazoMaximoMeses": 24,
            "sistemasAmortizacion": ["FRANCES"],
            "frecuencia": "Mensual",
            "diasGraciaMora": dias_gracia,
        }
    ]


def test_actualiza_dias_mora_y_registra_traza(monkeypatch) -> None:
    class Resultado:
        rowcount = 1

        def mappings(self):
            return self

        def all(self):
            return []

    conn = Mock()
    conn.execute.return_value = Resultado()
    monkeypatch.setattr(
        vencimientos_cuotas.configuracion, "vigente", lambda *_a, **_k: _condiciones()
    )
    fila = SimpleNamespace(
        IdSubProducto=12,
        VencimientoPendiente=date(2026, 12, 1),
        IdCredito=9,
        DiasMora=1,
    )

    modificados, errores = vencimientos_cuotas._actualizar(
        conn, fila, date(2026, 12, 5), "trace-9"
    )

    assert (modificados, errores) == (1, 0)
    assert conn.execute.call_count == 3  # cuotas, actualización e historial
    assert "DiasMora:1->2" in conn.execute.call_args_list[-1].args[1]["detalle"]


def test_actualiza_estado_de_cuota_y_audita_transicion(monkeypatch) -> None:
    class ResultadoCuotas:
        def mappings(self):
            return self

        def all(self):
            return [
                {"IdCuota": 4, "EstadoNuevo": "VENCIDA", "EstadoAnterior": "PENDIENTE"}
            ]

    class ResultadoCredito:
        rowcount = 0

    conn = Mock()
    conn.execute.side_effect = [
        ResultadoCuotas(),
        Mock(),
        ResultadoCredito(),
        Mock(),
    ]
    monkeypatch.setattr(
        vencimientos_cuotas.configuracion, "vigente", lambda *_a, **_k: _condiciones()
    )
    fila = SimpleNamespace(
        IdSubProducto=12,
        VencimientoPendiente=date(2026, 12, 1),
        IdCredito=9,
        DiasMora=0,
    )

    modificados, errores = vencimientos_cuotas._actualizar(
        conn, fila, date(2026, 12, 5), "trace-9"
    )

    assert (modificados, errores) == (1, 0)
    assert conn.execute.call_count == 4  # cuotas, dos eventos e historial de crédito
    assert "CRE_CUOTA_VENCIDA" in str(conn.execute.call_args_list[1].args[0])
