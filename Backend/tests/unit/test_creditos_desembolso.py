from datetime import UTC, date, datetime
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

from app.modules.creditos import configuracion, desembolso
from app.modules.creditos.amortizacion import calcular_plan
from app.modules.creditos.desembolso import (
    capital_por_bandas,
    plan_final,
    repartir_cartera,
)
from app.modules.creditos.schemas import Simulacion, SistemaAmortizacion


def test_solca_retenido_se_excluye_de_las_cuotas_del_plan_final():
    principal = Decimal("2500.00")
    impuesto = Decimal("12.50")
    primer_pago = date(2027, 1, 31)
    cuotas = calcular_plan(
        monto=principal,
        plazo_meses=3,
        tasa_nominal_anual=Decimal("0.1"),
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=date(2027, 1, 1),
        seguros=[],
        impuestos=[{"tipo_calculo": "Porcentaje", "valor": Decimal("0.50")}],
    )
    aprobado = Simulacion(
        tasa_nominal_anual=Decimal("0.1"),
        cuota_referencial=cuotas[0].valor,
        total_intereses=sum((c.interes for c in cuotas), Decimal(0)),
        total_seguros=Decimal(0),
        total_impuestos=impuesto,
        costo_total=sum((c.valor for c in cuotas), Decimal(0)),
        plan=cuotas,
    )

    resultado = plan_final(aprobado, principal, impuesto, primer_pago)
    assert principal - impuesto == Decimal("2487.50")
    assert resultado.plan[0].vencimiento == primer_pago
    assert resultado.plan[1].vencimiento == date(2027, 2, 28)
    assert sum(c.capital for c in resultado.plan) == principal
    assert all(c.total_impuestos == 0 for c in resultado.plan)
    assert resultado.costo_total == aprobado.costo_total - impuesto
    assert aprobado.total_impuestos == impuesto

    with pytest.raises(HTTPException) as error:
        plan_final(aprobado, principal, Decimal("13.00"), primer_pago)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["code"] == "PLAN_DESACTUALIZADO"


def test_cartera_multibanda_cuadra_neto_y_solca(monkeypatch):
    from unittest.mock import MagicMock

    from app.modules.contabilidad import asientos
    from app.modules.creditos.desembolso import repartir_cartera

    imputable = {"Estado": True, "EsImputable": True, "CodigoCuenta": "140205"}
    monkeypatch.setattr(
        asientos.repository, "cuenta_para_plantilla", lambda *_: imputable
    )
    plantilla = [
        {
            "OrigenCuenta": "PRODUCTO",
            "CodigoRol": "CARTERA",
            "TipoMovimiento": "DEBITO",
            "ComponenteImporte": componente,
            "IdCuentaContable": None,
        }
        for componente in ("PRINCIPAL", "IMPUESTO")
    ] + [
        {
            **imputable,
            "TipoMovimiento": "CREDITO",
            "ComponenteImporte": componente,
            "IdCuentaContable": cuenta,
        }
        for componente, cuenta in (("PRINCIPAL", 3), ("IMPUESTO", 4))
    ]
    importes = {"PRINCIPAL": Decimal("2487.50"), "IMPUESTO": Decimal("12.50")}
    distribucion = repartir_cartera(
        {1: Decimal(1000), 2: Decimal(1500)}, Decimal("12.50")
    )
    lineas = asientos.resolver_lineas(
        plantilla, importes, conn=MagicMock(), distribuciones=distribucion
    )
    assert sum(l["monto"] for l in lineas if l["cuenta"] == 1) == 1000
    assert sum(l["monto"] for l in lineas if l["cuenta"] == 2) == 1500
    assert [l["monto"] for l in lineas if l["lado"] == "CREDITO"] == [
        Decimal("2487.50"),
        Decimal("12.50"),
    ]

    with pytest.raises(asientos.ErrorContable, match="no coincide"):
        asientos.resolver_lineas(
            plantilla,
            importes,
            conn=MagicMock(),
            distribuciones={
                ("PRODUCTO", "CARTERA", "PRINCIPAL"): {1: Decimal("2487.49")}
            },
        )


