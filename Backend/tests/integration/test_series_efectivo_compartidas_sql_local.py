"""Cobro de crédito en efectivo: validaciones de efectivo de Caja sobre SQL Server local.

El cobro (E9-09) registra el ingreso con el depósito de ventanilla (E7-03, CAJ-10): la
misma política `CAJ_SERIES_DENOMINACIONES`, el mismo tope de series, el mismo desglose y
la misma regla de series en el mismo acto (`caja.validar_series_del_desglose`).

Cada rechazo debe dejar la base como estaba: sin transacción, movimiento de cuenta o de
caja, asiento, serie, número de comprobante ni cambio de saldo o de efectivo. El tramo del
crédito se sustituye por una falla controlada (el laboratorio E7 no tiene E9-08/E9-09).

Usa el billete de 10 del laboratorio, el único que comparte con la política de prueba.
"""

from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError
from sqlalchemy import Connection, Engine, text

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.modules.caja import service as caja_service
from app.modules.caja.schemas import Desglose, SeriesBilletesRequest
from app.modules.creditos import pagos, pagos_api
from app.modules.transacciones import nucleo
from app.modules.transacciones.contabilidad_ventanilla import DependenciasDeposito
from tests.integration.test_autorizador_sql_local import aplicar
from tests.integration.test_caj10_series_parametrizadas_sql_local import (
    MIGRACION,
    politica,
)
from tests.integration.test_cobro_credito_efectivo_sql_local import (
    CAJERO,
    ESTADO,
    VARIABLES_ELIMINADAS,
    _cajero,
    _peticion,
    engine,
    pytestmark,
)

__all__ = ["engine", "pytestmark"]

SIN_POLITICA = text("""
    UPDATE v SET Estado = 'C'
    FROM Parametros.ParametroValor v
    JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
    WHERE p.Clave = 'CAJ_SERIES_DENOMINACIONES'
""")


def _series(cantidad: int) -> list[str]:
    return [f"QA{uuid4().hex[:15]}".upper() for _ in range(cantidad)]


def _pieza(denominacion: int, series: list[str]) -> SeriesBilletesRequest:
    return SeriesBilletesRequest.model_validate(
        {
            "idDenominacion": denominacion,
            "cantidadDeclarada": len(series),
            "series": series,
        }
    )


@pytest.fixture
def lab(engine: Engine, monkeypatch: pytest.MonkeyPatch):
    for variable in VARIABLES_ELIMINADAS:
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    with engine.connect() as conn:
        assert conn.scalar(
            text("SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))")
        ) not in (5, 8), "Solo SQL Server local"
        cuenta, saldo = conn.execute(
            text(
                "SELECT IdCuenta, Saldo FROM Cuentas.Cuenta "
                "WHERE NumeroCuenta='E7LAB-CUENTA'"
            )
        ).one()
        jornada, apertura = conn.execute(
            text(
                "SELECT IdJornadaCaja, FechaHoraApertura FROM Caja.JornadasCaja "
                "WHERE IdUsuario=:u AND Estado='ABIERTA'"
            ),
            {"u": CAJERO},
        ).one()
        billetes: dict[int, int] = {
            int(valor): int(denominacion)
            for valor, denominacion in conn.execute(
                text(
                    "SELECT CONVERT(int, Valor), IdDenominacion "
                    "FROM Catalogo.Denominacion "
                    "WHERE Valor IN (5, 10) AND Estado='A' AND TipoPieza='Billete'"
                )
            ).tuples()
        }
        efectivo = caja_service.saldo_esperado(caja_service._totales(conn, jornada))
        antes = tuple(conn.execute(ESTADO).one())
        conn.rollback()
    assert {5, 10} <= billetes.keys()
    # El día contable de la jornada abierta del laboratorio, no el del reloj real.
    monkeypatch.setattr(nucleo, "reloj", lambda conn: apertura + timedelta(minutes=5))

    pagos_llamados: list[int] = []
    series_registradas: list[str] = []

    def pago_que_falla(conn: Connection, **datos: Any):
        pagos_llamados.append(datos["id_deposito_efectivo"])
        # Caja ya registró las series en esta misma transacción (CAJ-10 en el acto).
        series_registradas.extend(
            conn.execute(
                text(
                    "SELECT NumeroSerie FROM Boveda.BilleteSerie WHERE IdTransaccion=:id"
                ),
                {"id": datos["id_deposito_efectivo"]},
            )
            .scalars()
            .all()
        )
        raise problema(409, "PAGO_CREDITO_FALLIDO", "Falla del pago tras el depósito.")

    monkeypatch.setattr(pagos, "ejecutar_pago", pago_que_falla)

    def con_politica(valor: str | None) -> None:
        original = caja_service.operacion_ventanilla

        def deposito(conn: Connection, *args: Any, **kwargs: Any):
            aplicar(conn, MIGRACION.with_suffix(".up.sql"))
            if valor is None:
                conn.execute(SIN_POLITICA)
            else:
                politica(conn, valor, "001")
            return original(conn, *args, **kwargs)

        monkeypatch.setattr(caja_service, "operacion_ventanilla", deposito)

    def cobrar(
        desglose: list[tuple[int, int]],
        piezas: list[SeriesBilletesRequest],
        monto: int | None = None,
    ) -> HTTPException:
        lineas = [
            Desglose(id_denominacion=billetes[valor], cantidad=cantidad)
            for valor, cantidad in desglose
        ]
        total = monto if monto is not None else sum(v * c for v, c in desglose)
        datos = pagos_api.CancelacionEfectivo(
            id_jornada=jornada,
            id_cuenta_origen=cuenta,
            monto=Decimal(total),
            desglose=lineas,
            piezas=piezas,
        )
        with engine.connect() as conn, pytest.raises(HTTPException) as error:
            pagos_api.cobrar_en_efectivo(
                2147483647,
                datos,
                conn,
                _cajero(),
                _peticion(),
                Response(),
                f"E7SER-{uuid4().hex[:12]}",
                DependenciasDeposito(),
                cancelacion=False,
            )
        return error.value

    def sin_efectos() -> None:
        with engine.connect() as conn:
            assert tuple(conn.execute(ESTADO).one()) == antes
            assert (
                conn.scalar(
                    text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                    {"id": cuenta},
                )
                == saldo
            )
            assert (
                caja_service.saldo_esperado(caja_service._totales(conn, jornada))
                == efectivo
            )

    yield _Lab(
        billetes, con_politica, cobrar, sin_efectos, pagos_llamados, series_registradas
    )
    get_settings.cache_clear()


