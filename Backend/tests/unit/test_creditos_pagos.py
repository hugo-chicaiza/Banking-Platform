from datetime import date
from decimal import Decimal
from typing import cast
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection
from starlette.requests import Request

from app.modules.creditos import pagos, pagos_api
from app.modules.creditos.pagos import (
    CuotaAplicada,
    CuotaPendiente,
    MoraPendiente,
    PagoCredito,
    _dinero,
    _distribucion_cartera,
    _estado_cartera,
    _rubro_pago,
    distribuir_pago,
    validar_reverso_pago,
)


def cuota(
    id_: int,
    numero: int,
    vencimiento: date,
    *,
    capital: str = "100.00",
    interes: str = "20.00",
    seguros: str = "1.00",
    impuestos: str = "0.00",
    mora: tuple[MoraPendiente, ...] = (),
) -> CuotaPendiente:
    return CuotaPendiente(
        id_cuota=id_,
        numero=numero,
        vencimiento=vencimiento,
        capital=Decimal(capital),
        interes=Decimal(interes),
        seguros=Decimal(seguros),
        impuestos=Decimal(impuestos),
        moras=mora,
    )


def test_distribuye_pago_parcial_segun_contrato_y_conserva_total() -> None:
    exigible = cuota(
        1,
        1,
        date(2026, 12, 1),
        mora=(MoraPendiente(7, 3, Decimal("3.00")),),
    )

    (aplicado,) = distribuir_pago(Decimal("50.00"), (exigible,))

    assert aplicado.recargo_mora == Decimal("3.00")
    assert aplicado.interes == Decimal("20.00")
    assert aplicado.seguros == Decimal("1.00")
    assert aplicado.impuestos == Decimal("0.00")
    assert aplicado.capital == Decimal("26.00")
    assert aplicado.total == Decimal("50.00")


def test_older_quota_is_satisfied_before_the_next_quota() -> None:
    cuotas = (
        cuota(2, 2, date(2026, 12, 2)),
        cuota(1, 1, date(2026, 12, 1)),
    )

    aplicado = distribuir_pago(Decimal("121.00"), cuotas)

    assert [fila.id_cuota for fila in aplicado] == [1]
    assert aplicado[0].total == Decimal("121.00")
    assert len(aplicado) == 1


def test_rechaza_importe_mayor_a_exigible_para_derivar_abono_a_capital() -> None:
    with pytest.raises(HTTPException) as error:
        distribuir_pago(Decimal("122.00"), (cuota(1, 1, date(2026, 12, 1)),))

    assert error.value.status_code == 409
    detail = cast(dict[str, str], error.value.detail)
    assert detail["code"] == "MONTO_SUPERA_EXIGIBLE"


@pytest.mark.parametrize("monto", [Decimal("0.00"), Decimal("1.001"), Decimal("NaN")])
def test_rechaza_importes_cero_no_centavos_o_no_finitos(monto: Decimal) -> None:
    with pytest.raises(ValueError):
        distribuir_pago(monto, (cuota(1, 1, date(2026, 12, 1)),))


def test_aplica_mora_de_la_cuota_mas_antigua_antes_del_interes() -> None:
    primera = cuota(
        1,
        1,
        date(2026, 12, 1),
        mora=(MoraPendiente(7, 10, Decimal("3.00")),),
    )
    segunda = cuota(
        2,
        2,
        date(2026, 12, 2),
        mora=(MoraPendiente(8, 4, Decimal("2.00")),),
    )

    aplicado = distribuir_pago(Decimal("8.00"), (segunda, primera))

    assert [fila.id_cuota for fila in aplicado] == [1]
    assert aplicado[0].recargo_mora == Decimal("3.00")
    assert aplicado[0].interes == Decimal("5.00")
    assert len(aplicado) == 1


def test_rechaza_cuotas_duplicadas_en_la_distribucion() -> None:
    original = cuota(1, 1, date(2026, 12, 1))

    with pytest.raises(ValueError, match="cuotas duplicadas"):
        distribuir_pago(Decimal("10.00"), (original, original))


def test_rechaza_moras_duplicadas_en_cuotas_distintas() -> None:
    mora = MoraPendiente(7, 1, Decimal("2.00"))
    cuotas = (
        cuota(1, 1, date(2026, 12, 1), mora=(mora,)),
        cuota(2, 2, date(2026, 12, 2), mora=(mora,)),
    )

    with pytest.raises(ValueError, match="moras duplicadas"):
        distribuir_pago(Decimal("10.00"), cuotas)


