from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from app.modules.creditos import cartera_devengo, devengo_cierre, pagos
from app.modules.creditos.devengo import BaseDevengo

FECHA = date(2026, 12, 9)
BASE = BaseDevengo(7, "001", 4, "ORIGINAL", Decimal(100), Decimal("0.16"))


@pytest.mark.parametrize("suspender", [True, False])
def test_transicion_contabiliza_capital_e_interes_y_encola_auditoria(
    monkeypatch: pytest.MonkeyPatch, suspender: bool
) -> None:
    conn = Mock()
    primera, segunda, escritura = Mock(), Mock(), Mock()
    primera.one_or_none.return_value = (
        None
        if suspender
        else SimpleNamespace(
            Fecha=date(2026, 12, 8),
            Suspendida=True,
            InteresSuspenso=Decimal(3),
            IdAsientoInteres=200,
        )
    )
    segunda.one.return_value = SimpleNamespace(
        Devengado=Decimal(5), Anterior=Decimal(0), SinImputacion=0, Cobrado=Decimal(2)
    )
    conn.execute.side_effect = (
        [primera, segunda, escritura] if suspender else [primera, escritura]
    )
    monkeypatch.setattr(
        cartera_devengo,
        "_cuentas_y_saldo_suspenso",
        lambda *_: cartera_devengo.InteresCobroSuspendido(Decimal(3), 12, 13),
    )
    origen, destino = ({1: Decimal(100)}, {2: Decimal(30), 3: Decimal(70)})
    if not suspender:
        origen, destino = destino, origen
    monkeypatch.setattr(cartera_devengo, "_cartera_origen", lambda *_: origen)
    monkeypatch.setattr(cartera_devengo, "_cartera_destino", lambda *_: destino)
    codigos = {
        i: codigo for i, codigo in enumerate(("160310", "510410", "710910", "7209"), 10)
    }
    roles = dict(
        zip(
            (
                "INTERES_POR_COBRAR",
                "INTERES_GANADO",
                "INTERES_SUSPENSO",
                "CONTRA_INTERES_SUSPENSO",
            ),
            codigos,
            strict=True,
        )
    )
    monkeypatch.setattr(
        cartera_devengo,
        "cuenta_contable",
        lambda _conn, _producto, rol, _fecha, **_: roles[rol],
    )
    monkeypatch.setattr(
        cartera_devengo.repository,
        "cuenta_para_plantilla",
        lambda _conn, id_: {"CodigoCuenta": codigos[id_]},
    )
    monkeypatch.setattr(
        cartera_devengo.repository,
        "movimientos_asiento",
        lambda *_: [{"id_cuenta_contable": i} for i in codigos],
    )
    asentar = Mock(side_effect=[101, 102])
    auditoria = Mock()
    monkeypatch.setattr(cartera_devengo, "_asentar", asentar)
    monkeypatch.setattr(cartera_devengo, "encolar_evento", auditoria)

    cartera_devengo.transicion(
        conn, BASE, FECHA, 15, 9, datetime(2026, 12, 9), suspender
    )

    capital, interes = (llamada.args[2] for llamada in asentar.call_args_list)
    assert capital["DEBITO" if suspender else "CREDITO", 2] == Decimal(30)
    assert capital["DEBITO" if suspender else "CREDITO", 3] == Decimal(70)
    assert capital["CREDITO" if suspender else "DEBITO", 1] == Decimal(100)
    assert interes["DEBITO" if suspender else "CREDITO", 12] == Decimal(3)
    assert interes["CREDITO" if suspender else "DEBITO", 13] == Decimal(3)
    assert interes["CREDITO" if suspender else "DEBITO", 10] == Decimal(3)
    assert interes["DEBITO" if suspender else "CREDITO", 11] == Decimal(3)
    assert conn.execute.call_args.args[1]["cartera"] == (
        "NoDevenga" if suspender else "PorVencer"
    )
    assert auditoria.call_args.kwargs["codigo"] == "CRE_ESTADO_CARTERA"
    assert auditoria.call_args.kwargs["cambios"]["idAsientoInteres"] == 102


