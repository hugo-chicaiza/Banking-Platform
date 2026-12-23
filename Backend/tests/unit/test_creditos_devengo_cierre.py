from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos import devengo_cierre


@pytest.mark.parametrize(
    ("dias", "suspendida", "transicion", "incluido"),
    [
        (3, False, None, True),
        (4, False, True, False),
        (4, True, None, False),
        (None, True, False, True),
    ],
)
def test_cohorte_aplica_umbral_configurado_y_retorno(
    monkeypatch: pytest.MonkeyPatch,
    dias: int | None,
    suspendida: bool,
    transicion: bool | None,
    incluido: bool,
) -> None:
    conn = Mock()
    fecha = date(2026, 12, 9)
    fila = SimpleNamespace(
        IdCredito=7,
        Agencia="001",
        IdSubProducto=4,
        Condicion="Original",
        Capital=Decimal(1200),
        TasaNominalAnual=Decimal("0.16"),
        EstadoCartera="NoDevenga" if suspendida else "PorVencer",
        Segmento="CONSUMO",
        Suspendida=suspendida,
        VencidaDesde=date(2026, 12, 9 - dias) if dias is not None else None,
    )
    conn.execute.return_value.all.return_value = [fila]
    leer = Mock(return_value=(1, 3))
    contabilizar = Mock()
    monkeypatch.setattr(devengo_cierre, "valor_vigente", leer)
    monkeypatch.setattr(devengo_cierre, "transicion", contabilizar)

    bases = devengo_cierre._seleccionar(conn, fecha, 10, 5)

    assert bool(bases) is incluido
    if dias is not None and not suspendida:
        leer.assert_called_once_with(conn, "CRE_DIAS_NO_DEVENGA_CONSUMO", fecha)
    if transicion is None:
        contabilizar.assert_not_called()
    else:
        assert contabilizar.call_args.args[-1] is transicion


def test_recuperacion_procesa_fechas_ordenadas_y_rechaza_cierre_previo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    fechas = [date(2026, 12, 8), date(2026, 12, 9)]
    conn.execute.return_value.scalar_one.return_value = len(fechas)
    conn.execute.return_value.all.return_value = [
        SimpleNamespace(Fecha=fecha, IdFechaContable=i)
        for i, fecha in enumerate(fechas, 8)
    ]
    monkeypatch.setattr(devengo_cierre.repository, "bloquear_contabilizacion", Mock())
    monkeypatch.setattr(devengo_cierre.repository, "dia_cerrado", lambda *_: False)
    monkeypatch.setattr(devengo_cierre, "_seleccionar", lambda *_: [])
    aplicar = Mock(return_value=1)
    monkeypatch.setattr(devengo_cierre, "contabilizar_dia", aplicar)
    assert devengo_cierre.aplicar_hasta(conn, fechas[0], fechas[1], 5) == 2
    assert [llamada.args[1] for llamada in aplicar.call_args_list] == fechas
    assert "ORDER BY f.Fecha" in str(conn.execute.call_args.args[0])
    aplicar.reset_mock()
    monkeypatch.setattr(devengo_cierre.repository, "dia_cerrado", lambda *_: True)
    with pytest.raises(HTTPException) as error:
        devengo_cierre.aplicar_hasta(conn, fechas[0], fechas[1], 5)
    assert error.value.status_code == 409
    aplicar.assert_not_called()


def test_recuperacion_rechaza_hueco_calendario_antes_de_contabilizar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    conn.execute.return_value.scalar_one.return_value = 3
    monkeypatch.setattr(devengo_cierre.repository, "bloquear_contabilizacion", Mock())
    contabilizar = Mock()
    monkeypatch.setattr(devengo_cierre, "contabilizar_dia", contabilizar)

    with pytest.raises(HTTPException, match="DEVENGO_CALENDARIO_INCOMPLETO"):
        devengo_cierre.aplicar_hasta(conn, date(2026, 12, 4), date(2026, 12, 7), 5)

    contabilizar.assert_not_called()
    conn.execute.assert_called_once()


def test_periodo_vacio_no_consulta_devengo() -> None:
    conn = Mock()

    assert (
        devengo_cierre.dias_pendientes(conn, date(2026, 12, 7), date(2026, 12, 6)) == []
    )
    conn.execute.assert_not_called()