def test_permite_reverso_supervisado_coherente_y_en_orden() -> None:
    validar_reverso_pago(
        titular_valido=True,
        agencia_valida=True,
        credito_cancelado=False,
        retencion_liberada=False,
        garantes_liberados=False,
        existe_pago_posterior=False,
        total_aplicado=Decimal("42.50"),
        total_original=Decimal("42.50"),
    )


@pytest.mark.parametrize(
    ("cambios", "codigo"),
    [
        ({"agencia_valida": False}, "PAGO_CREDITO_INCONSISTENTE"),
        (
            {
                "credito_cancelado": True,
                "garantes_liberados": True,
            },
            "REVERSO_GARANTIA_LIBERADA",
        ),
        ({"existe_pago_posterior": True}, "PAGO_POSTERIOR_IMPIDE_REVERSO"),
        ({"total_original": Decimal("42.51")}, "PAGO_CREDITO_INCONSISTENTE"),
    ],
)
def test_rechaza_reversos_que_rompen_integridad(cambios: dict, codigo: str) -> None:
    parametros = {
        "titular_valido": True,
        "agencia_valida": True,
        "credito_cancelado": False,
        "retencion_liberada": False,
        "garantes_liberados": False,
        "existe_pago_posterior": False,
        "total_aplicado": Decimal("42.50"),
        "total_original": Decimal("42.50"),
        **cambios,
    }

    with pytest.raises(HTTPException) as error:
        validar_reverso_pago(**parametros)

    assert error.value.status_code == 409
    detail = cast(dict[str, str], error.value.detail)
    assert detail["code"] == codigo


@pytest.mark.parametrize("codigo", ["PorVencer", "POR_VENCER", "por-vencer"])
def test_normaliza_estado_de_cartera(codigo: str) -> None:
    assert _estado_cartera(codigo) == "POR_VENCER"


def test_rechaza_estado_de_cartera_desconocido() -> None:
    with pytest.raises(HTTPException) as error:
        _estado_cartera("CERRADA")
    assert cast(dict[str, str], error.value.detail)["code"] == "ESTADO_CARTERA_INVALIDO"


@pytest.mark.parametrize(
    "monto", [Decimal("-0.01"), Decimal("1.001"), Decimal("Infinity")]
)
def test_valida_montos_no_negativos_finitos_y_en_centavos(monto: Decimal) -> None:
    with pytest.raises(ValueError):
        _dinero(monto, "monto")


def test_rubro_pago_exige_asignacion_contable_unica() -> None:
    class Resultado:
        def scalars(self):
            return self

        def all(self):
            return [123]

    class Conexion:
        def execute(self, *_):
            return Resultado()

    assert (
        _rubro_pago(cast(Connection, Conexion()), 4, "CAPITAL", date(2026, 12, 1))
        == 123
    )


def test_rubro_pago_rechaza_asignacion_duplicada() -> None:
    class Resultado:
        def scalars(self):
            return self

        def all(self):
            return [123, 124]

    class Conexion:
        def execute(self, *_):
            return Resultado()

    with pytest.raises(HTTPException) as error:
        _rubro_pago(cast(Connection, Conexion()), 4, "CAPITAL", date(2026, 12, 1))
    assert (
        cast(dict[str, str], error.value.detail)["code"]
        == "CUENTA_RUBRO_PAGO_NO_CONFIGURADA"
    )