@pytest.mark.parametrize("suspendida", [True, False])
def test_auxiliares_seleccionados_segun_estado_de_cada_cuota(
    monkeypatch: pytest.MonkeyPatch, suspendida: bool
) -> None:
    conn = Mock()
    conn.execute.return_value.all.return_value = [
        SimpleNamespace(Vencimiento=date(2026, 12, 7), Pendiente=Decimal(30)),
        SimpleNamespace(Vencimiento=date(2026, 12, 10), Pendiente=Decimal(70)),
        SimpleNamespace(Vencimiento=FECHA, Pendiente=Decimal(0)),
    ]
    monkeypatch.setattr(
        cartera_devengo.configuracion,
        "vigente",
        lambda *_args, **_kwargs: [
            {
                "estadoCartera": estado,
                "diasDesde": 1,
                "diasHasta": None,
                "nombre": estado,
            }
            for estado in ("Vencida", "NoDevenga", "PorVencer")
        ],
    )
    cuentas = {"VENCIDA": 1, "NO_DEVENGA": 2, "POR_VENCER": 3}
    monkeypatch.setattr(
        cartera_devengo, "cuenta_contable", lambda *args: cuentas[args[4]]
    )
    monkeypatch.setattr(
        cartera_devengo.repository,
        "cuenta_para_plantilla",
        lambda *_: {"CodigoCuenta": "142605"},
    )
    assert cartera_devengo._cartera_destino(conn, BASE, FECHA, suspendida) == (
        {1: Decimal(30), 2: Decimal(70)} if suspendida else {3: Decimal(100)}
    )
    conn.execute.return_value.all.return_value[0].Pendiente = Decimal(-1)
    with pytest.raises(HTTPException) as error:
        cartera_devengo._cartera_destino(conn, BASE, FECHA, suspendida)
    assert "DEVENGO_CARTERA_NO_CONCILIADA" in str(error.value.detail)


def test_mayor_no_acepta_auxiliar_con_saldo_invertido() -> None:
    conn = Mock()
    conn.execute.return_value.scalar.return_value = None
    conn.execute.return_value.all.return_value = [
        SimpleNamespace(Saldo=Decimal(80), IdCuentaContable=1),
        SimpleNamespace(Saldo=Decimal(20), IdCuentaContable=2),
        SimpleNamespace(Saldo=Decimal(0), IdCuentaContable=3),
    ]
    assert cartera_devengo._cartera_origen(conn, 7, FECHA) == {
        1: Decimal(80),
        2: Decimal(20),
    }
    conn.execute.return_value.all.return_value[0].Saldo = Decimal(-1)
    with pytest.raises(HTTPException) as error:
        cartera_devengo._cartera_origen(conn, 7, FECHA)
    assert "DEVENGO_CARTERA_NO_CONCILIADA" in str(error.value.detail)


def test_asiento_no_puede_diferir_de_las_contrapartidas_calculadas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    operacion = cartera_devengo.OperacionContable(
        "CREDITO_RECLASIFICACION",
        "CRE-CARTERA:15:7",
        "001",
        15,
        9,
        datetime(2026, 12, 9),
        {},
    )
    monkeypatch.setattr(cartera_devengo, "generar_asiento", lambda *_: 15)
    monkeypatch.setattr(
        cartera_devengo.repository,
        "movimientos_asiento",
        lambda *_: [
            {"tipo_movimiento": "DEBITO", "id_cuenta_contable": 2, "monto": Decimal(10)}
        ],
    )
    assert cartera_devengo._asentar(conn, operacion, {("DEBITO", 2): Decimal(10)}) == 15
    with pytest.raises(HTTPException):
        cartera_devengo._asentar(conn, operacion, {("DEBITO", 2): Decimal(11)})