@pytest.mark.parametrize(
    ("principal", "impuesto"),
    [
        (Decimal("100.00"), Decimal("100.00")),
        (Decimal("100.00"), Decimal("-0.01")),
        (Decimal("100.001"), Decimal("1.00")),
    ],
)
def test_repartir_cartera_rechaza_capital_o_impuesto_invalido(principal, impuesto):
    with pytest.raises(ValueError, match="Capital por auxiliar"):
        repartir_cartera({1: principal}, impuesto)


def test_repartir_cartera_conserva_centavos_con_auxiliares_ordenados():
    distribucion = repartir_cartera(
        {9: Decimal("100.00"), 2: Decimal("200.00")}, Decimal("1.01")
    )
    principal = distribucion[("PRODUCTO", "CARTERA", "PRINCIPAL")]
    impuesto = distribucion[("PRODUCTO", "CARTERA", "IMPUESTO")]
    assert sum(principal.values()) == Decimal("298.99")
    assert sum(impuesto.values()) == Decimal("1.01")
    assert sum(principal.values()) + sum(impuesto.values()) == Decimal("300.00")


def test_capital_por_bandas_usa_bandas_vigentes_y_auxiliares(monkeypatch):
    plan = calcular_plan(
        monto=Decimal("250.00"),
        plazo_meses=2,
        tasa_nominal_anual=Decimal("0.1"),
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=date(2027, 1, 31),
        seguros=[],
        impuestos=[],
    )
    monkeypatch.setattr(
        configuracion,
        "vigente",
        lambda *_args, **_kwargs: [
            {
                "estadoCartera": "PorVencer",
                "diasDesde": 1,
                "diasHasta": 30,
                "nombre": "01",
            },
            {
                "estadoCartera": "PorVencer",
                "diasDesde": 31,
                "diasHasta": None,
                "nombre": "02",
            },
        ],
    )
    monkeypatch.setattr(desembolso, "cuenta_contable", lambda *_args: 900 + _args[-1])
    resultado = capital_por_bandas(
        cast(Connection, object()),
        3,
        date(2027, 1, 1),
        Simulacion(
            tasa_nominal_anual=Decimal("0.1"),
            cuota_referencial=plan[0].valor,
            total_intereses=sum((c.interes for c in plan), Decimal(0)),
            total_seguros=Decimal(0),
            total_impuestos=Decimal(0),
            costo_total=sum((c.valor for c in plan), Decimal(0)),
            plan=plan,
        ),
    )
    assert resultado == {901: plan[0].capital, 902: plan[1].capital}


def test_capital_por_bandas_falla_cerrado_si_no_hay_banda(monkeypatch):
    monkeypatch.setattr(configuracion, "vigente", lambda *_args, **_kwargs: [])
    with pytest.raises(HTTPException) as error:
        capital_por_bandas(
            cast(Connection, object()),
            3,
            date(2027, 1, 1),
            Simulacion(
                tasa_nominal_anual=Decimal("0.1"),
                cuota_referencial=Decimal("1.00"),
                total_intereses=Decimal(0),
                total_seguros=Decimal(0),
                total_impuestos=Decimal(0),
                costo_total=Decimal("1.00"),
                plan=[],
            ),
        )
    assert cast(dict[str, str], error.value.detail)["code"] == "BANDAS_NO_CONFIGURADAS"


