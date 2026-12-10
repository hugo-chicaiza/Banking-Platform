from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Row

from app.modules.creditos import cartera_devengo, reverso_cartera
from app.modules.creditos import refinanciacion_aplicacion as aplicacion
from app.modules.creditos import refinanciacion_cartera as cartera
from app.modules.creditos.devengo import BaseDevengo
from app.modules.creditos.schemas import Simulacion

FECHA = date(2026, 12, 9)
BASE = BaseDevengo(7, "001", 3, "ORIGINAL", Decimal(100), Decimal("0.12"))


@pytest.mark.parametrize("capital_nuevo", [100, 105])
def test_reclasificacion_netea_auxiliares_y_bloquea_interes_sin_contrapartida(
    monkeypatch, capital_nuevo
):
    conn = Mock()
    monkeypatch.setattr(
        cartera, "_cartera_origen", lambda *_: {10: Decimal(40), 11: Decimal(60)}
    )
    monkeypatch.setattr(cartera, "_bandas_vigentes", lambda *_: {})
    monkeypatch.setattr(cartera, "_auxiliar_cuota", Mock(return_value=11))
    asentar = Mock(return_value=81)
    monkeypatch.setattr(cartera, "_asentar", asentar)
    plan = cast(
        Simulacion,
        SimpleNamespace(
            plan=[
                SimpleNamespace(capital=Decimal(capital_nuevo), vencimiento=FECHA),
            ]
        ),
    )
    parametros = {
        "revision": 9,
        "base": BASE,
        "condicion": "REFINANCIADA",
        "fecha": FECHA,
        "id_fecha": 2,
        "actor": 5,
        "instante": datetime(2026, 12, 9),
        "plan": plan,
        "suspendida": False,
    }
    if capital_nuevo != 100:
        with pytest.raises(
            HTTPException, match="REVISION_CAPITALIZACION_NO_CONCILIADA"
        ):
            cartera.reclasificar_capital(conn, **parametros)
        asentar.assert_not_called()
        return
    assert cartera.reclasificar_capital(conn, **parametros) == 81
    assert asentar.call_args.args[2] == {
        ("DEBITO", 11): Decimal(40),
        ("CREDITO", 10): Decimal(40),
    }


@pytest.mark.parametrize(
    "datos,codigo",
    [
        ({"CapitalizaInteres": True}, "CAPITALIZACION_NO_PERMITIDA"),
        ({"FechaContable": date(2026, 12, 8)}, "REVISION_FECHA_DESACTUALIZADA"),
        ({"Suspendida": True}, "REVISION_INTERES_SUSPENDIDO"),
    ],
)
def test_aplicacion_rechaza_rubros_sin_tratamiento_y_corte_obsoleto(datos, codigo):
    entrada = {
        "CapitalizaInteres": False,
        "InteresCapitalizado": Decimal(0),
        "FechaContable": FECHA,
        "EstadoCredito": "Vigente",
        "EstadoCartera": "PorVencer",
        "CapitalPendiente": Decimal(100),
        "Capital": Decimal(100),
        "Suspendida": False,
        "Provision": Decimal(0),
        **datos,
    }
    conexion = Mock()
    with pytest.raises(HTTPException, match=codigo):
        aplicacion._precondiciones(
            conexion, cast(Row, SimpleNamespace(**entrada)), 7, FECHA
        )
    conexion.execute.assert_not_called()


@pytest.mark.parametrize("destino_valido", [True, False])
def test_provision_se_traslada_sin_gasto_ni_liberacion(monkeypatch, destino_valido):
    conn = Mock()
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        IdCuentaProvision=11, Saldo=Decimal(34)
    )
    conciliar = Mock()
    asentar = Mock(return_value=22)
    monkeypatch.setattr(cartera.cartera_mensual, "_conciliar_provision", conciliar)
    monkeypatch.setattr(cartera, "_asentar", asentar)
    monkeypatch.setattr(cartera, "cuenta_contable", Mock(return_value=14))
    monkeypatch.setattr(
        cartera.repository,
        "cuenta_para_plantilla",
        Mock(
            side_effect=[
                {"CodigoCuenta": "149905"},
                {"CodigoCuenta": "14995005" if destino_valido else "14994505"},
            ]
        ),
    )

    def trasladar():
        cartera.trasladar_provision(
            conn,
            revision=9,
            base=BASE,
            condicion="REESTRUCTURADA",
            fecha=FECHA,
            id_fecha=2,
            actor=5,
            instante=datetime(2026, 12, 9),
        )

    if not destino_valido:
        with pytest.raises(HTTPException, match="REVISION_PROVISION_NO_CONCILIADA"):
            trasladar()
        asentar.assert_not_called()
        return
    trasladar()
    assert conciliar.call_count == 2
    assert asentar.call_args.args[2] == {
        ("DEBITO", 11): Decimal(34),
        ("CREDITO", 14): Decimal(34),
    }
    assert conn.execute.call_args.args[1] == {
        "revision": 9,
        "origen": 11,
        "destino": 14,
        "asiento": 22,
        "saldo": Decimal(34),
    }