def test_ejecutor_realiza_recuperacion_hasta_ayer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seguridad, cooperativa = MagicMock(), MagicMock()
    seguridad.configure_mock(
        **{"connect.return_value.__enter__": Mock(return_value=seguridad)}
    )
    cooperativa.configure_mock(
        **{"begin.return_value.__enter__": Mock(return_value=cooperativa)}
    )
    seguridad.execute.return_value.scalar_one_or_none.return_value = 9
    engines = {"seguridad": seguridad, "cooperativa": cooperativa}
    monkeypatch.setattr(devengo_cierre, "get_engine", engines.__getitem__)
    monkeypatch.setattr(
        devengo_cierre, "obtener_fecha_contable_actual", lambda _: {"fecha": FECHA}
    )
    leer = Mock(return_value=(7, "2026-12-04"))
    monkeypatch.setattr(devengo_cierre, "valor_vigente", leer)
    aplicar = Mock(return_value=3)
    monkeypatch.setattr(devengo_cierre, "aplicar_hasta", aplicar)

    assert devengo_cierre.ejecutar().modificados == 3
    aplicar.assert_called_once_with(
        cooperativa, date(2026, 12, 4), date(2026, 12, 8), 9
    )
    leer.return_value = (7, "2026-12-10")
    with pytest.raises(HTTPException) as error:
        devengo_cierre.ejecutar()
    assert "DEVENGO_INICIO_INVALIDO" in str(error.value.detail)
    dia = Mock(fecha=FECHA)
    leer.side_effect = HTTPException(status_code=404)
    with pytest.raises(devengo_cierre.TareaRechazada, match="fecha de activación"):
        devengo_cierre.ejecutar()
    assert devengo_cierre.verificar(cooperativa, dia).estado == "FALLIDO"
    leer.side_effect = None
    leer.return_value = (7, "2026-12-04")
    assert devengo_cierre.verificar(cooperativa, dia).estado == "OK"
    seguridad.execute.return_value.scalar_one_or_none.return_value = None
    with pytest.raises(devengo_cierre.TareaRechazada):
        devengo_cierre.ejecutar()


def test_cobro_cartera_suspendida_respeta_auxiliares_del_traslado(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    fecha_suspension = date(2026, 12, 5)
    vencida_al_suspender = date(2026, 12, 4)
    vence_despues_de_suspender = date(2026, 12, 8)
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        Fecha=fecha_suspension, Suspendida=True
    )
    mayor = Mock(return_value={19: Decimal(80), 20: Decimal(20)})
    bandas = Mock(
        return_value={
            "Vencida": [
                cartera_devengo.Banda.model_validate(
                    {
                        "estadoCartera": "Vencida",
                        "diasDesde": 1,
                        "diasHasta": None,
                        "nombre": "Vencida",
                    }
                )
            ],
            "NoDevenga": [
                cartera_devengo.Banda.model_validate(
                    {
                        "estadoCartera": "NoDevenga",
                        "diasDesde": 1,
                        "diasHasta": None,
                        "nombre": "No devenga",
                    }
                )
            ],
        }
    )
    monkeypatch.setattr(cartera_devengo, "_cartera_origen", mayor)
    monkeypatch.setattr(cartera_devengo, "_bandas_vigentes", bandas)
    cuentas = Mock(side_effect=lambda *args: {"VENCIDA": 19, "NO_DEVENGA": 20}[args[4]])
    monkeypatch.setattr(cartera_devengo, "cuenta_contable", cuentas)
    monkeypatch.setattr(
        cartera_devengo.repository,
        "cuenta_para_plantilla",
        lambda *_: {"CodigoCuenta": "145005"},
    )
    pago = pagos.PagoCredito(
        7,
        77,
        "001",
        4,
        "ORIGINAL",
        "NO_DEVENGA",
        19,
        Decimal(45),
        FECHA,
        (
            pagos.CuotaAplicada(
                1,
                1,
                vencida_al_suspender,
                Decimal(30),
                Decimal(0),
                Decimal(0),
                Decimal(0),
                (),
            ),
            pagos.CuotaAplicada(
                2,
                2,
                vence_despues_de_suspender,
                Decimal(15),
                Decimal(0),
                Decimal(0),
                Decimal(0),
                (),
            ),
        ),
    )

    assert pagos._distribucion_cartera(conn, pago, FECHA) == {
        19: Decimal(30),
        20: Decimal(15),
    }
    bandas.assert_called_once_with(conn, fecha_suspension)
    mayor.assert_called_once_with(conn, 7, FECHA)
    assert [llamada.args[4] for llamada in cuentas.call_args_list] == [
        "VENCIDA",
        "NO_DEVENGA",
    ]

    mayor.return_value = {19: Decimal(80), 20: Decimal(14)}
    with pytest.raises(HTTPException) as error:
        pagos._distribucion_cartera(conn, pago, FECHA)
    assert error.value.status_code == 409
    assert "DEVENGO_CARTERA_NO_CONCILIADA" in str(error.value.detail)