def test_validar_desembolso_requiere_aprobacion_distinta_y_requisitos(monkeypatch):
    from unittest.mock import Mock

    from app.modules.creditos import desembolso

    class Resultado:
        def __init__(self, fila=None, escalar=None):
            self.fila, self.escalar = fila, escalar

        def mappings(self):
            return self

        def one_or_none(self):
            return self.fila

        def scalar(self):
            return self.escalar

    solicitud = {
        "CreadoPor": 10,
        "AprobadoPor": 11,
        "IdCuentaDestino": 90,
        "IdCliente": 4,
        "EstadoCliente": "Activo",
    }
    conn = Mock()
    conn.execute.side_effect = [
        Resultado(fila=solicitud),
        Resultado(escalar=None),
        Resultado(escalar=1),
    ]
    monkeypatch.setattr(desembolso, "evaluar_requisitos", lambda *_a, **_k: [])

    assert (
        desembolso.validar_desembolso(
            conn, id_solicitud=7, agencia="001", actor=12, fecha=date(2026, 12, 1)
        )
        == solicitud
    )
    assert conn.execute.call_count == 3


@pytest.mark.parametrize("actor", [10, 11])
def test_validar_desembolso_rechaza_creador_o_aprobador(actor, monkeypatch):
    from unittest.mock import Mock

    from app.modules.creditos import desembolso

    class Resultado:
        def mappings(self):
            return self

        def one_or_none(self):
            return {"CreadoPor": 10, "AprobadoPor": 11}

    conn = Mock()
    conn.execute.return_value = Resultado()
    with pytest.raises(HTTPException) as error:
        desembolso.validar_desembolso(
            conn, id_solicitud=7, agencia="001", actor=actor, fecha=date(2026, 12, 1)
        )
    assert cast(dict[str, str], error.value.detail)["code"] == "SEGREGACION_DESEMBOLSO"


def _simulacion_con_plan():
    cuotas = calcular_plan(
        monto=Decimal("100.00"),
        plazo_meses=1,
        tasa_nominal_anual=Decimal("0.12"),
        sistema=SistemaAmortizacion.FRANCES,
        primer_vencimiento=date(2027, 1, 31),
        seguros=[],
        impuestos=[],
    )
    return Simulacion(
        tasa_nominal_anual=Decimal("0.12"),
        cuota_referencial=cuotas[0].valor,
        total_intereses=cuotas[0].interes,
        total_seguros=Decimal(0),
        total_impuestos=Decimal(0),
        costo_total=cuotas[0].valor,
        plan=cuotas,
    )


def test_registrar_credito_persiste_resumen_plan_cuotas_y_evento():
    conn = Mock()
    conn.in_transaction.return_value = True
    conn.execute.side_effect = [
        Mock(scalar_one=Mock(return_value=101)),
        Mock(scalar_one=Mock(return_value=1)),
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        Mock(),
        Mock(),
    ]

    resultado = desembolso.registrar_credito(
        conn, 7, 12, "CR-7", date(2026, 12, 7), _simulacion_con_plan()
    )

    assert resultado == 101
    assert conn.execute.call_count == 8
    assert conn.execute.call_args_list[0].args[1]["numero"] == "CR-7"
    assert conn.execute.call_args_list[-1].args[1]["actor"] == 12


def test_registrar_credito_requiere_transaccion_activa():
    conn = Mock()
    conn.in_transaction.return_value = False

    with pytest.raises(RuntimeError, match="transacción activa"):
        desembolso.registrar_credito(
            conn, 7, 12, "CR-7", date(2026, 12, 7), _simulacion_con_plan()
        )

    conn.execute.assert_not_called()


@pytest.mark.parametrize("valor", [None, "{mal-json}"])
def test_cargar_plan_aprobado_rechaza_instantanea_invalida(valor):
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = valor

    with pytest.raises(HTTPException) as error:
        desembolso.cargar_plan_aprobado(conn, 7, 2)

    assert error.value.status_code == 409
    assert (
        cast(dict[str, str], error.value.detail)["code"]
        == "PLAN_APROBADO_NO_REPRODUCIBLE"
    )


def test_cargar_plan_aprobado_reproduce_instantanea_json():
    plan = _simulacion_con_plan()
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = plan.model_dump_json()

    assert desembolso.cargar_plan_aprobado(conn, 7, 2) == plan


