from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.contabilidad import cierre_mensual
from app.modules.creditos import cartera_mensual as corte
from app.modules.creditos import maduracion

FECHA = date(2026, 12, 31)


def test_cierre_mensual_requiere_corte_completo():
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = None
    mes = cierre_mensual.Mes(2026, 12)
    assert cierre_mensual._cartera_completada(conn, mes).estado == "FALLIDO"
    conn.execute.return_value.scalar_one_or_none.return_value = 1
    assert cierre_mensual._cartera_completada(conn, mes).estado == "OK"


def test_cinco_bandas_confirmadas_sin_huecos(monkeypatch):
    catalogo = [
        SimpleNamespace(dias_desde=inicio, dias_hasta=fin)
        for inicio, fin in [(1, 30), (31, 90), (91, 180), (181, 360), (361, None)]
    ]
    monkeypatch.setattr(
        maduracion, "_bandas_vigentes", lambda *_: {"PorVencer": catalogo}
    )
    maduracion.validar_cinco_bandas(Mock(), FECHA)
    catalogo[1].dias_desde = 32
    with pytest.raises(HTTPException, match="BANDAS_MADURACION_INCOMPLETAS"):
        maduracion.validar_cinco_bandas(Mock(), FECHA)


def test_corte_acredita_todo_en_una_transaccion_y_es_repetible(monkeypatch):
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = None
    bloqueo, registrar, conciliar, auditar = Mock(), Mock(), Mock(), Mock()
    monkeypatch.setattr(corte.repository, "bloquear_contabilizacion", bloqueo)
    monkeypatch.setattr(corte, "_registrar", registrar)
    monkeypatch.setattr(corte, "_conciliar_provision", conciliar)
    monkeypatch.setattr(corte, "encolar_evento", auditar)
    ultimo = Mock(return_value=False)
    monkeypatch.setattr(corte, "es_ultimo_dia", ultimo)
    monkeypatch.setattr(maduracion, "validar_cinco_bandas", Mock())
    contabilizar = Mock(return_value=1)
    monkeypatch.setattr(maduracion, "contabilizar", contabilizar)
    monkeypatch.setattr(
        corte,
        "cartera_al_corte",
        lambda *_a, **_k: [
            SimpleNamespace(
                IdCredito=7,
                Agencia="001",
                IdSubProducto=4,
                Condicion="ORIGINAL",
                Capital=Decimal(1200),
                TasaNominalAnual=Decimal("0.16"),
                Suspendida=False,
                EstadoCartera="PorVencer",
            ),
        ],
    )
    assert corte.completar(conn, FECHA, 25, 3) == 0
    registrar.assert_not_called()
    ultimo.return_value = True
    assert corte.completar(conn, FECHA, 25, 3) == 1
    assert conciliar.call_count == 2
    registrar.assert_called_once()
    contabilizar.assert_called_once()
    auditar.assert_called_once()
    assert "Credito.CreditoCorteMensual" in str(conn.execute.call_args.args[0])
    assert conn.execute.call_args.args[1]["creditos"] == 1
    conn.execute.return_value.scalar_one_or_none.return_value = 1
    assert corte.completar(conn, FECHA, 25, 3) == 0
    assert registrar.call_count == 1


def test_libros_con_saldo_sin_atribucion_bloquean_el_corte():
    conn = Mock()
    historial, mayor = Mock(), Mock()
    historial.all.return_value = []
    mayor.all.return_value = [
        SimpleNamespace(IdCuentaContable=7, Agencia="001", Saldo=Decimal(12))
    ]
    conn.execute.side_effect = [historial, mayor]
    with pytest.raises(HTTPException, match="PROVISION_NO_CONCILIADA"):
        corte._conciliar_provision(conn, FECHA)
