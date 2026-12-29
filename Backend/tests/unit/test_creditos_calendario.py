"""La regla de calendario del subproducto en los planes de crédito (PAR-I03, #867)."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

from app.modules.creditos import (
    abono,
    calendario_plan,
    desembolso,
    repository,
    service,
)
from app.modules.creditos.schemas import Simulacion, SimulacionRequest
from app.modules.parametros.calendario import (
    REGLA_BASE,
    ConteoMeses,
    Desplazamiento,
    Regla,
)

HOY = date(2026, 12, 28)
CONN = cast(Connection, None)
FERIADO_CANTONAL = date(2027, 1, 28)  # jueves
MUEVE = Regla(Desplazamiento.SIGUIENTE)
REALES = Regla(Desplazamiento.SIGUIENTE, 360, ConteoMeses.REALES)


class Entorno:
    regla = REGLA_BASE
    feriados: dict[str | None, set[date]]
    leidos: list[tuple[date, date, str | None]]


@pytest.fixture
def entorno(monkeypatch: pytest.MonkeyPatch) -> Entorno:
    e = Entorno()
    e.feriados, e.leidos = {"001": {FERIADO_CANTONAL}}, []

    def dias_feriados(
        _conn: Any, desde: date, hasta: date, agencia: str | None
    ) -> frozenset[date]:
        e.leidos.append((desde, hasta, agencia))
        return frozenset(e.feriados.get(agencia, set()))

    monkeypatch.setattr(
        calendario_plan.feriados_repository, "dias_feriados", dias_feriados
    )
    monkeypatch.setattr(service, "regla_calendario_vigente", lambda *_a: e.regla)
    monkeypatch.setattr(service.configuracion, "fecha_contable", lambda _c: HOY)
    monkeypatch.setattr(service.configuracion, "vigente", lambda *_a: [])
    monkeypatch.setattr(service.configuracion, "validar_tasa_vigente", lambda *_a: None)
    monkeypatch.setattr(
        repository,
        "tasas_vigentes",
        lambda *_a: [
            {
                "tasa_nominal_anual": Decimal("0.12"),
                "plazo_minimo_meses": 1,
                "plazo_maximo_meses": 60,
                "monto_minimo": Decimal(0),
                "monto_maximo": None,
            }
        ],
    )
    rubros = {
        "seguros": [
            {
                "id": 1,
                "codigo": "DESGRAVAMEN",
                "nombre": "Seguro de desgravamen",
                "tipo_calculo": "Porcentaje",
                "valor": Decimal("0.05"),
                "obligatorio": True,
            }
        ],
        "impuestos": [
            {
                "id": 2,
                "codigo": "SOLCA",
                "nombre": "Contribución SOLCA",
                "tipo_calculo": "Porcentaje",
                "valor": Decimal("0.5"),
                "obligatorio": True,
            }
        ],
    }
    monkeypatch.setattr(
        repository, "rubros_configurados", lambda _c, clase, *_a: rubros[clase]
    )
    return e


def simular(agencia: str | None = "001", **cambios: Any) -> Simulacion:
    datos = SimulacionRequest.model_validate(
        {
            "idTipoCredito": 1,
            "idSubProducto": 7,
            "monto": 1200,
            "plazoMeses": 3,
            "sistemaAmortizacion": "FRANCES",
            **cambios,
        }
    )
    return service.simular(CONN, datos, agencia=agencia)


def importes(plan: Simulacion) -> list[tuple[Decimal, ...]]:
    return [
        (c.capital, c.interes, c.total_seguros, c.total_impuestos, c.valor)
        for c in plan.plan
    ]


def codigo(error: HTTPException) -> str:
    detalle = error.detail
    assert isinstance(detalle, dict)
    return str(dict(detalle)["code"])


# ---------------------------------------------------------------------------
# Simulación
# ---------------------------------------------------------------------------


def test_sin_regla_el_plan_sale_como_siempre(entorno):
    plan = simular()
    assert [c.vencimiento for c in plan.plan] == [
        date(2027, 1, 28),
        date(2027, 2, 28),
        date(2027, 3, 28),
    ]
    assert entorno.leidos == []
    documento = plan.model_dump(mode="json", by_alias=True)
    assert "reglaCalendario" not in documento
    assert all("vencimientoOriginal" not in c for c in documento["plan"])


def test_un_feriado_cantonal_mueve_el_vencimiento_y_no_la_cuota(entorno):
    sin_regla = simular()
    entorno.regla = MUEVE
    plan = simular()

    # Jueves feriado al viernes; 28 de febrero y 28 de marzo son domingo
    assert [(c.vencimiento_original, c.vencimiento) for c in plan.plan] == [
        (date(2027, 1, 28), date(2027, 1, 29)),
        (date(2027, 2, 28), date(2027, 3, 1)),
        (date(2027, 3, 28), date(2027, 3, 29)),
    ]
    assert importes(plan) == importes(sin_regla)
    assert plan.model_dump(mode="json", by_alias=True)["reglaCalendario"] == {
        "desplazamiento": "SIGUIENTE",
        "baseDias": 360,
        "conteoMeses": "COMPLETOS",
        "inicio": "2026-12-28",
    }


def test_el_feriado_de_otra_ciudad_no_mueve_el_vencimiento(entorno):
    entorno.regla = MUEVE
    primera = simular(agencia="002").plan[0]
    assert primera.vencimiento == date(2027, 1, 28)
    assert primera.vencimiento_original is None


def test_con_dias_reales_el_interes_cuenta_los_dias_de_cada_periodo(entorno):
    entorno.regla = REALES
    plan = simular()
    # 31 días hasta el 28 de enero: 1200 x 12 % x 31 / 360. Mover el pago no agrega días.
    assert plan.plan[0].interes == Decimal("12.40")
    assert calendario_plan.dias_del_plan(plan) == [31, 31, 28]
    assert plan.plan[-1].saldo_final == 0


def test_el_documento_guardado_conserva_la_regla(entorno):
    entorno.regla = REALES
    plan = simular()
    leido = Simulacion.model_validate_json(plan.model_dump_json())
    assert leido == plan
    assert calendario_plan.regla_de(leido) == REALES


@pytest.mark.parametrize("primero", ["2026-12-28", "2026-12-27"])
def test_el_primer_vencimiento_es_posterior_a_la_fecha_del_credito(entorno, primero):
    with pytest.raises(HTTPException) as error:
        simular(fechaPrimerVencimiento=primero)
    assert error.value.status_code == 422
    assert codigo(error.value) == "PRIMER_VENCIMIENTO_INVALIDO"


def test_mover_al_dia_anterior_no_deja_el_primer_pago_en_el_pasado(entorno):
    entorno.regla = Regla(Desplazamiento.ANTERIOR)
    entorno.feriados["001"] = {date(2026, 12, 29)}
    with pytest.raises(HTTPException) as error:
        simular(fechaPrimerVencimiento="2026-12-29")
    assert codigo(error.value) == "PRIMER_VENCIMIENTO_INVALIDO"


def test_rechaza_un_plan_cuya_primera_cuota_no_cubre_el_interes(entorno):
    entorno.regla = REALES
    with pytest.raises(HTTPException) as error:
        simular(plazoMeses=48, fechaPrimerVencimiento="2029-12-28")
    assert error.value.status_code == 422
    assert codigo(error.value) == "PLAN_NO_AMORTIZA"


# ---------------------------------------------------------------------------
# Desembolso: la fecha real reprograma el plan aprobado
# ---------------------------------------------------------------------------


def desembolsar(plan: Simulacion, fecha: date) -> Simulacion:
    return calendario_plan.al_desembolso(
        CONN,
        plan,
        fecha=fecha,
        primer_vencimiento=desembolso.sumar_meses(fecha, 1),
        sistema="Frances",
        agencia="001",
    )


def test_un_plan_sin_regla_no_se_toca_al_desembolsar(entorno):
    plan = simular()
    assert desembolsar(plan, date(2027, 1, 4)) is plan
    assert entorno.leidos == []


def test_el_desembolso_usa_la_regla_aprobada_y_no_la_vigente(entorno):
    entorno.regla = MUEVE
    aprobado = simular()
    entorno.regla = REGLA_BASE
    final = desembolsar(aprobado, date(2026, 12, 31))

    # 31 de enero y 28 de febrero de 2027 son domingo
    assert [c.vencimiento for c in final.plan] == [
        date(2027, 2, 1),
        date(2027, 3, 1),
        date(2027, 3, 31),
    ]
    assert [c.vencimiento_original for c in final.plan] == [
        date(2027, 1, 31),
        date(2027, 2, 28),
        None,
    ]
    assert importes(final) == importes(aprobado)
    assert final.regla_calendario is not None
    assert final.regla_calendario.inicio == date(2026, 12, 31)


def test_con_dias_reales_el_desembolso_recalcula_solo_el_interes(entorno):
    entorno.regla = REALES
    aprobado = simular()
    final = desembolsar(aprobado, date(2027, 2, 1))

    assert calendario_plan.dias_del_plan(final) == [28, 31, 30]
    assert final.plan[0].interes == Decimal("11.20")  # 1200 x 12 % x 28 / 360
    assert sum(c.capital for c in final.plan) == Decimal(1200)
    assert final.plan[-1].saldo_final == 0
    assert final.total_impuestos == aprobado.total_impuestos
    assert sum(c.total_impuestos for c in final.plan) == aprobado.total_impuestos
    assert final.condiciones_seguro == aprobado.condiciones_seguro
    assert final.costo_total == sum(c.valor for c in final.plan)
    assert final.total_intereses == sum(c.interes for c in final.plan)


def test_el_plan_final_conserva_las_fechas_movidas(entorno):
    entorno.regla = MUEVE
    aprobado = simular()
    fecha = date(2026, 12, 31)
    final = desembolso.plan_final(
        desembolsar(aprobado, fecha),
        Decimal(1200),
        aprobado.total_impuestos,
        desembolso.sumar_meses(fecha, 1),
    )
    assert final.plan[0].vencimiento == date(2027, 2, 1)
    assert final.plan[0].vencimiento_original == date(2027, 1, 31)
    assert final.total_impuestos == 0
    assert final.regla_calendario is not None


# ---------------------------------------------------------------------------
# Abono a capital
# ---------------------------------------------------------------------------


def abonar(plan: Simulacion, fecha: date, pagadas: int = 0) -> abono.RevisionAbono:
    pendientes = plan.plan[pagadas:]
    conn = Mock()
    conn.execute.side_effect = [
        Mock(
            one=lambda: SimpleNamespace(
                CapitalPendiente=sum((c.capital for c in pendientes), Decimal(0)),
                TasaNominalAnual=plan.tasa_nominal_anual,
                PlanEstructurado=plan.model_dump_json(),
                IdSolicitud=10,
                VersionPlan=2,
                FechaDesembolso=HOY,
                SistemaAmortizacion="FRANCES",
            )
        ),
        Mock(
            all=lambda: [
                SimpleNamespace(
                    IdCuota=c.numero,
                    Numero=c.numero,
                    Vencimiento=c.vencimiento,
                    Capital=c.capital,
                    Interes=c.interes,
                    Seguros=c.total_seguros,
                    Impuestos=c.total_impuestos,
                    InteresDevengadoAlInicio=None,
                )
                for c in pendientes
            ]
        ),
        Mock(
            scalar_one=lambda: plan.plan[pagadas - 1].vencimiento if pagadas else None
        ),
    ]
    return abono.calcular(conn, 11, fecha, Decimal(100), abono.ModalidadAbono.CUOTA)


def test_el_abono_conserva_los_vencimientos_pactados(entorno):
    entorno.regla = MUEVE
    plan = simular()
    leidos = len(entorno.leidos)
    nuevo = abonar(plan, date(2027, 2, 3), pagadas=1).nuevo

    assert [(c.numero, c.vencimiento_original, c.vencimiento) for c in nuevo.plan] == [
        (2, date(2027, 2, 28), date(2027, 3, 1)),
        (3, date(2027, 3, 28), date(2027, 3, 29)),
    ]
    assert len(entorno.leidos) == leidos  # un feriado nuevo no mueve lo pactado
    assert nuevo.regla_calendario is not None
    assert nuevo.regla_calendario.inicio == date(2027, 1, 28)


def test_el_abono_con_dias_reales_cuenta_desde_la_fecha_contractual(entorno):
    entorno.regla = REALES
    plan = simular()
    nuevo = abonar(plan, date(2027, 2, 3), pagadas=1).nuevo

    assert calendario_plan.dias_del_plan(nuevo) == [31, 28]
    ultima = nuevo.plan[-1]
    assert ultima.interes == (
        ultima.saldo_inicial * Decimal("0.12") * 28 / 360
    ).quantize(Decimal("0.01"))
    assert ultima.saldo_final == 0

    # Un segundo abono, con la cuota 2 ya pagada, sigue contando desde su fecha contractual
    otro = abonar(nuevo, date(2027, 3, 3), pagadas=1).nuevo
    assert calendario_plan.dias_del_plan(otro) == [28]
    assert otro.plan[0].vencimiento == date(2027, 3, 29)