@pytest.mark.parametrize(
    ("inicio_banda", "fecha_pago", "estado", "nombre_estado"),
    [
        (0, date(2026, 12, 1), "VENCIDA", "Vencida"),
        (1, date(2026, 11, 30), "POR_VENCER", "PorVencer"),
    ],
)
def test_distribucion_cartera_asigna_el_capital_a_la_banda_vigente(
    monkeypatch, inicio_banda: int, fecha_pago: date, estado: str, nombre_estado: str
) -> None:
    from app.modules.creditos import configuracion, pagos

    monkeypatch.setattr(
        configuracion,
        "vigente",
        lambda *_args, **_kwargs: [
            {
                "estadoCartera": nombre_estado,
                "diasDesde": inicio_banda,
                "diasHasta": 30,
                "nombre": "01",
            },
            {
                "estadoCartera": nombre_estado,
                "diasDesde": 31,
                "diasHasta": None,
                "nombre": "02",
            },
        ],
    )
    monkeypatch.setattr(pagos, "cuenta_contable", lambda *args: 700 + args[-1])
    mayor = {701: Decimal("25.00")}
    monkeypatch.setattr(pagos, "_cartera_origen", lambda *_args: mayor)
    fila = CuotaAplicada(
        10,
        1,
        date(2026, 11, 30),
        Decimal("25.00"),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        (),
    )
    credito = PagoCredito(
        1,
        2,
        "001",
        3,
        "ORIGINAL",
        estado,
        5,
        Decimal("25.00"),
        fecha_pago,
        (fila,),
    )

    assert _distribucion_cartera(cast(Connection, object()), credito, fecha_pago) == {
        701: Decimal("25.00")
    }
    if estado == "VENCIDA":
        mayor.clear()
        mayor[999] = Decimal("25.00")
        with pytest.raises(HTTPException) as no_conciliada:
            _distribucion_cartera(cast(Connection, object()), credito, fecha_pago)
        assert no_conciliada.value.status_code == 409
        assert (
            cast(dict[str, str], no_conciliada.value.detail)["code"]
            == "PAGO_CARTERA_NO_CONCILIADA"
        )


class _ResultadoReverso:
    def __init__(self, *, fila=None, filas=(), escalar=None):
        self.fila = fila
        self.filas = list(filas)
        self.escalar = escalar

    def mappings(self):
        return self

    def one_or_none(self):
        return self.fila

    def all(self):
        return self.filas

    def scalar(self):
        return self.escalar

    def scalar_one_or_none(self):
        return self.escalar


def test_reverso_pago_valida_titular_agencia_y_asignaciones(monkeypatch):
    from app.modules.creditos import pagos

    credito = {
        "IdCliente": 2,
        "Titular": 2,
        "IdAgencia": "001 ",
        "AgenciaCuenta": "001",
        "Estado": "Vigente",
        "EstadoRetencion": None,
        "GarantesLiberados": 0,
    }
    pago = {
        "IdCreditoCuotaPago": 50,
        "IdCuota": 8,
        "Capital": Decimal(4),
        "Interes": Decimal(1),
        "TotalSeguros": Decimal(0),
        "TotalImpuestos": Decimal(0),
        "RecargoMora": Decimal(0),
        "TotalPagado": Decimal(5),
        "IdCredito": 9,
        "Estado": "PARCIAL",
        "EstadoCuotaAnterior": None,
        "EstadoCreditoAnterior": None,
    }
    conn = Mock()
    conn.execute.side_effect = [
        _ResultadoReverso(fila=credito),
        _ResultadoReverso(escalar=None),
        _ResultadoReverso(filas=[pago]),
        _ResultadoReverso(escalar=None),
        _ResultadoReverso(escalar=None),
    ]
    original = {
        "IdCuenta": 10,
        "IdTransaccion": 70,
        "AgenciaOperacion": "001",
        "Monto": Decimal(5),
        "FechaHoraSistema": date(2026, 12, 1),
    }
    reverso = pagos.ReversoPago(9)

    reverso.preparar(conn, original, 12)

    assert reverso.pagos == [pago]
    assert conn.execute.call_count == 5


def test_reverso_pago_completar_registra_restauracion_idempotente(monkeypatch):
    from app.modules.contabilidad import repository as contabilidad_repo
    from app.modules.creditos import pagos

    monkeypatch.setattr(
        contabilidad_repo,
        "obtener_por_id",
        lambda *_: {"fecha": date(2026, 12, 7)},
    )
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = 4
    reverso = pagos.ReversoPago(9)
    reverso.pagos = [
        {
            "IdCreditoCuotaPago": 50,
            "IdCuota": 8,
            "Capital": Decimal(4),
            "Interes": Decimal(1),
            "TotalSeguros": Decimal(0),
            "TotalImpuestos": Decimal(0),
            "EstadoCuotaAnterior": None,
            "EstadoCreditoAnterior": None,
        }
    ]

    reverso.completar(conn, {}, 71, 12)

    assert conn.execute.call_count == 6
    assert conn.execute.call_args_list[1].args[1]["reverso"] == 71
    assert conn.execute.call_args_list[4].args[1]["capital"] == Decimal(4)
    assert conn.execute.call_args_list[2].args[1]["estado"] is None
    assert conn.execute.call_args_list[4].args[1]["estado"] is None


