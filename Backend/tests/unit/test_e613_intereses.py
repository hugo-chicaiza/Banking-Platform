from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.contabilidad.cierre_diario import ContextoCierre, Dia
from app.modules.cuentas import intereses
from app.modules.cuentas import intereses_pago as pago
from app.modules.cuentas import intereses_repository as repo
from app.modules.parametros.calendario import Regla
from tests.sesion import USUARIO

INICIO = date(2026, 12, 1)


def test_devengo_diario_incluye_precision_de_seis_decimales():
    assert intereses.interes_diario(Decimal("1000.00"), Decimal("1.5")) == Decimal(
        "0.041667"
    )


@pytest.mark.parametrize(
    ("corte", "periodicidad", "resultado"),
    [
        (date(2026, 12, 31), None, True),
        (date(2026, 12, 30), "Mensual", False),
        (date(2026, 12, 15), "Quincenal", True),
        (date(2026, 10, 31), "Trimestral", False),
    ],
)
def test_capitalizacion_respeta_el_periodo(corte, periodicidad, resultado):
    assert intereses.corresponde_pago(corte, periodicidad) == resultado


def test_devengo_recupera_dias_en_orden_y_no_repite_el_corte(monkeypatch):
    procesados = []
    monkeypatch.setattr(
        intereses, "get_settings", lambda: SimpleNamespace(e613_inicio_devengo=INICIO)
    )
    monkeypatch.setattr(intereses.contabilidad, "bloquear_contabilizacion", Mock())
    monkeypatch.setattr(
        repo,
        "rango_procesado",
        lambda _: (procesados[0], procesados[-1]) if procesados else (None, None),
    )
    monkeypatch.setattr(
        intereses, "_procesar_dia", lambda _, corte, *__: procesados.append(corte)
    )
    dia = Dia(20, date(2026, 12, 4))
    contexto = ContextoCierre(USUARIO, 8, "")
    intereses.aplicar(Mock(), dia, contexto)
    intereses.aplicar(Mock(), dia, contexto)
    assert procesados == [date(2026, 12, n) for n in range(1, 5)]


def test_cero_no_genera_devengo_y_la_tasa_se_resuelve_por_fecha(monkeypatch):
    fechas = []
    tasas = {
        INICIO: Decimal(0),
        date(2026, 12, 2): Decimal("1.5"),
        date(2026, 12, 3): Decimal(3),
    }

    def condiciones(_, subproducto, fecha, canal, *, incluir_reemplazadas):
        assert incluir_reemplazadas is True
        fechas.append((subproducto, fecha, canal))
        return {
            "id_condicion": fecha.day,
            "tasa_interes_anual": tasas[fecha],
            "periodicidad_interes": None,
        }

    monkeypatch.setattr(repo, "pendientes", lambda *args: [])
    monkeypatch.setattr(repo, "guardar_dia", Mock())
    monkeypatch.setattr(
        repo,
        "al_corte",
        lambda *args: [
            SimpleNamespace(
                IdCuenta=10, Agencia="001", Subproducto=5, Saldo=Decimal(1000)
            ),
        ],
    )
    monkeypatch.setattr(intereses, "condiciones_vigentes", condiciones)
    # Desde el día 3 el subproducto se calcula con base de 365 días
    monkeypatch.setattr(
        intereses,
        "regla_calendario_vigente",
        lambda _, sub, fecha: Regla(base_dias=365 if fecha.day == 3 else 360),
    )
    monkeypatch.setattr(intereses, "cuenta_contable", lambda *args: 25)
    guardar = Mock()
    monkeypatch.setattr(intereses, "_guardar_grupo", guardar)
    dia = Dia(20, date(2026, 12, 3))
    contexto = ContextoCierre(USUARIO, 8, "")
    for fecha in tasas:
        intereses._procesar_dia(Mock(), fecha, dia, contexto)
    assert fechas == [(5, fecha, "SIS") for fecha in tasas]
    assert [llamada.args[-1][0]["interes"] for llamada in guardar.call_args_list] == [
        Decimal("0.041667"),
        Decimal("0.082192"),
    ]


def test_rechaza_un_asiento_que_no_corresponde_al_devengo(monkeypatch):
    monkeypatch.setattr(pago, "generar_asiento", lambda *_: 7)
    monkeypatch.setattr(
        pago.contabilidad,
        "movimientos_asiento",
        lambda *_: [
            {
                "tipo_movimiento": "DEBITO",
                "id_cuenta_contable": 10,
                "monto": Decimal("0.04"),
            },
        ],
    )
    with pytest.raises(HTTPException, match="409"):
        pago.asiento_verificado(Mock(), Mock(), {("CREDITO", 20): Decimal("0.04")})


def test_resumen_exige_agencia_y_distingue_cobertura_pendiente(monkeypatch):
    registro = SimpleNamespace(
        TipoCuenta="Ahorro", FechaActivacion=datetime(2026, 12, 1), Estado="Activa"
    )
    monkeypatch.setattr(
        repo, "cuenta", lambda _, __, agencia: registro if agencia == "001" else None
    )
    monkeypatch.setattr(repo, "instalado", lambda _: True)
    monkeypatch.setattr(repo, "rango_procesado", lambda _: (INICIO, date(2026, 12, 2)))
    monkeypatch.setattr(
        repo,
        "pendientes",
        lambda *args: [SimpleNamespace(Contabilizado=Decimal("0.04"))],
    )
    monkeypatch.setattr(
        intereses, "get_settings", lambda: SimpleNamespace(e613_inicio_devengo=INICIO)
    )
    monkeypatch.setattr(
        intereses,
        "obtener_fecha_contable_actual",
        lambda _: {"fecha": date(2026, 12, 4)},
    )
    assert (
        intereses.resumen(Mock(), 10, "001", incluir_periodos=False).estado
        == "Pendiente"
    )
    with pytest.raises(HTTPException, match="404"):
        intereses.resumen(Mock(), 10, "002", incluir_periodos=False)
