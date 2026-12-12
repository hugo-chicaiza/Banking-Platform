from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from scripts import auditar_corte_e908 as auditor


def manifiesto() -> auditor.Manifiesto:
    bandas = [
        auditor.Banda(
            situacion="VENCIDA", banda=4, auxiliar="145020", capital=Decimal(1)
        )
    ]
    return auditor.Manifiesto(
        corte=date(2026, 12, 12),
        fuente="Fixture de prueba",
        mapa_autorizado="Mapa de prueba",
        creditos=[
            auditor.Referencia(
                solicitud=i,
                transaccion=i + 10,
                asiento=i + 20,
                reclasificacion=i + 30,
                grupo="1402" if i < 3 else "1404",
                bandas=bandas,
            )
            for i in range(1, 5)
        ],
    )


def test_auditoria_rechaza_base_azure_antes_de_consultar_cartera():
    conn = MagicMock()
    conn.exec_driver_sql.return_value.one.return_value = ("CooperativaDB_E908_QA", 5)
    with pytest.raises(ValueError, match="copia SQL Server aislada"):
        auditor.auditar(conn, manifiesto(), "CooperativaDB_E908_QA")
    conn.execute.assert_not_called()


def test_auditoria_rechaza_asientos_reutilizados():
    conn = MagicMock()
    conn.exec_driver_sql.return_value.one.return_value = ("CooperativaDB_E908_QA", 3)
    datos = manifiesto()
    datos.creditos[1].reclasificacion = datos.creditos[0].asiento
    with pytest.raises(ValueError, match="reutiliza"):
        auditor.auditar(conn, datos, "CooperativaDB_E908_QA")
    conn.execute.assert_not_called()


def test_auditoria_expone_diferencias_sin_aprobar_la_conciliacion(monkeypatch):
    conn = MagicMock()
    conn.exec_driver_sql.return_value.one.return_value = ("CooperativaDB_E908_QA", 3)
    montos = iter(map(Decimal, ("4000.00", "4013.00", "750.00", "744.00")))
    monkeypatch.setattr(
        auditor,
        "conciliar",
        lambda _, ref, __: {
            "original": next(montos),
            "grupo": ref.grupo,
        },
    )

    informe = auditor.auditar(conn, manifiesto(), "CooperativaDB_E908_QA")

    assert informe["diferencias_por_grupo"] == {
        "1402": Decimal(0),
        "1404": Decimal("-0.06"),
    }
    assert informe["resultado"] == "REVISION_CONTABLE_REQUERIDA"
