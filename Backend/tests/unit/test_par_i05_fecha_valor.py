"""PAR-I05: reverso con fecha valor, ajuste de interés y vista previa. Con saldos a mano."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

from app.modules.cuentas import intereses_ajuste as ajuste
from app.modules.cuentas import intereses_repository as repo
from app.modules.parametros.calendario import BASE_360
from app.modules.transacciones import reversos, reversos_vista

INICIO = date(2026, 12, 1)
CUENTA, GASTO, PASIVO, SUB = 501, 41, 25, 3
TASA = Decimal("3.6")  # 0,01 al día por cada 100


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    detalle: Any = error.value.detail
    return detalle["code"]


@pytest.fixture
def libro(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Cinco días devengados con 300 USD: 0,15 acumulados."""
    dias = [INICIO + timedelta(days=n) for n in range(5)]
    libro = SimpleNamespace(
        saldos=dict.fromkeys(dias, Decimal(300)),
        subproductos=dict.fromkeys(dias, SUB),
        interes=dict.fromkeys(dias, Decimal("0.03")),
        exacto=Decimal("0.15"),
        contabilizado=Decimal("0.15"),
        pagado=False,
    )
    monkeypatch.setattr(repo, "instalado", lambda _: True)
    monkeypatch.setattr(repo, "rango_procesado", lambda _: (dias[0], dias[-1]))
    monkeypatch.setattr(repo, "pagado_desde", lambda *_: libro.pagado)
    monkeypatch.setattr(
        repo,
        "al_corte",
        lambda _, dia, cuenta: [
            SimpleNamespace(
                IdCuenta=cuenta,
                Agencia="001",
                Subproducto=libro.subproductos[dia],
                Saldo=libro.saldos[dia],
            )
        ],
    )
    monkeypatch.setattr(
        repo,
        "devengado_por_dia",
        lambda _, __, desde, hasta: [
            SimpleNamespace(Fecha=d, IdPasivo=PASIVO, Tasa=TASA, Interes=i)
            for d, i in libro.interes.items()
            if desde <= d <= hasta
        ],
    )
    monkeypatch.setattr(
        repo,
        "pendientes",
        lambda *_: [
            SimpleNamespace(
                IdPasivo=PASIVO,
                Exacto=libro.exacto,
                Contabilizado=libro.contabilizado,
            )
        ],
    )
    monkeypatch.setattr(
        ajuste, "condiciones_vigentes", lambda *_, **__: {"tasa_interes_anual": TASA}
    )
    monkeypatch.setattr(
        ajuste,
        "regla_calendario_vigente",
        lambda *_: SimpleNamespace(base_dias=BASE_360),
    )
    monkeypatch.setattr(
        ajuste,
        "cuenta_contable",
        lambda _, __, rol, ___: GASTO if rol == "INTERES_GASTO" else PASIVO,
    )
    return libro


def _calcular(efecto: int, desde: date = INICIO) -> list[ajuste.Ajuste]:
    return ajuste.calcular(MagicMock(spec=Connection), {CUENTA: Decimal(efecto)}, desde)


def test_quitar_un_deposito_baja_el_interes_de_cada_dia(libro):
    (resultado,) = _calcular(-100)
    assert [d.saldo for d in resultado.dias] == [Decimal(200)] * 5
    assert resultado.interes == resultado.contabilizado == Decimal("-0.05")
    assert ajuste.lineas(resultado) == {
        ("DEBITO", PASIVO): Decimal("0.05"),
        ("CREDITO", GASTO): Decimal("0.05"),
    }


def test_devolver_un_retiro_sube_el_interes_desde_su_fecha_valor(libro):
    (resultado,) = _calcular(100, INICIO + timedelta(days=2))
    assert len(resultado.dias) == 3
    assert resultado.contabilizado == Decimal("0.03")
    assert ajuste.lineas(resultado) == {
        ("DEBITO", GASTO): Decimal("0.03"),
        ("CREDITO", PASIVO): Decimal("0.03"),
    }


def test_una_diferencia_menor_a_un_centavo_se_guarda_sin_asiento(libro):
    (resultado,) = _calcular(-1)
    assert resultado.interes == Decimal("-0.0005")
    assert resultado.contabilizado == 0
    assert ajuste.lineas(resultado) == {}


def test_dia_sin_interes_registrado_usa_la_tasa_vigente(libro):
    libro.saldos = dict.fromkeys(libro.saldos, Decimal(0))
    libro.interes, libro.exacto, libro.contabilizado = {}, Decimal(0), Decimal(0)
    (resultado,) = _calcular(100)
    assert resultado.contabilizado == Decimal("0.05")
    assert _calcular(0) == []


