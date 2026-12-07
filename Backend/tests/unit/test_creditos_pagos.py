from datetime import date
from decimal import Decimal
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from app.core.security.auth import Usuario
from app.modules.creditos import pagos, pagos_api
from app.modules.creditos.pagos import (
    CuotaPendiente,
    MoraPendiente,
    distribuir_pago,
    validar_reverso_pago,
)
from app.modules.transacciones import sistema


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


def test_pago_confirma_sis_y_recupera_el_mismo_comprobante(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = MagicMock()
    usuario = MagicMock()
    response = Response()
    consulta = conn.execute.return_value
    consulta.scalar_one_or_none.side_effect = [8, "Cancelado"]
    consulta.mappings.return_value.all.return_value = [
        {
            "id_cuota": 9,
            "numero_cuota": 1,
            "capital": Decimal(26),
            "interes": Decimal(20),
            "seguros": Decimal(1),
            "impuestos": Decimal(0),
            "mora": Decimal(3),
            "total": Decimal(50),
        }
    ]
    monetaria = sistema.ResultadoSistema(
        id_transaccion=7,
        numero_comprobante="SIS-7",
        tipo_transaccion=pagos.TIPO_PAGO,
        estado="Completada",
        codigo_respuesta="00",
        monto=Decimal(50),
        comision=Decimal(0),
    )
    servicio = MagicMock(return_value=(monetaria, True))
    monkeypatch.setattr(pagos, "ejecutar_pago", servicio)
    monkeypatch.setattr(pagos_api, "exigir_agencia", lambda _: "001")
    monkeypatch.setattr(
        pagos_api, "exigir_agencia_autorizada", lambda _, agencia: agencia
    )
    monkeypatch.setattr(pagos_api, "exigir_id_interno", lambda _: 3)

    resultado = pagos_api.pagar_cuota(
        11,
        pagos_api.PagoRequest(id_cuenta_origen=13, monto=Decimal(50)),
        conn,
        usuario,
        Request({"type": "http"}),
        response,
        "clave-qa-123",
    )

    assert response.status_code == 200
    assert response.headers["Idempotent-Replay"] == "true"
    assert resultado.numero_comprobante == "SIS-7"
    assert resultado.credito_cancelado
    assert resultado.aplicaciones[0].total == Decimal(50)
    assert servicio.call_args.kwargs["clave"] == "clave-qa-123"
    assert servicio.call_args.kwargs["canal"] == 8


def test_ultimo_pago_registra_rubros_y_libera_respaldo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = MagicMock()
    consulta = conn.execute.return_value
    consulta.mappings.return_value.one.return_value = {
        "IdCuentaDesembolso": 4,
        "IdRetencionGarantia": 6,
        "IdSolicitud": 8,
    }
    consulta.scalar_one.side_effect = [1, 0]
    consulta.rowcount = 1
    liberar_retencion = MagicMock()
    monkeypatch.setattr(pagos.retenciones, "cuenta", lambda *_: {"IdCuenta": 4})
    monkeypatch.setattr(pagos.retenciones, "retencion", lambda *_: {"IdRetencion": 6})
    monkeypatch.setattr(pagos.retenciones, "liberar_retencion", liberar_retencion)
    fecha = date(2026, 12, 7)
    vencida = cuota(9, 1, fecha, mora=(MoraPendiente(7, 1, Decimal(3)),))
    pago = pagos.PagoCredito(
        id_credito=11,
        id_cliente=2,
        agencia="001",
        id_subproducto_credito=3,
        condicion="ORIGINAL",
        estado_cartera="VENCIDA",
        id_cuenta_origen=4,
        monto=Decimal(124),
        fecha=fecha,
        cuotas=distribuir_pago(Decimal(124), (vencida,)),
    )

    pagos.registrar_pago(conn, pago, 7, 3)

    consultas = conn.execute.call_args_list
    registro = next(
        c for c in consultas if "INSERT Credito.CreditoCuotaPago\n" in str(c.args[0])
    )
    assert registro.args[1]["total"] == Decimal(124)
    assert registro.args[1]["mora"] == Decimal(3)
    assert any("Estado='Cancelado'" in str(c.args[0]) for c in consultas)
    assert any("Estado='Liberado'" in str(c.args[0]) for c in consultas)
    assert liberar_retencion.call_args.kwargs["clave"] == "CRE-GARANTIA-PAGO:11"


def test_pago_compara_asiento_con_el_debito_y_rubros(
    monkeypatch: pytest.MonkeyPatch,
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
        estado_cartera="VENCIDA",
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
            "INTERES_MORA": 30,
        }[args[2]],
    )
    monkeypatch.setattr(pagos, "_rubro_pago", lambda *_: 40)
    monkeypatch.setattr(pagos, "_distribucion_cartera", lambda *_: {50: Decimal(26)})
    monkeypatch.setattr(pagos, "generar_asiento", lambda *_: 7)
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
    monkeypatch.setattr(
        pagos.contabilidad_repo, "movimientos_asiento", lambda *_: lineas
    )
    datos = MagicMock(
        tipo_operacion="Normal", id_agencia="001", monto=monto, id_transaccion=7
    )
    deps = pagos.DependenciasPago(8, "ECU", pago=pago, actor=3)
    assert deps.contabilizar(conn, datos) == 7
    lineas.pop()
    with pytest.raises(HTTPException) as error:
        deps.contabilizar(conn, datos)
    detalle: object = vars(error.value).get("detail")
    assert isinstance(detalle, dict)
    assert detalle["code"] == "ASIENTO_PAGO_INVALIDO"