@pytest.mark.parametrize("devengo", [5, 4])
def test_interes_traslada_solo_el_importe_reconocido(monkeypatch, devengo):
    conn = Mock()
    lectura = [Mock(), Mock(), Mock()]
    lectura[0].one_or_none.return_value = None
    lectura[1].all.return_value = [
        SimpleNamespace(Monto=Decimal(devengo), Fecha=FECHA, IdAsiento=20)
    ]
    lectura[2].all.return_value = []
    conn.execute.side_effect = [*lectura, Mock()]
    asentar = Mock(return_value=22)
    monkeypatch.setattr(cartera, "_asentar", asentar)
    monkeypatch.setattr(cartera, "cuenta_contable", Mock(side_effect=[11, 14, 11]))
    monkeypatch.setattr(
        cartera.repository,
        "cuenta_para_plantilla",
        Mock(
            side_effect=[
                {"CodigoCuenta": "160310"},
                {"CodigoCuenta": "160350"},
            ]
        ),
    )
    monkeypatch.setattr(
        cartera.repository,
        "movimientos_asiento",
        Mock(
            return_value=[
                {
                    "tipo_movimiento": "DEBITO",
                    "id_cuenta_contable": 11,
                    "monto": Decimal(devengo),
                }
            ]
        ),
    )

    def trasladar():
        cartera.trasladar_interes(
            conn,
            revision=9,
            base=BASE,
            condicion="REESTRUCTURADA",
            fecha=FECHA,
            id_fecha=2,
            actor=5,
            instante=datetime(2026, 12, 9),
            monto=Decimal(5),
        )

    if devengo != 5:
        with pytest.raises(
            HTTPException, match="REVISION_AUXILIAR_INTERES_NO_CONCILIADO"
        ):
            trasladar()
        asentar.assert_not_called()
        return
    trasladar()
    assert asentar.call_args.args[2] == {
        ("CREDITO", 11): Decimal(5),
        ("DEBITO", 14): Decimal(5),
    }


@pytest.mark.parametrize("posterior", [True, False])
def test_reverso_anterior_al_plan_no_reabre_cuotas_reemplazadas(posterior):
    conn = Mock()
    conn.execute.return_value.scalar.side_effect = [1, 1 if posterior else None]
    if posterior:
        with pytest.raises(HTTPException, match="REVERSO_REVISION_POSTERIOR"):
            reverso_cartera.validar_revision_posterior(conn, 7, 80)
    else:
        reverso_cartera.validar_revision_posterior(conn, 7, 80)
    instruccion, binds = conn.execute.call_args.args
    assert "pl.Version<a.VersionPlan" in str(instruccion)
    assert binds == {"credito": 7, "transaccion": 80}


@pytest.mark.parametrize(
    ("saldo", "revision", "retiene"),
    [(Decimal(5), FECHA, True), (Decimal(0), FECHA, False), (Decimal(5), None, False)],
)
def test_suspension_reestructurada_se_mantiene_mientras_haya_saldo_en_orden(
    monkeypatch, saldo, revision, retiene
):
    conn = Mock()
    conn.execute.return_value.scalar.return_value = 1
    conn.execute.return_value.scalar_one.return_value = revision
    origen = SimpleNamespace(Fecha=date(2026, 12, 8))
    monkeypatch.setattr(
        cartera_devengo, "_ultima_suspension", Mock(return_value=origen)
    )
    cuentas = Mock(return_value=cartera_devengo.InteresCobroSuspendido(saldo, 1, 2))
    monkeypatch.setattr(cartera_devengo, "_cuentas_y_saldo_suspenso", cuentas)
    assert cartera_devengo.retener_suspension_revision(conn, 7, FECHA) is retiene
    if revision is None:
        cuentas.assert_not_called()
    assert cartera_devengo.interes_suspendido_pendiente(conn, 7, FECHA) == saldo