def test_sin_dias_devengados_no_hay_ajuste(libro, monkeypatch):
    assert _calcular(-100, INICIO + timedelta(days=5)) == []
    monkeypatch.setattr(repo, "rango_procesado", lambda _: (None, None))
    assert _calcular(-100) == []
    monkeypatch.setattr(repo, "instalado", lambda _: False)
    assert _calcular(-100) == []


def test_lo_que_no_se_puede_recalcular_se_rechaza(libro):
    with pytest.raises(HTTPException) as error:
        _calcular(-301)
    assert _codigo(error) == "SALDO_HISTORICO_INSUFICIENTE"
    libro.subproductos[INICIO + timedelta(days=3)] = 4
    with pytest.raises(HTTPException) as error:
        _calcular(-100)
    assert _codigo(error) == "INTERES_CAMBIO_PRODUCTO"
    libro.pagado = True
    with pytest.raises(HTTPException) as error:
        _calcular(-100)
    assert _codigo(error) == "INTERES_YA_PAGADO"


def test_registrar_invierte_la_plantilla_si_el_interes_baja(libro, monkeypatch):
    asiento, guardar = Mock(return_value=77), Mock()
    monkeypatch.setattr(ajuste.pago, "asiento_verificado", asiento)
    monkeypatch.setattr(repo, "guardar_ajuste", guardar)
    conn = MagicMock(spec=Connection)
    bajar, subir, minimo = _calcular(-100), _calcular(100), _calcular(-1)
    ajuste.registrar(
        conn,
        bajar + subir + minimo,
        id_transaccion=9,
        id_fecha_contable=6,
        actor=7,
        instante=datetime(2026, 12, 6, 10),
    )
    operaciones = [llamada.args[1] for llamada in asiento.call_args_list]
    assert [(o.invertida, o.importes["INTERES"]) for o in operaciones] == [
        (True, Decimal("0.05")),
        (False, Decimal("0.05")),
    ]
    assert operaciones[0].clave_evento == f"CTA-INTERES-AJUSTE:9:{CUENTA}:{PASIVO}"
    assert [c.args[3] for c in guardar.call_args_list] == [77, 77, None]


def test_guardar_ajuste_deja_el_total_y_cada_dia(libro):
    conn = MagicMock(spec=Connection)
    (resultado,) = _calcular(-100)
    repo.guardar_ajuste(conn, 9, resultado, 77)
    total, dias = (llamada.args[1] for llamada in conn.execute.call_args_list)
    assert (total["transaccion"], total["asiento"]) == (9, 77)
    assert total["contabilizado"] == Decimal("-0.05")
    assert len(dias) == 5
    assert dias[0]["corregido"] - dias[0]["anterior"] == Decimal("-0.01")


def test_gasto_y_pasivo_iguales_se_rechazan(libro):
    (resultado,) = _calcular(-100)
    resultado.id_gasto = resultado.id_pasivo
    with pytest.raises(HTTPException) as error:
        ajuste.lineas(resultado)
    assert _codigo(error) == "INTERES_ASIENTO_INVALIDO"


@pytest.mark.parametrize(
    ("dias", "abierto", "codigo"),
    [
        (-1, True, "FECHA_VALOR_INVALIDA"),
        (6, True, "FECHA_VALOR_INVALIDA"),
        (0, False, "PERIODO_CONTABLE_NO_ABIERTO"),
        (0, True, None),
        (5, True, None),
    ],
)
def test_limites_de_la_fecha_valor(monkeypatch, dias, abierto, codigo):
    monkeypatch.setattr(
        reversos.contabilidad, "obtener_por_id", lambda *_: {"fecha": INICIO}
    )
    monkeypatch.setattr(reversos.contabilidad, "periodo_abierto", lambda *_: abierto)
    argumentos = (
        MagicMock(spec=Connection),
        {"IdFechaContable": 1},
        INICIO + timedelta(days=dias),
        INICIO + timedelta(days=5),
    )
    if codigo is None:
        reversos.exigir_fecha_valor(*argumentos)
        return
    with pytest.raises(HTTPException) as error:
        reversos.exigir_fecha_valor(*argumentos)
    assert _codigo(error) == codigo


ORIGINAL: dict[str, Any] = {"IdTransaccion": 55, "IdFechaContable": 1}


@pytest.fixture
def reverso(libro, monkeypatch) -> SimpleNamespace:
    """Depósito de 100 del primer día, que se reversa el sexto."""
    hoy = INICIO + timedelta(days=5)
    monkeypatch.setattr(
        reversos.contabilidad,
        "obtener_por_id",
        lambda _, id_fecha: {"fecha": INICIO if id_fecha == 1 else hoy},
    )
    monkeypatch.setattr(reversos.contabilidad, "periodo_abierto", lambda *_: True)
    monkeypatch.setattr(
        reversos, "obtener_fecha_contable_actual", lambda _: {"fecha": hoy}
    )
    monkeypatch.setattr(
        reversos,
        "_movimientos",
        lambda *_: [{"IdCuenta": CUENTA, "TipoMovimiento": "C", "Monto": Decimal(100)}],
    )
    estado = SimpleNamespace(valor=Mock(), registrar=Mock())
    monkeypatch.setattr(reversos.repo, "registrar_fecha_valor", estado.valor)
    monkeypatch.setattr(ajuste, "registrar", estado.registrar)
    return estado


