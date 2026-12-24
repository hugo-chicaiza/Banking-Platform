"""Concurrencia del cierre y acreditación del retiro en una copia local desechable."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date

import pytest
from sqlalchemy import Engine, text

from app.modules.caja.repository import autorizacion_retiro_vigente
from app.modules.contabilidad.repository import bloquear_contabilizacion
from tests.copias_sql import copia_desechable, motor

pytestmark = pytest.mark.skipif(
    os.getenv("E406_CAJA_SQL_LOCAL") != "1", reason="Requiere laboratorio local E7"
)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with contextmanager(copia_desechable)(
        "CooperativaDB_E7_Actual_Lab", "CooperativaDB_E406_Caja_Lab"
    ) as base:
        db = motor(base)
        try:
            yield db
        finally:
            db.dispose()


@pytest.mark.parametrize("confirmar", [True, False])
def test_bloqueo_exclusivo_hasta_fin_de_transaccion(engine, confirmar):
    disponible = text("""
        SELECT APPLOCK_TEST('public','Contabilidad.ContabilizarAsiento','Exclusive','Transaction')
    """)
    with engine.connect() as cierre, engine.begin() as operacion:
        tx = cierre.begin()
        bloquear_contabilizacion(cierre)
        assert (
            cierre.scalar(
                text("""
            SELECT APPLOCK_MODE('public','Contabilidad.ContabilizarAsiento','Transaction')
        """)
            )
            == "Exclusive"
        )
        assert operacion.scalar(disponible) == 0
        if confirmar:
            tx.commit()
        else:
            tx.rollback()
        assert operacion.scalar(disponible) == 1
        bloquear_contabilizacion(operacion)


def test_permiso_de_retiro_exige_cuenta_persona_y_vigencia(engine):
    with engine.connect() as conn:
        cuenta, persona = conn.execute(
            text("""
            SELECT TOP (1) c.IdCuenta,p.IdCliente FROM Cuentas.Cuenta c
            CROSS JOIN Clientes.Cliente p
            WHERE c.IdCliente<>p.IdCliente AND p.TipoCliente='Natural' AND p.Estado='Activo'
              AND NOT EXISTS (SELECT 1 FROM Cuentas.CuentaAutorizado a
                WHERE a.IdCuenta=c.IdCuenta AND a.IdClienteAutorizado=p.IdCliente)
        """)
        ).one()
        conn.execute(
            text("""
            INSERT INTO Cuentas.CuentaAutorizado
                (IdCuenta,IdClienteAutorizado,Rol,FechaInicio,FechaFin,CreadoPor)
            VALUES (:cuenta,:persona,'Firmante','20261201','20261215',7)
        """),
            {"cuenta": cuenta, "persona": persona},
        )
        dia = date(2026, 12, 15)
        assert autorizacion_retiro_vigente(
            conn, cuenta, persona, "Firmante", dia, None, None
        )
        assert not autorizacion_retiro_vigente(
            conn, cuenta, persona, "Firmante", date(2026, 12, 16), None, None
        )
        assert not autorizacion_retiro_vigente(
            conn, cuenta, persona, "Firmante", dia, None, 1
        )
        assert not autorizacion_retiro_vigente(
            conn, cuenta, persona, "Tutor", dia, 1, None
        )
        conn.rollback()
