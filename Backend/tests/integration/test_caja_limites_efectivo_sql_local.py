"""CAJ · Mínimo de apertura y máximo por caja en la exportación institucional local.

Todo ocurre en una transacción que se revierte: la migración, las cajas de prueba, los
valores del parámetro y la aprobación del máximo. Una segunda conexión comprueba que un
cambio del mínimo y otro del máximo no pueden validarse a la vez.
"""

import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from app.modules.aprobaciones.registro import Objetivo
from app.modules.caja import limite_efectivo
from app.modules.parametros import general, mantenimiento, minimo_apertura
from app.modules.parametros.service import hoy
from tests.caja_contexto import detalle
from tests.integration import test_cobro_credito_efectivo_sql_local as cobro_efectivo

pytestmark = pytest.mark.skipif(
    os.getenv("CAJ_LIMITES_SQL_LOCAL") != "1",
    reason="Requiere la exportación institucional restaurada (CooperativaDB_E7_Actual_Lab).",
)

# Mismo motor de la exportación institucional que usa el cobro de crédito en efectivo.
engine = cobro_efectivo.engine
ACTOR = "user_caj_limites_lab"
MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612101000_caj_monto_minimo_apertura.up.sql"
)


def _codigo(error: pytest.ExceptionInfo[HTTPException]) -> str:
    return detalle(error.value)["code"]


def _caja(conn: Connection, codigo: str, limite: str) -> int:
    return int(
        conn.execute(
            text("""
            INSERT Caja.CajaFisica (IdAgencia, CodigoCaja, Estado, LimiteEfectivoCaja)
            OUTPUT inserted.IdCajaFisica VALUES ('001', :codigo, 1, :limite)
        """),
            {"codigo": codigo, "limite": Decimal(limite)},
        ).scalar_one()
    )


def _limite(conn: Connection, id_caja: int) -> Decimal:
    return conn.execute(
        text("SELECT LimiteEfectivoCaja FROM Caja.CajaFisica WHERE IdCajaFisica=:id"),
        {"id": id_caja},
    ).scalar_one()


def _rechaza(codigo: str, accion) -> HTTPException:
    with pytest.raises(HTTPException) as error:
        accion()
    assert _codigo(error) == codigo, error.value.detail
    return error.value


def test_minimo_y_maximo_coherentes_con_vigencias_y_bloqueo(engine: Engine) -> None:
    fecha = hoy()
    conn = engine.connect()
    transaccion = conn.begin()
    try:
        conn.exec_driver_sql(
            "EXEC sys.sp_set_session_context N'migration_database', ?",
            (conn.exec_driver_sql("SELECT DB_NAME()").scalar(),),
        )
        for _ in range(2):  # idempotente
            conn.exec_driver_sql(MIGRACION.read_text(encoding="utf-8"))
        definicion = general.definicion(conn, minimo_apertura.CLAVE)
        assert (definicion["EsSensible"], definicion["AdmiteAgencia"]) == (True, True)
        assert general.historial(conn, minimo_apertura.CLAVE) == []
        # Sin valor no se exige mínimo.
        assert limite_efectivo.minimo_vigente(conn, fecha, "001") is None

        # Solo las cajas de la prueba tienen máximo en la agencia 001.
        conn.execute(
            text(
                "UPDATE Caja.CajaFisica SET LimiteEfectivoCaja=NULL WHERE IdAgencia='001'"
            )
        )
        chica = _caja(conn, "LIM-A", "4000")
        _caja(conn, "LIM-B", "8000")

        def programar(valor: str, desde=fecha, agencia: str | None = None) -> int:
            return general.programar(
                conn, minimo_apertura.CLAVE, valor, desde, agencia=agencia, actor=ACTOR
            )

        error = _rechaza("MINIMO_SUPERA_LIMITE_CAJA", lambda: programar("5000"))
        assert detalle(error)["bloqueos"] == [
            f"001/LIM-A: máximo 4000.00, mínimo 5000.00 desde {fecha.isoformat()}"
        ]

        # Valor propio de la agencia, con fin, y su continuación: prevalecen sobre 5000.
        fin = fecha + timedelta(days=4)
        general.registrar(
            conn,
            minimo_apertura.CLAVE,
            "3000",
            fecha,
            hasta=fin,
            agencia="001",
            actor=ACTOR,
        )
        continuacion = programar("3000", fin + timedelta(days=1), "001")
        programar("5000")
        assert limite_efectivo.minimo_vigente(conn, fecha, "001") == Decimal(3000)

        # Cancelar la continuación dejaría regir 5000 desde el quinto día. La cancelación
        # escribe antes de revalidar: el endpoint revierte, aquí lo hace el savepoint.
        punto = conn.begin_nested()
        _rechaza(
            "MINIMO_SUPERA_LIMITE_CAJA",
            lambda: mantenimiento.cancelar_futuro(
                conn, minimo_apertura.CLAVE, continuacion, "001", fecha
            ),
        )
        punto.rollback()

        # Un aumento futuro del valor propio también se compara con el máximo.
        _rechaza(
            "MINIMO_SUPERA_LIMITE_CAJA",
            lambda: programar("4500", fin + timedelta(days=3), "001"),
        )

        # Dotación INICIAL frente al mínimo efectivo.
        _rechaza(
            "DOTACION_INICIAL_INSUFICIENTE",
            lambda: limite_efectivo.exigir_minimo_inicial(
                conn, "001", chica, Decimal("2999.99"), fecha
            ),
        )
        limite_efectivo.exigir_minimo_inicial(conn, "001", chica, Decimal(3000), fecha)

        # El máximo no puede quedar por debajo del mínimo; un cambio válido se aplica.
        manejador = limite_efectivo.ManejadorLimiteEfectivo()
        objetivo = Objetivo("CajaFisica", str(chica), "001")
        _rechaza(
            "LIMITE_INFERIOR_AL_MINIMO",
            lambda: manejador.preparar(
                conn, objetivo, {"limiteEfectivoCaja": "2500.00"}, fecha
            ),
        )
        plan = manejador.preparar(
            conn, objetivo, {"limiteEfectivoCaja": "3500.00"}, fecha
        )
        assert plan.antes["limiteEfectivoCaja"] == "4000.00"
        assert plan.version == manejador.version(conn, objetivo)
        manejador.aplicar(conn, objetivo, plan.contenido, ACTOR, 1)
        assert _limite(conn, chica) == Decimal("3500.00")
        assert plan.version != manejador.version(conn, objetivo)

        # Mientras esta transacción tiene el bloqueo, otra no puede validar ninguno de los dos.
        with engine.connect() as otra:
            otra.exec_driver_sql("SET LOCK_TIMEOUT 1500")
            for accion in (
                lambda: general.validar(
                    otra, minimo_apertura.CLAVE, "1000", fecha, None, None
                ),
                lambda: manejador.version(otra, objetivo),
            ):
                with pytest.raises(DBAPIError) as bloqueo:
                    accion()
                assert "1222" in str(bloqueo.value.orig)
                otra.rollback()
    finally:
        transaccion.rollback()
        conn.close()
    with engine.connect() as limpia:
        assert (
            limpia.execute(
                text(
                    "SELECT COUNT(*) FROM Caja.CajaFisica WHERE CodigoCaja LIKE 'LIM-_'"
                )
            ).scalar_one()
            == 0
        )