def _corregir(valor: date | None, ajustes: dict[str, str] | None) -> None:
    datos = reversos.PropuestaReverso.model_validate(
        {
            "motivo": "x",
            "idSolicitante": 7,
            "organizacion": "org",
            "ip": "127.0.0.1",
            "fechaValor": valor,
            "ajustesInteres": ajustes,
        }
    )
    reversos._corregir_intereses(
        MagicMock(spec=Connection),
        datos,
        ORIGINAL,
        [],
        [99],
        6,
        7,
        datetime(2026, 12, 6, 10),
    )


def test_la_solicitud_lleva_el_ajuste_calculado(reverso):
    conn = MagicMock(spec=Connection)
    assert reversos._ajustes_solicitados(conn, ORIGINAL, [], INICIO) == {
        str(CUENTA): "-0.05"
    }


def test_al_aplicar_se_registra_lo_mismo_que_se_aprobo(reverso, libro):
    # El reverso ya está registrado: el saldo de cada día sale corregido.
    libro.saldos = dict.fromkeys(libro.saldos, Decimal(200))
    _corregir(INICIO, {str(CUENTA): "-0.05"})
    assert reverso.valor.call_args.args[1:] == ([99], INICIO)
    (guardado,) = reverso.registrar.call_args.args[1]
    assert guardado.contabilizado == Decimal("-0.05")
    with pytest.raises(HTTPException) as error:
        _corregir(INICIO, {str(CUENTA): "-0.04"})
    assert _codigo(error) == "SOLICITUD_DESACTUALIZADA"


def test_sin_fecha_valor_o_con_la_de_hoy_nada_cambia(reverso):
    _corregir(None, None)
    reverso.registrar.assert_not_called()
    _corregir(INICIO + timedelta(days=5), {})
    reverso.valor.assert_not_called()
    assert reverso.registrar.call_args.args[1] == []


def test_vista_previa_muestra_saldo_interes_y_asientos(reverso, libro, monkeypatch):
    monkeypatch.setattr(
        reversos_vista,
        "obtener_fecha_contable_actual",
        lambda _: {"fecha": INICIO + timedelta(days=5)},
    )
    monkeypatch.setattr(reversos, "operacion_original", lambda *_, **__: ORIGINAL)
    monkeypatch.setattr(reversos, "cobros_de", lambda *_: [])
    monkeypatch.setattr(reversos, "exigir_saldo", lambda *_: None)
    monkeypatch.setattr(
        reversos_vista.repo, "movimientos_de_transaccion", lambda *_: []
    )
    monkeypatch.setattr(
        reversos_vista.contabilidad,
        "movimientos_asiento",
        lambda *_: [
            {"id_cuenta_contable": 11, "tipo_movimiento": "DEBITO", "monto": 100},
            {"id_cuenta_contable": 21, "tipo_movimiento": "CREDITO", "monto": 100},
        ],
    )
    conn = MagicMock(spec=Connection)
    conn.scalars.return_value = [8]

    def ejecutar(sql, _parametros):
        if "Cuentas.Cuenta" in str(sql):
            fila = SimpleNamespace(
                IdCuenta=CUENTA, NumeroCuenta="001-1 ", Saldo=Decimal(300)
            )
            return MagicMock(all=lambda: [fila])
        return [
            SimpleNamespace(IdCuentaContable=i, CodigoCuenta=str(i), NombreCuenta="c")
            for i in (11, 21, PASIVO, GASTO)
        ]

    conn.execute.side_effect = ejecutar
    vista = reversos_vista.consultar(conn, 55, "001", INICIO)
    (cuenta,) = vista.cuentas
    assert (cuenta.saldo_actual, cuenta.saldo_resultante) == (300, 200)
    assert (cuenta.ajuste_interes, len(cuenta.dias)) == (Decimal("-0.05"), 5)
    assert [
        (a.origen, [(m.codigo_cuenta, m.tipo_movimiento) for m in a.lineas])
        for a in vista.asientos
    ] == [
        ("Reverso", [("11", "CREDITO"), ("21", "DEBITO")]),
        ("AjusteInteres", [("25", "DEBITO"), ("41", "CREDITO")]),
    ]

    conn.scalars.return_value = []
    sin_fecha = reversos_vista.consultar(conn, 55, "001", None)
    assert sin_fecha.fecha_valor == sin_fecha.fecha_contable
    assert (sin_fecha.cuentas[0].ajuste_interes, sin_fecha.asientos) == (0, [])
