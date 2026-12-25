from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.contabilidad import cierre_mensual
from app.modules.creditos import cartera_mensual as corte
from app.modules.creditos import maduracion, provision
from app.modules.creditos.devengo import BaseDevengo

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


@pytest.mark.parametrize("capital", [Decimal(100), Decimal(0)])
def test_registrar_reconoce_arrastre_y_libera_provision_al_cancelar(
    monkeypatch, capital
):
    conn = Mock()
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        Anio=2025,
        Mes=12,
        Categoria="B1",
        ProvisionEjercicio=Decimal(4),
        ProvisionAnteriores=Decimal(6),
        IdCuentaProvision=31,
    )
    fila = SimpleNamespace(IdTipoCredito=2, VencidaDesde=date(2026, 11, 21))
    base = BaseDevengo(7, "001", 4, "ORIGINAL", capital, Decimal("0.16"))
    calcular = Mock(
        return_value=provision.ProvisionMes(
            "B1", Decimal(10), Decimal(10), Decimal(0), Decimal(0), Decimal(0)
        )
    )
    monkeypatch.setattr(provision, "calcular_vigente", calcular)
    asiento = Mock(return_value=51)
    monkeypatch.setattr(provision, "contabilizar_diferencia", asiento)
    monkeypatch.setattr(corte, "cuenta_contable", lambda *_a, **_k: 31)
    corte._registrar(conn, FECHA, 16, 3, fila, base)
    params = conn.execute.call_args.args[1]
    assert params["actual"] == Decimal(0)
    assert params["asiento"] == 51
    if capital:
        assert params["anterior"] == Decimal(10)
        assert calcular.call_args.kwargs["dias_mora"] == 40
        assert calcular.call_args.kwargs["provision_anteriores"] == Decimal(10)
    else:
        calcular.assert_not_called()
        assert params["anterior"] == Decimal(0)
        assert asiento.call_args.kwargs["resultado"].recuperar_anteriores == Decimal(10)
    monkeypatch.setattr(corte, "cuenta_contable", lambda *_a, **_k: 40)
    with pytest.raises(HTTPException, match="PROVISION_NO_CONCILIADA"):
        corte._registrar(conn, FECHA, 16, 3, fila, base)


def test_asiento_resumen_guarda_variacion_y_deduplica(monkeypatch):
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = None
    conn.execute.return_value.scalar_one.return_value = 33
    grupos = {
        ("001", 4): maduracion.RepartoBandas(
            {12: Decimal(20)},
            {11: Decimal(20)},
            {7: {11: Decimal(-20), 12: Decimal(20)}},
        )
    }
    monkeypatch.setattr(maduracion.repository, "bloquear_contabilizacion", Mock())
    monkeypatch.setattr(maduracion, "preparar", lambda *_: grupos)
    asentar = Mock(return_value=55)
    monkeypatch.setattr(maduracion, "_asentar", asentar)

    assert (
        maduracion.contabilizar(
            conn,
            fecha=FECHA,
            id_fecha=16,
            actor=3,
            instante=datetime(2026, 12, 31),
            cartera=[],
        )
        == 1
    )
    assert asentar.call_args.args[2] == {
        ("DEBITO", 12): Decimal(20),
        ("CREDITO", 11): Decimal(20),
    }
    assert conn.execute.call_args.args[1] == [
        {"id": 33, "credito": 7, "cuenta": 11, "monto": Decimal(-20)},
        {"id": 33, "credito": 7, "cuenta": 12, "monto": Decimal(20)},
    ]
    conn.execute.return_value.scalar_one_or_none.return_value = 33
    assert (
        maduracion.contabilizar(
            conn,
            fecha=FECHA,
            id_fecha=16,
            actor=3,
            instante=datetime(2026, 12, 31),
            cartera=[],
        )
        == 0
    )
    assert asentar.call_count == 1


@pytest.mark.parametrize("condicion", ["REFINANCIADA", "REESTRUCTURADA"])
def test_corte_usa_categoria_historica_en_creditos_revisados(monkeypatch, condicion):
    conn = Mock()
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        Anio=2026,
        Categoria="B1",
        ProvisionEjercicio=Decimal(10),
        ProvisionAnteriores=Decimal(0),
        IdCuentaProvision=31,
    )
    calcular = Mock(
        return_value=provision.ProvisionMes(
            "B1", Decimal(10), Decimal(10), Decimal(0), Decimal(0), Decimal(0)
        )
    )
    evaluar = Mock(return_value=False)
    monkeypatch.setattr(corte.riesgo_revision, "evaluar", evaluar)
    monkeypatch.setattr(provision, "calcular_vigente", calcular)
    monkeypatch.setattr(provision, "contabilizar_diferencia", Mock(return_value=None))
    monkeypatch.setattr(corte, "cuenta_contable", lambda *_a, **_k: 31)
    corte._registrar(
        conn,
        FECHA,
        16,
        3,
        SimpleNamespace(IdTipoCredito=2, VencidaDesde=None),
        BaseDevengo(7, "001", 4, condicion, Decimal(100), Decimal("0.16")),
    )
    evaluar.assert_called_once_with(
        conn, credito=7, corte=FECHA, categoria="B1", dias_mora=0
    )
    assert calcular.call_args.kwargs["categoria_previa"] == "B1"
    assert calcular.call_args.kwargs["recuperacion_acreditada"] is False
    assert conn.execute.call_args.args[1]["categoria"] == "B1"


def test_revision_exige_tres_cuotas_versionadas_y_consecutivas():
    conn = Mock()
    historia = SimpleNamespace(
        Revision=date(2026, 8, 3), Categoria="B1", DesdeCategoria=date(2026, 8, 31)
    )
    conn.execute.return_value.one_or_none.return_value = historia
    cuotas = [
        SimpleNamespace(Numero=numero, Version=2, Puntual=True) for numero in (3, 2, 1)
    ]
    conn.execute.return_value.all.return_value = cuotas
    args = {"credito": 7, "corte": FECHA, "categoria": "B1", "dias_mora": 0}
    assert corte.riesgo_revision.evaluar(conn, **args)
    assert conn.execute.call_args.args[1]["desde"] == date(2026, 8, 31)
    cuotas[1].Puntual = False
    assert not corte.riesgo_revision.evaluar(conn, **args)
    cuotas[1].Puntual = True
    cuotas[1].Version = 1
    assert not corte.riesgo_revision.evaluar(conn, **args)
    cuotas[1].Version = 2
    cuotas[0].Numero = 4
    assert not corte.riesgo_revision.evaluar(conn, **args)
    args["categoria"] = None
    with pytest.raises(HTTPException, match="CATEGORIA_RIESGO_HISTORICA_NO_CONCILIADA"):
        corte.riesgo_revision.evaluar(conn, **args)