@pytest.mark.parametrize("porcentaje", [None, True, Decimal("100.01"), -1])
def test_deposito_garantia_rechaza_porcentaje_invalido(porcentaje, monkeypatch):
    from app.modules.parametros import general

    monkeypatch.setattr(general, "valor", lambda *_: porcentaje)
    with pytest.raises(HTTPException) as error:
        desembolso.constituir_deposito_garantia(
            Mock(),
            solicitud=7,
            version=2,
            credito=101,
            cuenta=10,
            agencia="001",
            actor=12,
            fecha=date(2026, 12, 7),
            principal=Decimal("100.00"),
        )
    assert cast(dict[str, str], error.value.detail)["code"] == "GARANTIA_NO_CONFIGURADA"


def test_deposito_garantia_sin_porcentaje_no_crea_retencion(monkeypatch):
    from app.modules.parametros import general

    monkeypatch.setattr(general, "valor", lambda *_: Decimal(0))
    conn = Mock()

    assert (
        desembolso.constituir_deposito_garantia(
            conn,
            solicitud=7,
            version=2,
            credito=101,
            cuenta=10,
            agencia="001",
            actor=12,
            fecha=date(2026, 12, 7),
            principal=Decimal("100.00"),
        )
        is None
    )
    conn.execute.assert_not_called()


def test_deposito_garantia_exige_evidencia_validada(monkeypatch):
    from app.modules.parametros import general

    monkeypatch.setattr(general, "valor", lambda *_: Decimal(10))
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = None

    with pytest.raises(HTTPException) as error:
        desembolso.constituir_deposito_garantia(
            conn,
            solicitud=7,
            version=2,
            credito=101,
            cuenta=10,
            agencia="001",
            actor=12,
            fecha=date(2026, 12, 7),
            principal=Decimal("100.00"),
        )

    assert cast(dict[str, object], error.value.detail)["bloqueos"] == [
        "GARANTIA_CONSTITUIDA"
    ]


def test_deposito_garantia_constituye_retencion_con_referencia_validada(monkeypatch):
    from app.modules.cuentas import retenciones
    from app.modules.parametros import general

    monkeypatch.setattr(general, "valor", lambda *_: Decimal(10))
    monkeypatch.setattr(retenciones, "cuenta", lambda *_: {"IdCuenta": 10})
    alta = Mock(return_value=55)
    monkeypatch.setattr(retenciones, "crear_retencion", alta)
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = "evidencia-77"

    resultado = desembolso.constituir_deposito_garantia(
        conn,
        solicitud=7,
        version=2,
        credito=101,
        cuenta=10,
        agencia="001",
        actor=12,
        fecha=date(2026, 12, 7),
        principal=Decimal("100.00"),
    )

    assert resultado == 55
    datos_alta = alta.call_args.args[2]
    assert datos_alta.documento_referencia == "evidencia-77"
    assert datos_alta.monto == Decimal("10.00")
    assert conn.execute.call_count == 2


def test_liberar_deposito_rechaza_credito_ausente_y_omite_si_no_hay_retenida(
    monkeypatch,
):
    conn = Mock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = None
    with pytest.raises(HTTPException) as error:
        desembolso.liberar_deposito_garantia(conn, 101, 12)
    assert cast(dict[str, str], error.value.detail)["code"] == "CREDITO_NO_ENCONTRADO"

    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "IdCuentaDesembolso": 10,
        "IdRetencionGarantia": None,
    }
    assert desembolso.liberar_deposito_garantia(conn, 101, 12) is None
    assert conn.execute.call_count == 2