@pytest.mark.parametrize("ids", [[9], [9, 10], []])
def test_credito_de_transaccion_exige_unico_credito(ids):
    from app.modules.creditos import pagos

    conn = Mock()
    conn.execute.return_value.scalars.return_value.all.return_value = ids
    if len(ids) == 1:
        assert pagos.credito_de_transaccion(conn, 70) == 9
    else:
        with pytest.raises(HTTPException) as error:
            pagos.credito_de_transaccion(conn, 70)
        assert (
            cast(dict[str, str], error.value.detail)["code"]
            == "PAGO_CREDITO_INCONSISTENTE"
        )


def test_previsualiza_un_credito_vencido_sin_registrar_movimientos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fecha = date(2026, 12, 7)
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "Estado": "Vencido",
        "IdAgencia": "001",
        "AgenciaCuenta": "001",
        "EstadoCuenta": "Activa",
        "Titular": 9,
        "IdCliente": 9,
    }
    vencida = cuota(1, 1, date(2026, 12, 1), mora=(MoraPendiente(7, 3, Decimal(3)),))
    consulta = MagicMock(return_value=(vencida,))
    monkeypatch.setattr(pagos, "_cuotas_exigibles", consulta)

    total, (aplicada,) = pagos.previsualizar_pago(
        conn,
        id_credito=10,
        id_cuenta_origen=20,
        agencia="001",
        monto=Decimal(50),
        fecha=fecha,
    )

    assert total == Decimal(124)
    assert aplicada.capital == Decimal(26)
    consulta.assert_called_once_with(conn, 10, fecha)
    assert conn.execute.call_count == 1


@pytest.mark.parametrize(("actor", "agencia"), [(99, "001"), (3, "002")])
def test_repeticion_exige_el_mismo_actor_y_agencia(actor: int, agencia: str) -> None:
    adaptador = pagos.AdaptadorPago(
        pagos.DependenciasPago(1, "ECU"), 10, 20, "001", Decimal(50), 3
    )
    with pytest.raises(HTTPException) as error:
        adaptador.validar_repeticion(
            MagicMock(), {"CreadoPor": actor, "IdAgencia": agencia}
        )
    assert error.value.status_code == 403


@pytest.mark.parametrize(
    ("cerrado", "anticipada"), [(True, False), (False, False), (True, True)]
)
def test_audita_cancelacion_por_ultima_cuota(
    monkeypatch: pytest.MonkeyPatch, cerrado: bool, anticipada: bool
) -> None:
    conn = MagicMock()
    usuario = MagicMock(roles=["CAJERO"])
    peticion = MagicMock(usuario=usuario, ip="127.0.0.1")
    dependencias = pagos.DependenciasPago(1, "ECU")
    dependencias.pago = MagicMock()
    adaptador = pagos.AdaptadorPago(
        dependencias, 10, 20, "001", Decimal(50), 3, anticipada
    )
    resultado = MagicMock(id_transaccion=77, comision=Decimal(0))
    monkeypatch.setattr(
        pagos.sistema.AdaptadorSistema, "resultado", MagicMock(return_value=resultado)
    )
    monkeypatch.setattr(pagos, "registrar_pago", MagicMock(return_value=cerrado))
    monkeypatch.setattr(pagos, "nivel_auditado", lambda _: 1)
    auditoria = MagicMock()
    monkeypatch.setattr(pagos, "auditar", auditoria)

    assert adaptador.resultado(conn, peticion, {}, "Pago") is resultado

    if cerrado and not anticipada:
        auditoria.assert_called_once_with(
            "CRE_CANCELADO",
            "Credito.Credito",
            usuario,
            "127.0.0.1",
            "Cancelación por pago de la última cuota",
            "10",
        )
        auditoria.return_value.__enter__.return_value.confirmar.assert_called_once_with(
            conn,
            cambios={
                "idTransaccion": 77,
                "nivelJerarquia": 1,
                "estado": "Cancelado",
                "capitalPendiente": "0.00",
            },
        )
    else:
        auditoria.assert_not_called()


