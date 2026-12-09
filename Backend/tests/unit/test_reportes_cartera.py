from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.core.security.auth import Usuario
from app.modules.reportes import cartera, definicion

CORTE = date(2026, 12, 31)


def _asesor() -> Usuario:
    return Usuario(
        id_usuario="qa",
        id_sesion="",
        id_organizacion=None,
        nombre="Asesor QA",
        email="",
        roles=("ASESOR",),
        permisos=(),
        id_agencia="001",
        id_interno=8,
        id_agencias=("001", "002"),
    )


def test_asesor_solo_consulta_la_agencia_operativa():
    assert cartera._agencias(_asesor(), None) == ("001",)
    with pytest.raises(HTTPException, match="AGENCIA_NO_AUTORIZADA"):
        cartera._agencias(_asesor(), "002")


def test_rechaza_corte_sin_cierre():
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = None
    with pytest.raises(HTTPException, match="CORTE_NO_CERRADO"):
        cartera.listar(conn, {"corte": CORTE}, _asesor())


@pytest.mark.parametrize("mayor", [Decimal(100), Decimal(99)])
def test_cuadra_por_auxiliar_y_diferencia_subtotales(monkeypatch, mayor):
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = 1
    informacion = SimpleNamespace(
        IdCredito=7,
        NumeroCredito="QA-7",
        IdAsesor=8,
        Agencia="001",
        VencidaDesde=date(2026, 11, 21),
        Capital=Decimal(100),
    )
    leer = Mock(return_value=[informacion])
    monkeypatch.setattr(cartera, "cartera_al_corte", leer)
    monkeypatch.setattr(
        cartera, "_cartera_origen", lambda *_: {15: Decimal(40), 16: Decimal(60)}
    )
    monkeypatch.setattr(
        cartera,
        "_mayor",
        lambda *_: (
            {15: "VENCIDA", 16: "NO_DEVENGA"},
            {("001", 15): Decimal(40), ("001", 16): mayor - Decimal(40)},
        ),
    )
    filtros = {"corte": CORTE, "estado": "Vencida", "mora_desde": None}
    if mayor != 100:
        with pytest.raises(HTTPException, match="CARTERA_NO_CONCILIADA"):
            cartera.listar(conn, filtros, _asesor())
        return
    detalle, subtotal = cartera.listar(conn, filtros, _asesor())
    leer.assert_called_once_with(conn, CORTE, agencias=("001",))
    assert detalle["dias_mora"] == 40 and detalle["capital"] == Decimal(40)
    assert subtotal["capital"] is None and subtotal["subtotal"] == Decimal(40)


def test_reporte_configura_permiso_propio_de_exportacion():
    reporte = definicion.obtener("CRE-01")
    assert reporte is not None and reporte.permiso_exportacion == "cre-exportar"