def test_productor_pago_carga_y_bloquea_los_saldos_exigibles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = MagicMock()
    respuesta = conn.execute.return_value
    fecha = date(2026, 12, 7)
    respuesta.mappings.return_value.one_or_none.side_effect = [
        {"IdAgencia": "001", "Estado": "Vencido"},
        {
            "IdAgencia": "001",
            "Estado": "Vencido",
            "EstadoCuenta": "Activa",
            "Titular": 9,
            "IdCliente": 9,
            "AgenciaCuenta": "001",
            "IdSubProducto": 7,
            "Condicion": "Original",
            "EstadoCartera": "Vencida",
        },
    ]
    respuesta.mappings.return_value.all.side_effect = [
        [
            {
                "IdCuota": 9,
                "Numero": 1,
                "Vencimiento": date(2026, 12, 1),
                "Capital": Decimal(100),
                "Interes": Decimal(20),
                "Seguros": Decimal(1),
                "Impuestos": Decimal(0),
            }
        ],
        [
            {
                "IdMora": 7,
                "IdCuota": 9,
                "DiasMora": 6,
                "FechaInicioMora": fecha,
                "Saldo": Decimal(3),
            }
        ],
    ]
    monetaria = sistema.ResultadoSistema(
        id_transaccion=7,
        numero_comprobante="SIS-7",
        tipo_transaccion=pagos.TIPO_PAGO,
        estado="Completada",
        codigo_respuesta="00",
        monto=Decimal(50),
        comision=Decimal(0),
    )
    monkeypatch.setattr(
        pagos.contabilidad_repo, "obtener_por_id", lambda *_: {"fecha": fecha}
    )
    monkeypatch.setattr(sistema.AdaptadorSistema, "resultado", lambda *_: monetaria)
    registrar = MagicMock()
    monkeypatch.setattr(pagos, "registrar_pago", registrar)

    def ejecutar(motor, tipo, canal, cuenta, monto, contexto):
        assert (tipo, canal, cuenta, monto) == (pagos.TIPO_PAGO, 8, 4, Decimal(50))
        assert contexto.peticion.clave == "CRE-PAGO:11:clave-qa-123"
        contexto.peticion.fecha_hora = MagicMock()
        contexto.peticion.id_fecha_contable = 10
        contexto.adaptador.bloquear_contexto(
            motor, contexto.peticion, prevalidacion=False
        )
        contexto.adaptador.validar(motor, contexto.peticion, ingreso=False)
        return contexto.adaptador.resultado(
            motor, contexto.peticion, {}, "Aprobada"
        ), False

    monkeypatch.setattr(pagos.nucleo, "ejecutar_operacion", ejecutar)
    usuario = Usuario("qa", "", None, "Cajero QA", "", ("CAJERO",), ())
    assert pagos.ejecutar_pago(
        conn,
        id_credito=11,
        id_cuenta_origen=4,
        agencia="001",
        monto=Decimal(50),
        clave="clave-qa-123",
        canal=8,
        pais="ECU",
        usuario=usuario,
        actor=3,
        ip="",
    ) == (monetaria, False)
    aplicado = registrar.call_args.args[1]
    assert (aplicado.capital, aplicado.interes, aplicado.mora, aplicado.seguros) == (
        26,
        20,
        3,
        1,
    )
    assert all("HOLDLOCK" in str(c.args[0]) for c in conn.execute.call_args_list)


def test_reverso_bloquea_el_pago_legado_sin_estado_previo() -> None:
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