def test_cobro_de_estado_legado_sin_suspension_e913_conserva_flujo_actual() -> None:
    conn = Mock()
    conn.execute.return_value.one_or_none.return_value = None
    assert (
        cartera_devengo.capital_cobro_suspendido(
            conn,
            credito=7,
            subproducto=4,
            condicion="ORIGINAL",
            fecha=FECHA,
            cuotas=[],
        )
        is None
    )

    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        Suspendida=False
    )
    with pytest.raises(HTTPException) as error:
        cartera_devengo.capital_cobro_suspendido(
            conn,
            credito=7,
            subproducto=4,
            condicion="ORIGINAL",
            fecha=FECHA,
            cuotas=[],
        )
    assert error.value.status_code == 409


@pytest.mark.parametrize(("pagado", "descarga"), [("0.01", "0.01"), ("0.10", "0.03")])
def test_cobro_suspendido_descarga_solo_el_interes_registrado_en_orden(
    monkeypatch: pytest.MonkeyPatch, pagado: str, descarga: str
) -> None:
    conn = Mock()
    origen = SimpleNamespace(Fecha=date(2026, 12, 5), Suspendida=True)
    monkeypatch.setattr(cartera_devengo, "_ultima_suspension", lambda *_: origen)
    leer = Mock(
        return_value=cartera_devengo.InteresCobroSuspendido(Decimal("0.03"), 71, 72)
    )
    monkeypatch.setattr(cartera_devengo, "_cuentas_y_saldo_suspenso", leer)
    assert cartera_devengo.interes_cobro_suspendido(
        conn, 7, FECHA, Decimal(pagado)
    ) == (cartera_devengo.InteresCobroSuspendido(Decimal(descarga), 71, 72))
    leer.assert_called_once_with(conn, 7, FECHA, origen)


def test_saldo_en_orden_conserva_los_auxiliares_del_asiento_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    conn.execute.return_value.all.return_value = [
        SimpleNamespace(IdCuentaContable=71, Descarga=Decimal("0.02")),
        SimpleNamespace(IdCuentaContable=72, Descarga=Decimal("-0.02")),
    ]
    origen = SimpleNamespace(
        Fecha=date(2026, 12, 5), InteresSuspenso=Decimal("0.05"), IdAsientoInteres=200
    )
    monkeypatch.setattr(
        cartera_devengo.repository,
        "movimientos_asiento",
        lambda *_: [
            {
                "id_cuenta_contable": 71,
                "tipo_movimiento": "DEBITO",
                "monto": Decimal("0.05"),
            },
            {
                "id_cuenta_contable": 72,
                "tipo_movimiento": "CREDITO",
                "monto": Decimal("0.05"),
            },
        ],
    )
    monkeypatch.setattr(
        cartera_devengo.repository,
        "cuenta_para_plantilla",
        lambda _conn, id_: {"CodigoCuenta": {71: "710910", 72: "7209"}[id_]},
    )
    assert cartera_devengo._cuentas_y_saldo_suspenso(conn, 7, FECHA, origen) == (
        cartera_devengo.InteresCobroSuspendido(Decimal("0.03"), 71, 72)
    )
    query, params = conn.execute.call_args.args
    assert "a.IdAsientoReversion=p.IdAsientoContable" in str(query)
    assert params["cuenta"] == 71
    conn.execute.return_value.all.return_value[1].Descarga = Decimal("-0.01")
    with pytest.raises(HTTPException, match="DEVENGO_CARTERA_NO_CONCILIADA"):
        cartera_devengo._cuentas_y_saldo_suspenso(conn, 7, FECHA, origen)


def test_deuda_legacy_tambien_funciona_sin_objetos_e913() -> None:
    conn = Mock()
    conn.execute.return_value.scalar.return_value = None
    assert (
        cartera_devengo.capital_cobro_suspendido(
            conn,
            credito=7,
            subproducto=4,
            condicion="ORIGINAL",
            fecha=FECHA,
            cuotas=[],
        )
        is None
    )
    conn.execute.assert_called_once()


