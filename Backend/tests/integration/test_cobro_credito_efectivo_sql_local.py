"""Cobro de crédito en efectivo (E9-09 + CAJ-09) sin variables de entorno.

El ingreso se registra con el depósito de ventanilla (canal VENT, país y procesamiento del
catálogo) en la misma transacción que el pago del crédito. Si el pago falla después de
registrar el depósito, todo se revierte: transacción, movimiento de cuenta y de caja,
asiento, numeración y saldo.

El laboratorio de exportaciones E7 no tiene créditos ni el catálogo SIS de E9-09
(`Pago_Credito`): el tramo del crédito se sustituye por una falla controlada, posterior al
depósito, que es justamente lo que la atomicidad debe cubrir. El pago exitoso de punta a
punta requiere un laboratorio con E9-08/E9-09.
"""

import os
from collections.abc import Iterator
from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException, Response
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.pool import NullPool
from starlette.requests import Request

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.security.auth import Usuario
from app.modules.caja import service as caja_service
from app.modules.caja.schemas import Desglose
from app.modules.creditos import pagos, pagos_api
from app.modules.transacciones.contabilidad_ventanilla import DependenciasDeposito
from tests.caja_contexto import usuario

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CAJ09_EXPORTACION_SQL") != "1",
    reason="Requiere la exportación institucional restaurada y la semilla CAJ-09.",
)

CAJERO = 7
VARIABLES_ELIMINADAS = tuple(
    f"CAJA_{tipo}_{dato}"
    for tipo in ("DEPOSITO", "RETIRO")
    for dato in ("CANAL", "PAIS", "MOVIMIENTO", "PROCESAMIENTO")
)
ESTADO = text("""
    SELECT (SELECT COUNT(*) FROM Transacciones.Transaccion),
           (SELECT COUNT(*) FROM Cuentas.MovimientoTransaccion),
           (SELECT COUNT(*) FROM Caja.MovimientosCaja),
           (SELECT COUNT(*) FROM Contabilidad.AsientoContable),
           (SELECT COUNT(*) FROM Contabilidad.MovimientosContables),
           (SELECT COUNT(*) FROM Credito.CreditoCancelacionEfectivo),
           (SELECT ISNULL(SUM(CONVERT(bigint, UltimoNumero)), 0)
              FROM Transacciones.SecuenciaComprobante)
""")


@pytest.fixture
def engine() -> Iterator[Engine]:
    def abrir():
        return pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
            "DATABASE=CooperativaDB_E7_Actual_Lab;Trusted_Connection=yes;"
            "Encrypt=yes;TrustServerCertificate=yes;",
            timeout=5,
        )

    motor = create_engine("mssql+pyodbc://", creator=abrir, poolclass=NullPool)
    yield motor
    motor.dispose()


def _cajero() -> Usuario:
    base = usuario("CAJERO")
    return Usuario(
        id_usuario=base.id_usuario,
        id_sesion=base.id_sesion,
        id_organizacion=None,
        nombre=base.nombre,
        email=base.email,
        roles=base.roles,
        permisos=base.permisos,
        id_agencia="001",
        id_interno=CAJERO,
    )


def _peticion() -> Request:
    return Request({"type": "http", "client": ("127.0.0.1", 50000), "headers": []})


def test_cobro_efectivo_revierte_deposito_y_asiento_si_falla_el_pago(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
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
                "SELECT IdCuenta, Saldo FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA'"
            )
        ).one()
        jornada = conn.scalar(
            text(
                "SELECT IdJornadaCaja FROM Caja.JornadasCaja "
                "WHERE IdUsuario=:u AND Estado='ABIERTA'"
            ),
            {"u": CAJERO},
        )
        denominacion = conn.scalar(
            text(
                "SELECT IdDenominacion FROM Catalogo.Denominacion "
                "WHERE Valor=10 AND Estado='A'"
            )
        )
        esperado = conn.execute(
            text("""
            SELECT c.IdCanal, t.CodigoProcesamiento, p.CodigoPais
            FROM Canal.Canal c
            JOIN Transacciones.TipoTransaccionCanal t
              ON t.IdCanal = c.IdCanal AND t.CodigoTipo = 'Deposito'
            CROSS JOIN Organizacion.Agencia a
            JOIN Catalogo.Ciudad ci ON ci.IdCiudad = a.IdCiudad
            JOIN Catalogo.Paises p ON p.CodigoPais = ci.CodigoPais
            WHERE c.CodigoCanal = 'VENT' AND a.IdAgencia = '001'
        """)
        ).one()
        efectivo_antes = caja_service.saldo_esperado(
            caja_service._totales(conn, jornada)
        )
        antes = tuple(conn.execute(ESTADO).one())
        conn.rollback()
    assert jornada is not None and denominacion is not None

    observado: dict[str, Any] = {}

    def pago_que_falla(conn: Connection, **datos: Any):
        # Dentro de la transacción compartida: el depósito ya está registrado.
        deposito = datos["id_deposito_efectivo"]
        observado["deposito"] = (
            conn.execute(
                text("""
                SELECT t.IdCanal, t.CodigoProcesamiento, t.CodigoPaisOrigen, t.Estado,
                       t.Monto, a.TotalDebito, a.TotalCredito,
                       (SELECT SUM(CASE m.TipoMovimiento WHEN 'DEBITO' THEN m.Monto
                                   ELSE -m.Monto END)
                          FROM Contabilidad.MovimientosContables m
                         WHERE m.IdAsientoContable = a.IdAsientoContable) AS Diferencia
                FROM Transacciones.Transaccion t
                JOIN Contabilidad.AsientoContable a ON a.IdTransaccion = t.IdTransaccion
                WHERE t.IdTransaccion = :id
            """),
                {"id": deposito},
            )
            .mappings()
            .one()
        )
        raise problema(409, "PAGO_CREDITO_FALLIDO", "Falla del pago tras el depósito.")

    monkeypatch.setattr(pagos, "ejecutar_pago", pago_que_falla)
    datos = pagos_api.CancelacionEfectivo(
        id_jornada=jornada,
        id_cuenta_origen=cuenta,
        monto=Decimal("20.00"),
        desglose=[Desglose(id_denominacion=denominacion, cantidad=2)],
    )
    with engine.connect() as conn, pytest.raises(HTTPException) as error:
        pagos_api.cobrar_en_efectivo(
            2147483647,
            datos,
            conn,
            _cajero(),
            _peticion(),
            Response(),
            f"E7CRE-{uuid4().hex[:12]}",
            DependenciasDeposito(),
            cancelacion=False,
        )
    assert error.value.status_code == 409
    assert cast(dict[str, str], error.value.detail)["code"] == "PAGO_CREDITO_FALLIDO"

    # El depósito se registró con los catálogos, con su asiento cuadrado...
    deposito = observado["deposito"]
    assert (
        deposito["IdCanal"],
        deposito["CodigoProcesamiento"],
        deposito["CodigoPaisOrigen"],
    ) == tuple(esperado)
    assert deposito["Estado"] == "Completada"
    assert deposito["TotalDebito"] == deposito["TotalCredito"] == Decimal("20.00")
    assert deposito["Diferencia"] == 0

    # ...y la falla del pago lo revirtió todo, incluida la numeración y el efectivo.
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
            == efectivo_antes
        )
    get_settings.cache_clear()
