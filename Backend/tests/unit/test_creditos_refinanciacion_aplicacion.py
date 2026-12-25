from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos import refinanciacion_aplicacion as aplicacion
from app.modules.creditos.schemas import Simulacion

FECHA = date(2026, 12, 9)
MONTO = Decimal(100)
PLAN = Simulacion.model_validate(
    {
        "tasaNominalAnual": 12,
        "cuotaReferencial": 101,
        "totalIntereses": 1,
        "totalSeguros": 0,
        "totalImpuestos": 0,
        "costoTotal": 101,
        "plan": [
            {
                "numero": 1,
                "vencimiento": "2027-01-09",
                "saldoInicial": 100,
                "capital": 100,
                "interes": 1,
                "totalSeguros": 0,
                "totalImpuestos": 0,
                "valor": 101,
                "saldoFinal": 0,
            }
        ],
    }
)


def _fila(**cambios):
    datos = {
        "CapitalizaInteres": False,
        "InteresCapitalizado": Decimal(0),
        "FechaContable": FECHA,
        "EstadoCredito": "Vigente",
        "CapitalPendiente": MONTO,
        "Capital": MONTO,
        "EstadoCartera": "PorVencer",
        "Suspendida": False,
        "Provision": Decimal(0),
        "IdSolicitud": 12,
        "VersionPlanOrigen": 2,
        "VersionOperativa": 2,
        "PlanPropuesto": PLAN.model_dump_json(by_alias=True),
        "TasaNominalAnual": Decimal(12),
        "FechaDesembolso": FECHA,
        "IdSubProducto": 4,
        "Tipo": "Refinanciacion",
        "Condicion": "Normal",
        "NivelRequerido": 3,
        "AprobacionesRequeridas": 2,
        "Estado": "PENDIENTE_APLICACION",
        "_mapping": {},
    }
    return SimpleNamespace(**{**datos, **cambios})


@pytest.fixture
def entorno(monkeypatch):
    conn = Mock()
    monkeypatch.setattr(aplicacion.repository, "bloquear_contabilizacion", Mock())
    monkeypatch.setattr(aplicacion.repository, "dia_cerrado", Mock(return_value=False))
    monkeypatch.setattr(aplicacion.refinanciacion, "_bloquear_credito", Mock())
    monkeypatch.setattr(aplicacion.refinanciacion, "_validar_maximo", Mock())
    monkeypatch.setattr(
        aplicacion.refinanciacion,
        "_documento_vigente",
        Mock(return_value=SimpleNamespace(VersionPlan=2)),
    )
    monkeypatch.setattr(aplicacion.resolucion, "_excluir_participantes", Mock())
    monkeypatch.setattr(aplicacion.resolucion, "regla", Mock(return_value=(3, 2)))
    monkeypatch.setattr(
        aplicacion,
        "obtener_fecha_contable_actual",
        Mock(return_value={"fecha": FECHA, "id_fecha_contable": 9}),
    )
    monkeypatch.setattr(aplicacion.devengo_cierre, "_inicio", Mock(return_value=None))
    monkeypatch.setattr(
        aplicacion,
        "calcular_liquidacion",
        Mock(
            return_value=SimpleNamespace(
                capital_pendiente=MONTO,
                interes_vencido=0,
                mora_pendiente=0,
                seguros_vencidos=0,
                impuestos_vencidos=0,
                interes_ordinario_no_vencido=0,
            )
        ),
    )
    monkeypatch.setattr(
        aplicacion.cartera_devengo,
        "_saldo_interes_para_suspender",
        Mock(return_value=SimpleNamespace(total=Decimal(0))),
    )
    documento = Mock(return_value=3)
    asiento = Mock(return_value=19)
    monkeypatch.setattr(aplicacion.plan_versionado, "guardar_plan", documento)
    monkeypatch.setattr(aplicacion, "reclasificar_capital", asiento)
    monkeypatch.setattr(aplicacion, "trasladar_provision", Mock())
    monkeypatch.setattr(aplicacion, "trasladar_interes", Mock())
    conn.execute.return_value.one_or_none.return_value = _fila()
    conn.execute.return_value.scalar_one.side_effect = [2, 3]
    conn.execute.return_value.rowcount = 5
    return conn, documento, asiento


def _aplicar(conn, nivel=3):
    return aplicacion.aplicar(
        conn, credito=7, revision=41, agencia="001", actor=8, nivel=nivel
    )


def test_aplicar_versiona_y_enlaza_asiento_y_plan(entorno):
    conn, documento, asiento = entorno
    resultado, creada = _aplicar(conn)
    assert creada and (
        resultado.id_revision,
        resultado.version_plan,
        resultado.id_asiento,
    ) == (41, 3, 19)
    assert asiento.call_args.kwargs["base"].saldo == MONTO
    assert asiento.call_args.kwargs["condicion"] == "REFINANCIADA"
    assert documento.call_args.kwargs["version_minima"] == 3
    sql, datos = conn.execute.call_args.args
    assert "Credito.CreditoRevisionAplicada" in str(sql)
    assert (datos["version"], datos["asiento"], datos["anterior"]) == (3, 19, "NORMAL")


def test_reintento_no_vuelve_a_contabilizar_ni_versionar(entorno):
    conn, documento, asiento = entorno
    conn.execute.return_value.one_or_none.return_value = _fila(Estado="APLICADA")
    conn.execute.return_value.one.return_value = SimpleNamespace(
        VersionPlan=3, IdAsiento=19
    )
    resultado, creada = _aplicar(conn)
    assert not creada and (resultado.version_plan, resultado.id_asiento) == (3, 19)
    documento.assert_not_called()
    asiento.assert_not_called()


