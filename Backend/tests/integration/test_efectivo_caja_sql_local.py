"""E7-04: orden fondos → efectivo de la caja, contra SQL Server local.

Reproduce de forma determinista la secuencia que hacía intermitente la prueba de retiros
concurrentes: un retiro en una caja sin efectivo pasa la autorización de fondos, se rechaza
por efectivo y no consume saldo; el mismo retiro en otra caja con efectivo se completa; el
siguiente se rechaza por fondos. Jornadas y cuenta nuevas en cada corrida.
"""

import os
from decimal import Decimal
from typing import cast
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.core.config.settings import get_settings
from app.modules.caja import service
from app.modules.caja.schemas import DepositoVentanilla, RetiroVentanilla
from app.modules.caja.service import TipoVentanilla
from app.modules.transacciones.contabilidad_ventanilla import (
    DependenciasDeposito,
    DependenciasRetiro,
)
from tests.caja_contexto import usuario
from tests.documentos_lab import documento_vigente
from tests.e7_jornadas import dinero_inicial_consistente, jornada_nueva
from tests.integration.test_persona_ventanilla_sql_local import motor, nueva_cuenta

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CAJ09_EXPORTACION_SQL") != "1"
    or os.getenv("E7_CAJ11_EXPORTACION_SQL") != "1",
    reason="Requiere la exportación institucional restaurada y las semillas CAJ-09/11.",
)

CAJERO_CON_EFECTIVO = 12
CAJERO_SIN_EFECTIVO = 13


def test_fondos_antes_que_efectivo_y_sin_consumo_de_saldo() -> None:
    engine = motor()
    try:
        with engine.begin() as conn:
            assert conn.scalar(
                text("SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))")
            ) not in (5, 8), "Solo SQL Server local"
            cuenta = nueva_cuenta(conn, "Activa")
            titular, tipo_doc, numero_doc = conn.execute(
                text("""
                SELECT c.IdCliente, cl.TipoDocumento, cl.Identificacion
                FROM Cuentas.Cuenta c JOIN Clientes.Cliente cl ON cl.IdCliente=c.IdCliente
                WHERE c.IdCuenta=:id
                """),
                {"id": cuenta},
            ).one()
            # Pasaporte completo, como lo exige Clientes (no POR_COMPLETAR)
            tipo_doc, numero_doc = documento_vigente(conn, titular)
            con_efectivo = jornada_nueva(conn, CAJERO_CON_EFECTIVO, Decimal(1000))
            sin_efectivo = jornada_nueva(conn, CAJERO_SIN_EFECTIVO, Decimal(100))
            for jornada in (con_efectivo, sin_efectivo):
                assert dinero_inicial_consistente(conn, jornada)
            # Canal y país los resuelve el adaptador desde el catálogo.
            assert conn.scalar(
                text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'")
            )
            denominacion = conn.scalar(
                text("SELECT IdDenominacion FROM Catalogo.Denominacion WHERE Valor=10")
            )

        def operar(cajero: int, jornada: int, tipo: TipoVentanilla, monto: int):
            base = {
                "idCuenta": cuenta,
                "monto": f"{monto}.00",
                "registroUnico": uuid4().hex[:12].upper(),
                "desglose": [{"idDenominacion": denominacion, "cantidad": monto // 10}],
            }
            if tipo == "Deposito":
                datos = DepositoVentanilla.model_validate(base)
                deps = DependenciasDeposito()
            else:
                datos = RetiroVentanilla.model_validate(
                    {
                        **base,
                        "idClientePresentante": titular,
                        "tipoDocumentoVerificado": str(tipo_doc).strip(),
                        "numeroDocumentoVerificado": str(numero_doc).strip(),
                    }
                )
                deps = DependenciasRetiro()
            with engine.connect() as conn:
                try:
                    comprobante, _ = service.operacion_ventanilla(
                        conn,
                        usuario("CAJERO"),
                        cajero,
                        jornada,
                        datos,
                        "127.0.0.1",
                        deps,
                        tipo,
                    )
                except HTTPException as error:
                    return error.status_code, cast(dict, error.detail)["code"]
                return 201, comprobante.id_transaccion

        def saldo() -> Decimal:
            with engine.connect() as conn:
                return Decimal(
                    conn.scalar(
                        text(
                            "SELECT Saldo - SaldoRetenido FROM Cuentas.Cuenta WHERE IdCuenta=:id"
                        ),
                        {"id": cuenta},
                    )
                )

        get_settings.cache_clear()
        assert operar(CAJERO_CON_EFECTIVO, con_efectivo, "Deposito", 300)[0] == 201
        assert saldo() == Decimal(300)

        # La caja sin efectivo no paga 200 aunque la cuenta tenga fondos: no consume saldo.
        assert operar(CAJERO_SIN_EFECTIVO, sin_efectivo, "Retiro", 200) == (
            409,
            "EFECTIVO_INSUFICIENTE_EN_CAJA",
        )
        assert saldo() == Decimal(300)
        # La misma cuenta en una caja con efectivo: se paga.
        assert operar(CAJERO_CON_EFECTIVO, con_efectivo, "Retiro", 200)[0] == 201
        assert saldo() == Decimal(100)
        # El siguiente retiro ve el saldo nuevo: fondos insuficientes, en cualquier caja.
        for cajero, jornada in (
            (CAJERO_CON_EFECTIVO, con_efectivo),
            (CAJERO_SIN_EFECTIVO, sin_efectivo),
        ):
            assert operar(cajero, jornada, "Retiro", 200) == (
                422,
                "FONDOS_INSUFICIENTES",
            )
        assert saldo() == Decimal(100)
    finally:
        engine.dispose()