class _Lab:
    def __init__(
        self,
        billetes: dict[int, int],
        con_politica: Callable[[str | None], None],
        cobrar: Callable[..., HTTPException],
        sin_efectos: Callable[[], None],
        pagos_llamados: list[int],
        series_registradas: list[str],
    ) -> None:
        self.billetes = billetes
        self.con_politica = con_politica
        self.cobrar = cobrar
        self.sin_efectos = sin_efectos
        self.pagos_llamados = pagos_llamados
        self.series_registradas = series_registradas


def _codigo(error: HTTPException) -> str:
    return cast(dict[str, str], error.detail)["code"]


def test_series_completas_se_registran_y_el_rechazo_posterior_revierte_todo(lab):
    lab.con_politica('["10.00"]')
    series = [serie.lower() for serie in _series(2)]
    error = lab.cobrar([(10, 2), (5, 1)], [_pieza(lab.billetes[10], series)])
    assert _codigo(error) == "PAGO_CREDITO_FALLIDO"
    assert len(lab.pagos_llamados) == 1
    assert sorted(lab.series_registradas) == sorted(s.upper() for s in series)
    lab.sin_efectos()


@pytest.mark.parametrize(
    ("politica", "desglose", "piezas"),
    [
        # Política vigente: faltan las series del billete exigido.
        ('["10.00"]', [(10, 2)], lambda b: []),
        # Menos series que billetes.
        ('["10.00"]', [(10, 2)], lambda b: [_pieza(b[10], _series(1))]),
        # Series de un billete que la política no exige.
        (
            '["10.00"]',
            [(10, 2), (5, 1)],
            lambda b: [_pieza(b[10], _series(2)), _pieza(b[5], _series(1))],
        ),
        # Sin política: no se aceptan series.
        (None, [(10, 2)], lambda b: [_pieza(b[10], _series(2))]),
    ],
)
def test_series_que_no_corresponden_no_dejan_efectos(lab, politica, desglose, piezas):
    lab.con_politica(politica)
    error = lab.cobrar(desglose, piezas(lab.billetes))
    assert (error.status_code, _codigo(error)) == (409, "SERIES_EFECTIVO_NO_COINCIDEN")
    assert lab.pagos_llamados == []
    lab.sin_efectos()


def test_exceso_de_series_usa_el_tope_de_caja_sin_efectos(lab):
    lab.con_politica('["10.00"]')
    cantidad = caja_service.MAX_SERIES_BILLETES + 1
    error = lab.cobrar([(10, cantidad)], [])
    assert (error.status_code, _codigo(error)) == (422, "LIMITE_SERIES_SUPERADO")
    assert lab.pagos_llamados == []
    lab.sin_efectos()


def test_el_tope_solo_aplica_a_billetes_con_serie(lab):
    lab.con_politica('["5.00"]')
    error = lab.cobrar(
        [(10, caja_service.MAX_SERIES_BILLETES + 1), (5, 1)],
        [_pieza(lab.billetes[5], _series(1))],
    )
    # Pasa el tope (el billete de 10 no exige serie) y llega a la siguiente regla
    # compartida: más de CAJ_MONTO_ORIGEN_FONDOS sin depositante.
    assert (error.status_code, _codigo(error)) == (422, "DEPOSITANTE_REQUERIDO")
    assert lab.pagos_llamados == []
    lab.sin_efectos()


def test_desglose_que_no_suma_el_monto_no_deja_efectos(lab):
    lab.con_politica(None)
    error = lab.cobrar([(10, 2)], [], monto=25)
    assert (error.status_code, _codigo(error)) == (
        422,
        "DESGLOSE_NO_COINCIDE_CON_MONTO",
    )
    assert lab.pagos_llamados == []
    lab.sin_efectos()


def test_denominacion_inexistente_no_deja_efectos(lab):
    lab.con_politica(None)
    lab.billetes[999] = 2_000_000_000
    error = lab.cobrar([(999, 1)], [], monto=999)
    assert (error.status_code, _codigo(error)) == (422, "DENOMINACION_NO_ENCONTRADA")
    assert lab.pagos_llamados == []
    lab.sin_efectos()


def test_series_repetidas_sin_distinguir_mayusculas_se_rechazan_en_la_entrada():
    """Igual que Boveda.BilleteSerie: «QAX1» y «qax1» son la misma serie."""
    with pytest.raises(ValidationError):
        _pieza(4, ["QAX1", "qax1"])
