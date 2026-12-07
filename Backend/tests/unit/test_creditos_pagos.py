from datetime import date
from decimal import Decimal
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection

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


def test_distribucion_cartera_asigna_el_capital_a_la_banda_vigente(monkeypatch) -> None:
    from app.modules.creditos import configuracion, pagos

    monkeypatch.setattr(
        configuracion,
        "vigente",
        lambda *_args, **_kwargs: [
            {
                "estadoCartera": "Vencida",
                "diasDesde": 0,
                "diasHasta": 30,
                "nombre": "01",
            },
            {
                "estadoCartera": "Vencida",
                "diasDesde": 31,
                "diasHasta": None,
                "nombre": "02",
            },
        ],
    )
    monkeypatch.setattr(pagos, "cuenta_contable", lambda *args: 700 + args[-1])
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
        "VENCIDA",
        "VENCIDA",
        5,
        Decimal("25.00"),
        date(2026, 12, 1),
        (fila,),
    )

    assert _distribucion_cartera(
        cast(Connection, object()), credito, date(2026, 12, 1)
    ) == {701: Decimal("25.00")}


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
    }
    conn = Mock()
    conn.execute.side_effect = [
        _ResultadoReverso(fila=credito),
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
    assert conn.execute.call_count == 4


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
        }
    ]

    reverso.completar(conn, {}, 71, 12)

    assert conn.execute.call_count == 6
    assert conn.execute.call_args_list[1].args[1]["reverso"] == 71
    assert conn.execute.call_args_list[4].args[1]["capital"] == Decimal(4)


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