@pytest.mark.parametrize("estado", ["Vigente", "Vencido", "Anulado"])
def test_certificado_de_cancelacion_exige_credito_cancelado(
    monkeypatch: pytest.MonkeyPatch, estado: str
) -> None:
    monkeypatch.setattr(pagos_api, "exigir_agencia", lambda _usuario: "001")
    monkeypatch.setattr(
        pagos_api, "exigir_agencia_autorizada", lambda _usuario, agencia: agencia
    )
    monkeypatch.setattr(pagos_api, "exigir_id_interno", lambda _actor: 3)
    monkeypatch.setattr(pagos_api, "auditar", MagicMock())
    generar = MagicMock()
    monkeypatch.setattr(pagos_api, "DocumentoPdf", generar)
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "Estado": estado,
    }

    with pytest.raises(HTTPException) as error:
        pagos_api.certificado_cancelacion(
            7, conn, MagicMock(), Request({"type": "http"})
        )

    assert error.value.status_code == 409
    generar.assert_not_called()


def test_certificado_cancelado_emite_pdf_y_audita(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pagos_api, "exigir_agencia", lambda _: "001")
    monkeypatch.setattr(
        pagos_api, "exigir_agencia_autorizada", lambda _, agencia: agencia
    )
    monkeypatch.setattr(pagos_api, "exigir_id_interno", lambda _: 3)
    monkeypatch.setattr(pagos_api, "institucion_actual", lambda _: "Cooperativa QA")
    auditoria = MagicMock()
    monkeypatch.setattr(pagos_api, "auditar", auditoria)
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "NumeroCredito": "CRE-QA-7",
        "Estado": "Cancelado",
        "FechaCancelacion": date(2026, 12, 7),
        "CapitalPendiente": Decimal(0),
        "Nombres": "Titular",
        "Apellidos": "QA",
        "RazonSocial": None,
    }

    certificado = pagos_api.certificado_cancelacion(
        7, conn, MagicMock(nombre="Cajero QA"), Request({"type": "http"})
    )

    assert bytes(certificado.body).startswith(b"%PDF")
    assert certificado.headers["Cache-Control"] == "no-store"
    assert "certificado-cancelacion-7.pdf" in certificado.headers["Content-Disposition"]
    auditoria.return_value.__enter__.return_value.confirmar.assert_called_once_with(
        conn
    )


def test_reverso_recupera_el_estado_anterior_de_la_cuota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = MagicMock()
    conn.execute.return_value.scalar_one_or_none.return_value = 10
    monkeypatch.setattr(
        pagos.contabilidad_repo,
        "obtener_por_id",
        lambda *_: {"fecha": date(2026, 12, 7)},
    )
    reverso = pagos.ReversoPago(10)
    reverso.pagos = [
        {
            "IdCreditoCuotaPago": 4,
            "IdCuota": 8,
            "Capital": Decimal(26),
            "Interes": Decimal(20),
            "TotalSeguros": Decimal(1),
            "TotalImpuestos": Decimal(0),
            "EstadoCuotaAnterior": "VENCIDA",
            "EstadoCreditoAnterior": "Vencido",
        }
    ]

    reverso.completar(conn, {}, 20, 3)

    parametros = {
        str(call.args[0]).split()[1]: call.args[1]
        for call in conn.execute.call_args_list
    }
    assert parametros["Credito.CreditoCuota"]["estado"] == "VENCIDA"
    assert parametros["Credito.Credito"]["estado"] == "Vencido"