@pytest.mark.parametrize(
    ("cambios", "codigo"),
    [
        ({"CapitalizaInteres": True}, "CAPITALIZACION_NO_PERMITIDA"),
        ({"FechaContable": date(2026, 12, 8)}, "REVISION_FECHA_DESACTUALIZADA"),
        ({"CapitalPendiente": Decimal(99)}, "PLAN_REVISION_DESACTUALIZADO"),
        ({"Suspendida": True}, "REVISION_INTERES_SUSPENDIDO"),
        ({"VersionOperativa": 1}, "PLAN_REVISION_DESACTUALIZADO"),
        ({"PlanPropuesto": "{}"}, "PLAN_NO_DISPONIBLE"),
        ({"TasaNominalAnual": Decimal(13)}, "REVISION_PLAN_NO_CONCILIADO"),
        ({"Estado": "PENDIENTE"}, "REVISION_NO_AUTORIZADA"),
    ],
)
def test_rechaza_sin_efectos_contables_ni_documentales(entorno, cambios, codigo):
    conn, documento, asiento = entorno
    conn.execute.return_value.one_or_none.return_value = _fila(**cambios)
    with pytest.raises(HTTPException, match=codigo):
        _aplicar(conn)
    documento.assert_not_called()
    asiento.assert_not_called()


def test_revalida_quorum_antes_de_generar_el_asiento(entorno):
    conn, documento, asiento = entorno
    conn.execute.return_value.scalar_one.side_effect = [1]
    with pytest.raises(HTTPException, match="QUORUM_REVISION_DESACTUALIZADO"):
        _aplicar(conn)
    documento.assert_not_called()
    asiento.assert_not_called()


def test_aplicar_rechaza_calendario_incompleto_antes_de_traslados(entorno, monkeypatch):
    conn, documento, asiento = entorno
    desde = date(2026, 12, 3)
    conn.execute.return_value.one_or_none.return_value = _fila(FechaDesembolso=desde)
    conn.execute.return_value.scalar_one.return_value = 4
    monkeypatch.setattr(aplicacion.devengo_cierre, "_inicio", Mock(return_value=desde))

    with pytest.raises(HTTPException, match="DEVENGO_CALENDARIO_INCOMPLETO"):
        _aplicar(conn)

    sql, parametros = conn.execute.call_args.args
    assert "COUNT(DISTINCT Fecha)" in str(sql)
    assert parametros == {"inicio": desde, "fin": date(2026, 12, 8)}
    documento.assert_not_called()
    asiento.assert_not_called()


@pytest.mark.parametrize(
    ("devengo", "codigo"),
    [(5, None), (4, "REVISION_INTERES_NO_CONCILIADO")],
)
def test_interes_separado_exige_saldo_conciliado(entorno, monkeypatch, devengo, codigo):
    conn, documento, asiento = entorno
    nuevo = PLAN.model_copy(
        update={
            "interes_previo_revision": Decimal(5),
            "total_intereses": Decimal(6),
            "plan": [
                PLAN.plan[0].model_copy(
                    update={"interes": Decimal(6), "valor": Decimal(106)}
                )
            ],
        }
    )
    conn.execute.return_value.one_or_none.return_value = _fila(
        Tipo="Reestructuracion", PlanPropuesto=nuevo.model_dump_json()
    )
    monkeypatch.setattr(
        aplicacion,
        "calcular_liquidacion",
        Mock(
            return_value=SimpleNamespace(
                capital_pendiente=MONTO,
                interes_vencido=Decimal(5),
                interes_ordinario_no_vencido=0,
                mora_pendiente=0,
                seguros_vencidos=0,
                impuestos_vencidos=0,
            )
        ),
    )
    monkeypatch.setattr(
        aplicacion.cartera_devengo,
        "_saldo_interes_para_suspender",
        Mock(return_value=SimpleNamespace(total=Decimal(devengo))),
    )
    if codigo:
        with pytest.raises(HTTPException, match=codigo):
            _aplicar(conn)
        documento.assert_not_called()
        asiento.assert_not_called()
    else:
        _aplicar(conn)
        assert asiento.call_args.kwargs["condicion"] == "REESTRUCTURADA"
        assert asiento.call_args.kwargs["base"].saldo == MONTO
        instruccion, binds = next(
            (llamada.args[0], llamada.args[1])
            for llamada in conn.execute.call_args_list
            if "INSERT Credito.CreditoCuota(" in str(llamada.args[0])
        )
        assert "InteresDevengadoAlInicio" in str(instruccion)
        assert binds["interes_previo"] == 5


def test_reestructura_suspension_sin_descargar_cuentas_de_orden(entorno, monkeypatch):
    conn, documento, asiento = entorno
    plan = PLAN.model_copy(update={"interes_previo_revision": Decimal(1)})
    conn.execute.return_value.one_or_none.return_value = _fila(
        Tipo="Reestructuracion",
        EstadoCartera="NoDevenga",
        Suspendida=True,
        PlanPropuesto=plan.model_dump_json(),
    )
    monkeypatch.setattr(
        aplicacion,
        "calcular_liquidacion",
        Mock(
            return_value=SimpleNamespace(
                capital_pendiente=MONTO,
                interes_vencido=Decimal(1),
                interes_ordinario_no_vencido=0,
                mora_pendiente=0,
                seguros_vencidos=0,
                impuestos_vencidos=0,
            )
        ),
    )
    saldo = Mock(return_value=Decimal(1))
    monkeypatch.setattr(
        aplicacion.cartera_devengo, "interes_suspendido_pendiente", saldo
    )
    _aplicar(conn)
    saldo.assert_called_once_with(conn, 7, FECHA)
    assert asiento.call_args.kwargs["suspendida"] is True
    assert conn.execute.call_args.args[1]["cartera"] == "NoDevenga"
    documento.assert_called_once()