@pytest.mark.parametrize(
    ("devengado", "anterior", "cobrado", "sin_imputacion", "codigo"),
    [
        (None, None, 0, 0, None),
        (5, 0, 2, 0, None),
        (5, 2, 2, 0, None),
        (5, 3, 1, 0, None),
        (5, 0, 6, 0, "DEVENGO_CARTERA_NO_CONCILIADA"),
        (5, 0, 2, 1, "DEVENGO_CARTERA_NO_CONCILIADA"),
    ],
)
def test_suspension_aplica_cobros_por_antiguedad_y_exige_saldos_conciliados(
    devengado: int | None,
    anterior: int | None,
    cobrado: int,
    sin_imputacion: int,
    codigo: str | None,
) -> None:
    conn = Mock()
    conn.execute.return_value.one.return_value = SimpleNamespace(
        Devengado=devengado,
        Anterior=anterior,
        SinImputacion=sin_imputacion,
        Cobrado=cobrado,
    )
    if codigo:
        with pytest.raises(HTTPException, match=codigo):
            cartera_devengo._saldo_interes_para_suspender(conn, BASE.credito, FECHA)
    else:
        resultado = cartera_devengo._saldo_interes_para_suspender(
            conn, BASE.credito, FECHA
        )
        assert resultado.total == Decimal((devengado or 0) - cobrado)
        assert resultado.anterior == Decimal(max((anterior or 0) - cobrado, 0))
    consulta, params = conn.execute.call_args.args
    assert "p.FechaPago BETWEEN d.Desde AND :fecha" in str(consulta)
    assert "r.FechaReverso<=:fecha" in str(consulta)
    assert params["inicio_ejercicio"] == date(2026, 1, 1)


def test_reactivacion_de_interes_de_otro_ejercicio_no_genera_asientos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    conn.execute.return_value.one_or_none.return_value = SimpleNamespace(
        Fecha=date(2025, 12, 31), Suspendida=True, InteresSuspenso=Decimal(3)
    )
    monkeypatch.setattr(cartera_devengo, "_cartera_origen", lambda *_: {1: BASE.saldo})
    monkeypatch.setattr(cartera_devengo, "_cartera_destino", lambda *_: {2: BASE.saldo})
    monkeypatch.setattr(
        cartera_devengo,
        "_cuentas_y_saldo_suspenso",
        lambda *_: cartera_devengo.InteresCobroSuspendido(Decimal(3), 71, 72),
    )
    asentar = Mock()
    monkeypatch.setattr(cartera_devengo, "_asentar", asentar)
    with pytest.raises(HTTPException, match="DEVENGO_EJERCICIO_NO_CONCILIADO"):
        cartera_devengo.transicion(
            conn, BASE, FECHA, 15, 9, datetime(2026, 12, 9), False
        )
    asentar.assert_not_called()


def test_reactivacion_resta_primero_recuperacion_del_ejercicio_anterior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Mock()
    origen = SimpleNamespace(
        Fecha=FECHA, InteresSuspenso=Decimal(10), IdAsientoInteres=19
    )
    monkeypatch.setattr(
        cartera_devengo,
        "_cuentas_y_saldo_suspenso",
        lambda *_: cartera_devengo.InteresCobroSuspendido(Decimal(7), 71, 72),
    )
    monkeypatch.setattr(
        cartera_devengo.repository,
        "movimientos_asiento",
        lambda *_: [
            {"id_cuenta_contable": 47, "tipo_movimiento": "DEBITO", "monto": Decimal(5)}
        ],
    )
    monkeypatch.setattr(
        cartera_devengo.repository,
        "cuenta_para_plantilla",
        lambda *_: {"CodigoCuenta": "4703"},
    )
    fifo = Mock(return_value=Decimal(2))
    monkeypatch.setattr(cartera_devengo, "saldo_fifo_orden", fifo)
    assert cartera_devengo._interes_por_reactivar(
        conn, BASE.credito, FECHA, origen
    ) == (cartera_devengo.InteresPorEjercicio(Decimal(5), Decimal(2)))


def test_mayor_incluye_atribucion_del_asiento_mensual():
    conn = Mock()
    mov = Mock()
    mov.all.return_value = [
        SimpleNamespace(IdCuentaContable=1, Saldo=Decimal(100)),
        SimpleNamespace(IdCuentaContable=2, Saldo=Decimal(-20)),
    ]
    esquema = Mock()
    esquema.scalar.return_value = 100
    atribucion = Mock()
    atribucion.all.return_value = [
        SimpleNamespace(IdCuentaContable=1, Diferencia=Decimal(-40)),
        SimpleNamespace(IdCuentaContable=2, Diferencia=Decimal(40)),
    ]
    sin_revisiones = Mock()
    sin_revisiones.scalar.return_value = None
    conn.execute.side_effect = [mov, esquema, atribucion, sin_revisiones]
    assert cartera_devengo._cartera_origen(conn, 1, FECHA) == {
        1: Decimal(60),
        2: Decimal(20),
    }
