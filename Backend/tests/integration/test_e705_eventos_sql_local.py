"""E7-05: eventos de comisión en el laboratorio E7. Todo se revierte al terminar."""

import json
import os
from decimal import Decimal

import pytest
from sqlalchemy import URL, create_engine, text
from sqlalchemy.pool import NullPool

from app.modules.parametros.schemas import CobroComision
from app.modules.transacciones import cobro_ventanilla
from app.modules.transacciones.numeracion import bloquear_numeracion

pytestmark = pytest.mark.skipif(
    os.getenv("E705_SQL_LOCAL") != "1", reason="Laboratorio SQL Server local"
)
ODBC = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "DATABASE=CooperativaDB_E7_Actual_Lab;Trusted_Connection=yes;"
    "TrustServerCertificate=yes;"
)


def test_cobro_y_exoneracion_dejan_su_evento() -> None:
    motor = create_engine(
        URL.create("mssql+pyodbc", query={"odbc_connect": ODBC}), poolclass=NullPool
    )
    with motor.connect() as conn, conn.begin() as trx:
        try:
            principal = conn.scalar(
                text("""
                SELECT TOP (1) t.IdTransaccion FROM Transacciones.Transaccion t
                JOIN Canal.Canal ca ON ca.IdCanal=t.IdCanal AND ca.CodigoCanal='VENT'
                JOIN Cuentas.Cuenta c ON c.IdCuenta=t.IdCuenta AND c.Saldo>=10
                WHERE t.TipoTransaccion='Retiro' AND t.TipoOperacion='Normal'
                  AND t.Estado='Completada' AND NOT EXISTS (
                      SELECT 1 FROM Transacciones.TransaccionComision x
                      WHERE x.IdTransaccion=t.IdTransaccion)
                ORDER BY t.IdTransaccion DESC
                """)
            )
            reglas = conn.execute(
                text("""
                SELECT TOP (2) e.IdComision,MIN(e.IdExoneracion)
                FROM Transacciones.ExoneracionComision e
                JOIN Transacciones.Comisiones c ON c.IdComision=e.IdComision
                WHERE c.Categoria='E7LAB' GROUP BY e.IdComision ORDER BY e.IdComision
                """)
            ).all()
            if principal is None or len(reglas) < 2:
                pytest.skip("El laboratorio no tiene la semilla E7LAB")
            assert bloquear_numeracion(conn)
            (cobrada, _), (exonerada, regla) = reglas
            cobro_ventanilla.registrar(
                conn,
                principal,
                [
                    CobroComision(
                        id_comision=cobrada,
                        monto_base=Decimal(2),
                        monto_cobrar=Decimal(2),
                        id_exoneracion=None,
                    ),
                    CobroComision(
                        id_comision=exonerada,
                        monto_base=Decimal(2),
                        monto_cobrar=Decimal(0),
                        id_exoneracion=regla,
                    ),
                ],
            )
            eventos = {
                codigo: json.loads(contenido)
                for codigo, contenido in conn.execute(
                    text("""
                    SELECT CodigoEvento,Contenido FROM Auditoria.EventoPendiente
                    WHERE CodigoEvento LIKE 'TRX[_]COMISION[_]%'
                      AND JSON_VALUE(Contenido,'$.idObjetivo')=:id
                    """),
                    {"id": str(principal)},
                )
            }
            assert set(eventos) == {"TRX_COMISION_COBRADA", "TRX_COMISION_EXONERADA"}
            cambios = eventos["TRX_COMISION_COBRADA"]["cambios"]
            assert cambios["montoCobrado"] == "2.00"
            assert (
                conn.scalar(
                    text(
                        "SELECT TipoTransaccion FROM Transacciones.Transaccion"
                        " WHERE IdTransaccion=:id"
                    ),
                    {"id": cambios["idTransaccionCobro"]},
                )
                == "Cobro_Comision"
            )
            cambios = eventos["TRX_COMISION_EXONERADA"]["cambios"]
            assert cambios["idExoneracion"] == regla
            assert cambios["idTransaccionCobro"] is None
        finally:
            trx.rollback()
