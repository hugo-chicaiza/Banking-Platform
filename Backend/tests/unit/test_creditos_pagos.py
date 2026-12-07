from datetime import date
from decimal import Decimal
from typing import cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.modules.creditos import pagos, pagos_api
from app.modules.creditos.pagos import (
    CuotaPendiente,
    MoraPendiente,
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