@pytest.mark.parametrize("suspendido", [False, True])
def test_pago_compara_asiento_con_el_debito_y_rubros(
    monkeypatch: pytest.MonkeyPatch,
    suspendido: bool,
) -> None:
    conn = MagicMock()
    fecha = date(2026, 12, 7)
    conn.execute.return_value.mappings.return_value.one.return_value = {
        "IdSubProducto": 4,
        "CreadoPor": 3,
        "FechaHoraSistema": fecha,
    }
    vencida = cuota(9, 1, fecha, mora=(MoraPendiente(7, 1, Decimal(3)),))
    monto = Decimal(50)
    pago = pagos.PagoCredito(
        id_credito=11,
        id_cliente=2,
        agencia="001",
        id_subproducto_credito=3,
        condicion="ORIGINAL",
        estado_cartera="NO_DEVENGA" if suspendido else "VENCIDA",
        id_cuenta_origen=4,
        monto=monto,
        fecha=fecha,
        cuotas=distribuir_pago(monto, (vencida,)),
    )
    monkeypatch.setattr(
        pagos.contabilidad_repo, "obtener_por_id", lambda *_: {"fecha": fecha}
    )
    monkeypatch.setattr(
        pagos,
        "cuenta_contable",
        lambda *args, **_: {
            "CAPITAL": 10,
            "INTERES_POR_COBRAR": 20,
            "INTERES_GANADO": 20,
            "INTERES_MORA": 30,
        }[args[2]],
    )
    monkeypatch.setattr(pagos, "_rubro_pago", lambda *_: 40)
    monkeypatch.setattr(pagos, "_distribucion_cartera", lambda *_: {50: Decimal(26)})
    registrar = Mock(return_value=7)
    monkeypatch.setattr(pagos, "generar_asiento", registrar)
    if suspendido:
        from app.modules.creditos.cartera_devengo import InteresCobroSuspendido

        monkeypatch.setattr(
            pagos,
            "interes_cobro_suspendido",
            lambda *_: InteresCobroSuspendido(Decimal(8), 71, 72),
        )
        monkeypatch.setattr(
            pagos.contabilidad_repo,
            "cuenta_para_plantilla",
            lambda *_: {"CodigoCuenta": "510410"},
        )
    lineas = [
        {
            "tipo_movimiento": lado,
            "id_cuenta_contable": auxiliar,
            "monto": Decimal(importe),
        }
        for lado, auxiliar, importe in (
            ("DEBITO", 10, 50),
            ("CREDITO", 20, 20),
            ("CREDITO", 30, 3),
            ("CREDITO", 40, 1),
            ("CREDITO", 50, 26),
        )
    ]
    if suspendido:
        lineas.extend(
            (
                {
                    "tipo_movimiento": "DEBITO",
                    "id_cuenta_contable": 72,
                    "monto": Decimal(8),
                },
                {
                    "tipo_movimiento": "CREDITO",
                    "id_cuenta_contable": 71,
                    "monto": Decimal(8),
                },
            )
        )
    monkeypatch.setattr(
        pagos.contabilidad_repo, "movimientos_asiento", lambda *_: lineas
    )
    datos = MagicMock(
        tipo_operacion="Normal", id_agencia="001", monto=monto, id_transaccion=7
    )
    deps = pagos.DependenciasPago(8, "ECU", pago=pago, actor=3)
    assert deps.contabilizar(conn, datos) == 7
    operacion = registrar.call_args.args[1]
    assert operacion.codigo_plantilla == (
        "CREDITO_PAGO_SUSPENDIDO" if suspendido else "CREDITO_PAGO"
    )
    assert operacion.importes["INTERES_SUSPENSO"] == (8 if suspendido else 0)
    lineas.pop()
    with pytest.raises(HTTPException) as error:
        deps.contabilizar(conn, datos)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["code"] == "ASIENTO_PAGO_INVALIDO"


def test_reverso_bloquea_el_pago_con_estados_inconsistentes() -> None:
    conn = MagicMock()
    respuesta = conn.execute.return_value
    respuesta.mappings.return_value.one_or_none.return_value = {
        "IdCliente": 9,
        "Titular": 9,
        "IdAgencia": "001",
        "AgenciaCuenta": "001",
        "Estado": "Vencido",
        "EstadoRetencion": None,
        "GarantesLiberados": False,
    }
    puntos = {
        "IdCreditoCuotaPago": 4,
        "TotalPagado": Decimal(50),
        "EstadoCuotaAnterior": "VENCIDA",
        "EstadoCreditoAnterior": "Vencido",
    }
    respuesta.mappings.return_value.all.return_value = [puntos]
    respuesta.scalar_one_or_none.return_value = None
    respuesta.scalar.return_value = None
    original = {
        "IdTransaccion": 7,
        "IdCuenta": 4,
        "AgenciaOperacion": "001",
        "FechaHoraSistema": date(2026, 12, 7),
        "Monto": Decimal(50),
    }
    reverso = pagos.ReversoPago(11)
    reverso.preparar(conn, original, 3)
    assert reverso.pagos[0]["EstadoCuotaAnterior"] == "VENCIDA"

    puntos["EstadoCuotaAnterior"] = None
    with pytest.raises(HTTPException) as error:
        pagos.ReversoPago(11).preparar(conn, original, 3)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["code"] == "REVERSO_SIN_ESTADO_ANTERIOR"