def test_contabilizar_desembolso_falla_si_no_hay_fecha_contable(monkeypatch):
    monkeypatch.setattr(desembolso.contabilidad_repo, "obtener_por_id", lambda *_: None)

    with pytest.raises(HTTPException) as error:
        desembolso.contabilizar_desembolso(
            Mock(),
            id_transaccion=30,
            actor=12,
            agencia="001",
            id_fecha_contable=4,
            instante=datetime(2026, 12, 7, tzinfo=UTC),
            subproducto_credito=3,
            subproducto_destino=4,
            cuenta_solca=None,
            impuesto=Decimal(0),
            plan=_simulacion_con_plan(),
        )

    assert (
        cast(dict[str, str], error.value.detail)["code"]
        == "FECHA_CONTABLE_NO_DISPONIBLE"
    )


def test_contabilizar_desembolso_rechaza_solca_sin_auxiliar(monkeypatch):
    fecha = date(2026, 12, 7)
    monkeypatch.setattr(
        desembolso.contabilidad_repo, "obtener_por_id", lambda *_: {"fecha": fecha}
    )
    monkeypatch.setattr(desembolso, "capital_por_bandas", lambda *_: {1: Decimal(100)})
    monkeypatch.setattr(desembolso, "cuenta_contable", lambda *_a, **_k: 2)

    with pytest.raises(HTTPException) as error:
        desembolso.contabilizar_desembolso(
            Mock(),
            id_transaccion=30,
            actor=12,
            agencia="001",
            id_fecha_contable=4,
            instante=datetime(2026, 12, 7, tzinfo=UTC),
            subproducto_credito=3,
            subproducto_destino=4,
            cuenta_solca=None,
            impuesto=Decimal(10),
            plan=_simulacion_con_plan(),
        )

    assert cast(dict[str, str], error.value.detail)["code"] == "SOLCA_SIN_AUXILIAR"


@pytest.mark.parametrize("auxiliares_validos", [True, False])
def test_contabilizar_desembolso_compara_asiento_con_esperado(
    monkeypatch, auxiliares_validos
):
    fecha = date(2026, 12, 7)
    monkeypatch.setattr(
        desembolso.contabilidad_repo, "obtener_por_id", lambda *_: {"fecha": fecha}
    )
    monkeypatch.setattr(desembolso, "capital_por_bandas", lambda *_: {1: Decimal(100)})
    monkeypatch.setattr(desembolso, "cuenta_contable", lambda *_a, **_k: 2)
    monkeypatch.setattr(desembolso, "generar_asiento", lambda *_a, **_k: 77)
    movimientos = [
        {"tipo_movimiento": "DEBITO", "id_cuenta_contable": 1, "monto": Decimal(100)},
        {"tipo_movimiento": "CREDITO", "id_cuenta_contable": 2, "monto": Decimal(90)},
        {"tipo_movimiento": "CREDITO", "id_cuenta_contable": 3, "monto": Decimal(10)},
    ]
    if not auxiliares_validos:
        movimientos[1] = {**movimientos[1], "monto": Decimal(89)}
    monkeypatch.setattr(
        desembolso.contabilidad_repo, "movimientos_asiento", lambda *_: movimientos
    )

    if auxiliares_validos:
        assert (
            desembolso.contabilizar_desembolso(
                Mock(),
                id_transaccion=30,
                actor=12,
                agencia="001",
                id_fecha_contable=4,
                instante=datetime(2026, 12, 7, tzinfo=UTC),
                subproducto_credito=3,
                subproducto_destino=4,
                cuenta_solca=3,
                impuesto=Decimal(10),
                plan=_simulacion_con_plan(),
            )
            == 77
        )
    else:
        with pytest.raises(HTTPException) as error:
            desembolso.contabilizar_desembolso(
                Mock(),
                id_transaccion=30,
                actor=12,
                agencia="001",
                id_fecha_contable=4,
                instante=datetime(2026, 12, 7, tzinfo=UTC),
                subproducto_credito=3,
                subproducto_destino=4,
                cuenta_solca=3,
                impuesto=Decimal(10),
                plan=_simulacion_con_plan(),
            )
        assert (
            cast(dict[str, str], error.value.detail)["code"]
            == "ASIENTO_DESEMBOLSO_INVALIDO"
        )
