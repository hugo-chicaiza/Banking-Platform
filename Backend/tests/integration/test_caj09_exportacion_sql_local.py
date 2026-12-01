"""CAJ-09 contra la exportación institucional local, con datos ficticios."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.pool import NullPool

from app.core.config.settings import get_settings
from app.core.database.db import cooperativa
from app.modules.caja.router import router
from tests.caja_contexto import usuario
from tests.sesion import simular_sesion

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CAJ09_EXPORTACION_SQL") != "1",
    reason="Requiere una exportación institucional restaurada y la semilla CAJ-09.",
)

ESTADO_OPERACIONES = text("""
    SELECT
     (SELECT COUNT(*) FROM Transacciones.Transaccion),
     (SELECT COUNT(*) FROM Cuentas.MovimientoTransaccion),
     (SELECT COUNT(*) FROM Caja.MovimientosCaja),
     (SELECT COUNT(*) FROM Contabilidad.AsientoContable),
     (SELECT COUNT(*) FROM Contabilidad.MovimientosContables),
     (SELECT COUNT(*) FROM Transacciones.ReintentoVentanilla),
     (SELECT COUNT(*) FROM Auditoria.EventoPendiente),
     (SELECT SUM(Saldo) FROM Contabilidad.CuentasContables)
""")


@pytest.mark.parametrize("estado_inicial", ["Activa", "PendienteDeposito"])
def test_caj09_contabiliza_deposito_sql(
    monkeypatch: pytest.MonkeyPatch,
    estado_inicial: str,
) -> None:
    def abrir():
        return pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
            "DATABASE=CooperativaDB_E7_Actual_Lab;Trusted_Connection=yes;"
            "Encrypt=yes;TrustServerCertificate=yes;",
            timeout=5,
        )

    engine = create_engine("mssql+pyodbc://", creator=abrir, poolclass=NullPool)
    try:
        with engine.begin() as conn:
            assert conn.scalar(
                text("SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))")
            ) not in (5, 8)
            numero = f"E7LAB-{uuid4().hex[:12]}"
            conn.execute(
                text("""
                    INSERT Cuentas.Cuenta (
                        NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,
                        Estado,CreadoPor,MontoAperturaAplicado
                    )
                    SELECT :numero,IdCliente,IdAgencia,IdProducto,IdSubProducto,
                           :estado,CreadoPor,20
                    FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA'
                """),
                {"numero": numero, "estado": estado_inicial},
            )
            cuenta, estado = conn.execute(
                text("""
                SELECT IdCuenta, Estado FROM Cuentas.Cuenta WHERE NumeroCuenta=:numero
            """),
                {"numero": numero},
            ).one()
            assert estado == estado_inicial
            jornada = conn.scalar(
                text("SELECT IdJornadaCaja FROM Caja.JornadasCaja WHERE IdUsuario=7")
            )
            denominacion = conn.scalar(
                text("SELECT IdDenominacion FROM Catalogo.Denominacion WHERE Valor=10")
            )
            canal = conn.scalar(
                text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'")
            )

        monkeypatch.setenv("APP_ENV", "development")
        monkeypatch.setenv("CAJA_DEPOSITO_CANAL", str(canal))
        monkeypatch.setenv("CAJA_DEPOSITO_PAIS", "ECU")
        monkeypatch.setenv("CAJA_DEPOSITO_MOVIMIENTO", "DEPOSITO")
        monkeypatch.setenv("CAJA_DEPOSITO_PROCESAMIENTO", "210000")
        get_settings.cache_clear()

        def conexion() -> Iterator[Connection]:
            with engine.connect() as conn:
                yield conn

        from app.core.security.operador import resolver_id_interno

        def aplicacion(cajero: int) -> FastAPI:
            app = FastAPI()
            app.include_router(router)
            simular_sesion(app, usuario("CAJERO"))
            app.dependency_overrides[cooperativa] = conexion
            app.dependency_overrides[resolver_id_interno] = lambda: cajero
            return app

        app = aplicacion(7)
        ruta = f"/caja/jornadas/{jornada}/depositos"
        cuerpo = {
            "idCuenta": cuenta,
            "monto": "100.00",
            "registroUnico": uuid4().hex[:12].upper(),
            "desglose": [{"idDenominacion": denominacion, "cantidad": 10}],
        }
        bajo = {
            **cuerpo,
            "monto": "10.00",
            "registroUnico": uuid4().hex[:12].upper(),
            "desglose": [{"idDenominacion": denominacion, "cantidad": 1}],
        }
        with TestClient(app) as client:
            if estado_inicial == "PendienteDeposito":
                rechazo = client.post(ruta, json=bajo)
                assert rechazo.status_code == 422, rechazo.text
                assert rechazo.json()["code"] == "MONTO_BAJO_APERTURA"
                with engine.begin() as conn:
                    conn.execute(
                        text("""
                        IF NOT EXISTS (
                            SELECT 1 FROM Catalogo.CodigosRespuesta WHERE CodigoRespuesta='05'
                        )
                        INSERT Catalogo.CodigosRespuesta (CodigoRespuesta,Descripcion,Categoria)
                        VALUES ('05','Rechazo de prueba','RechazoLimite');
                    """)
                    )
                    restriccion = conn.scalar(
                        text("""
                            INSERT ProductosFinancieros.ProductoRestriccion (
                                IdSubProducto,TipoRestriccion,Monto,Descripcion,
                                VigenciaDesde,Estado,RegistradoPor
                            )
                            OUTPUT inserted.IdRestriccion
                            SELECT IdSubProducto,'SALDO_MAXIMO',50,'Prueba ficticia AC5',
                                   '20200101','A',7
                            FROM Cuentas.Cuenta WHERE IdCuenta=:id
                        """),
                        {"id": cuenta},
                    )
                    antes = tuple(conn.execute(ESTADO_OPERACIONES).one())
                intento = {**cuerpo, "registroUnico": uuid4().hex[:12].upper()}
                try:
                    for _ in range(2):
                        fallo = client.post(ruta, json=intento)
                        assert fallo.status_code == 422, fallo.text
                        assert fallo.json()["code"] == "OPERACION_RECHAZADA"
                    with engine.connect() as conn:
                        despues = tuple(conn.execute(ESTADO_OPERACIONES).one())
                        assert despues == (
                            antes[0] + 1,
                            *antes[1:5],
                            antes[5] + 1,
                            antes[6] + 1,
                            antes[7],
                        )
                        assert tuple(
                            conn.execute(
                                text("""
                            SELECT t.Estado,t.CodigoRespuesta,c.Estado,c.Saldo
                            FROM Transacciones.Transaccion t
                            JOIN Cuentas.Cuenta c ON c.IdCuenta=t.IdCuenta
                            WHERE t.RegistroUnico=:clave
                        """),
                                {"clave": intento["registroUnico"]},
                            ).one()
                        ) == (
                            "Rechazada",
                            "05",
                            "PendienteDeposito",
                            Decimal(0),
                        )
                finally:
                    with engine.begin() as conn:
                        conn.execute(
                            text(
                                "DELETE ProductosFinancieros.ProductoRestriccion WHERE IdRestriccion=:id"
                            ),
                            {"id": restriccion},
                        )
            for campo in (
                "saldo",
                "estado",
                "idAgencia",
                "idCajero",
                "idFechaContable",
                "comision",
            ):
                invalida = client.post(ruta, json={**cuerpo, campo: 1})
                assert invalida.status_code == 400, invalida.text
                assert campo in {error["field"] for error in invalida.json()["errors"]}
            with engine.begin() as conn:
                conn.execute(
                    text("""
                    UPDATE Contabilidad.PlantillaAsiento SET Estado=0
                    WHERE CodigoPlantilla='CAJA_DEPOSITO'
                """)
                )
            try:
                fallo = client.post(ruta, json=cuerpo)
                assert fallo.status_code >= 400, fallo.text
                with engine.connect() as conn:
                    assert tuple(
                        conn.execute(
                            text("""
                        SELECT Estado,Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id
                    """),
                            {"id": cuenta},
                        ).one()
                    ) == (estado_inicial, Decimal(0))
                    assert (
                        conn.scalar(
                            text("""
                        SELECT COUNT(*) FROM Transacciones.Transaccion
                        WHERE IdCuenta=:id AND Estado='Completada'
                    """),
                            {"id": cuenta},
                        )
                        == 0
                    )
            finally:
                with engine.begin() as conn:
                    conn.execute(
                        text("""
                        UPDATE Contabilidad.PlantillaAsiento SET Estado=1
                        WHERE CodigoPlantilla='CAJA_DEPOSITO'
                    """)
                    )

            if estado_inicial == "Activa":
                with engine.begin() as conn:
                    conn.execute(
                        text("""
                        CREATE TRIGGER Auditoria.trg_E7401_PruebaFallo
                        ON Auditoria.EventoPendiente AFTER INSERT AS
                        IF EXISTS (SELECT 1 FROM inserted WHERE CodigoEvento='REGISTRAR_DEPOSITO')
                            THROW 57440,'Fallo de escritura en el laboratorio E7.',1;
                    """)
                    )
                    antes = conn.execute(ESTADO_OPERACIONES).one()
                try:
                    fallo = client.post(ruta, json=cuerpo)
                    assert fallo.status_code == 503, fallo.text
                    assert fallo.json()["code"] == "AUDITORIA_OPERACION_NO_DISPONIBLE"
                    with engine.connect() as conn:
                        despues = conn.execute(ESTADO_OPERACIONES).one()
                        assert despues == antes
                        assert (
                            conn.scalar(
                                text(
                                    "SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"
                                ),
                                {"id": cuenta},
                            )
                            == 0
                        )
                finally:
                    with engine.begin() as conn:
                        conn.execute(
                            text("DROP TRIGGER Auditoria.trg_E7401_PruebaFallo")
                        )

            barrera = Barrier(2)

            def depositar(_):
                barrera.wait(timeout=10)
                return client.post(ruta, json=cuerpo)

            with ThreadPoolExecutor(max_workers=2) as ejecutores:
                resultados = list(ejecutores.map(depositar, range(2)))
            assert sorted(r.status_code for r in resultados) == [200, 201], [
                r.text for r in resultados
            ]
            repeticion, respuesta = sorted(resultados, key=lambda r: r.status_code)
            assert repeticion.headers["Idempotent-Replay"] == "true"
            assert repeticion.json() == respuesta.json()
            conflicto = client.post(
                ruta, json={**cuerpo, "observacion": "Contenido distinto"}
            )
            assert conflicto.status_code == 409, conflicto.text
            assert conflicto.json()["code"] == "REGISTRO_UNICO_REUTILIZADO"
            simular_sesion(app, usuario("CAJERO", agencia="002"))
            otra_agencia = client.post(ruta, json=cuerpo)
            assert otra_agencia.status_code == 409, otra_agencia.text
            assert otra_agencia.json()["code"] == "REGISTRO_UNICO_REUTILIZADO"

        with engine.connect() as conn:
            assert tuple(
                conn.execute(
                    text("""
                SELECT Estado, Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id
            """),
                    {"id": cuenta},
                ).one()
            ) == ("Activa", Decimal("100.00"))
            transaccion = respuesta.json()["idTransaccion"]
            assert respuesta.json()["numeroComprobante"].startswith("VEN-001-")
            assert tuple(
                conn.execute(
                    text("""
                SELECT m.Monto, caja.Monto, a.Estado, a.TotalDebito, a.TotalCredito
                FROM Cuentas.MovimientoTransaccion m
                JOIN Caja.MovimientosCaja caja ON caja.IdTransaccion=m.IdTransaccion
                JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=caja.IdAsientoContable
                WHERE m.IdTransaccion=:id
            """),
                    {"id": transaccion},
                ).one()
            ) == (
                Decimal(100),
                Decimal(100),
                "CONTABILIZADO",
                Decimal(100),
                Decimal(100),
            )
            lineas = conn.execute(
                text("""
                    SELECT c.CodigoCuenta, m.TipoMovimiento, m.Monto
                    FROM Contabilidad.MovimientosContables m
                    JOIN Contabilidad.CuentasContables c
                      ON c.IdCuentaContable=m.IdCuentaContable
                    WHERE m.IdTransaccion=:id
                    ORDER BY c.CodigoCuenta
                """),
                {"id": transaccion},
            ).all()
            assert lineas == [
                ("11010510", "DEBITO", Decimal(100)),
                ("21013505", "CREDITO", Decimal(100)),
            ]
            assert (
                conn.scalar(
                    text("""
                SELECT COUNT(*) FROM Auditoria.EventoPendiente
                WHERE CodigoEvento='REGISTRAR_DEPOSITO'
                  AND JSON_VALUE(Contenido,'$.idObjetivo')=:objetivo
            """),
                    {"objetivo": str(transaccion)},
                )
                == 1
            )

        if estado_inicial == "Activa":
            with engine.begin() as conn:
                jornada_segundo = conn.scalar(
                    text("""
                    SET NOCOUNT ON;
                    IF NOT EXISTS (SELECT 1 FROM Caja.JornadasCaja WHERE IdUsuario=8)
                    BEGIN
                        INSERT Caja.CajaFisica (
                            IdAgencia, CodigoCaja, Estado, FechaCreacion
                        ) VALUES ('001', 'E7LAB-CONTADOR-2', 1, SYSDATETIME());
                        INSERT Caja.JornadasCaja (
                            IdUsuario, IdCajaFisica, IdAgencia, FechaHoraApertura,
                            DineroInicial, Estado
                        ) VALUES (8, CONVERT(int, SCOPE_IDENTITY()), '001', SYSDATETIME(),
                                  500, 'ABIERTA');
                    END;
                    DECLARE @jornada int = (
                        SELECT IdJornadaCaja FROM Caja.JornadasCaja WHERE IdUsuario=8
                    );
                    IF NOT EXISTS (
                        SELECT 1 FROM Caja.DotacionesCaja
                        WHERE IdJornadaCaja=@jornada AND TipoDotacion='INICIAL'
                    )
                    BEGIN
                        DECLARE @boveda int = (
                            SELECT IdBoveda FROM Boveda.Boveda WHERE CodigoBoveda='E7LAB'
                        );
                        DECLARE @fecha int = (
                            SELECT TOP (1) IdFechaContable FROM Contabilidad.FechaContable
                            ORDER BY Fecha
                        );
                        INSERT Boveda.MovimientoBoveda (
                            IdBoveda, TipoMovimiento, Naturaleza, Monto, SaldoAnterior,
                            SaldoPosterior, AutorizadoPor, IdUsuarioMovimiento, IdFechaContable
                        ) VALUES (@boveda, 'DotacionCaja', 'E', 500, 1000, 500, 9, 8, @fecha);
                        INSERT Caja.DotacionesCaja (
                            IdJornadaCaja, IdBoveda, AutorizadoPor, Monto, TipoDotacion,
                            IdMovimientoBoveda, IdFechaContable
                        ) VALUES (@jornada, @boveda, 9, 500, 'INICIAL', SCOPE_IDENTITY(), @fecha);
                    END;
                    SELECT @jornada;
                """)
                )
            barrera_dos_cajeros = Barrier(2)

            def depositar_por_cajero(cajero: int, id_jornada: object):
                with TestClient(aplicacion(cajero)) as cliente:
                    barrera_dos_cajeros.wait(timeout=10)
                    return cliente.post(
                        f"/caja/jornadas/{id_jornada}/depositos",
                        json={**cuerpo, "registroUnico": uuid4().hex[:12].upper()},
                    )

            with ThreadPoolExecutor(max_workers=2) as ejecutores:
                primero = ejecutores.submit(depositar_por_cajero, 7, jornada)
                segundo = ejecutores.submit(depositar_por_cajero, 8, jornada_segundo)
                respuestas = [primero.result(timeout=25), segundo.result(timeout=25)]
            assert [r.status_code for r in respuestas] == [201, 201], [
                r.text for r in respuestas
            ]
            comprobantes = sorted(r.json()["numeroComprobante"] for r in respuestas)
            assert all(c.startswith("VEN-001-") for c in comprobantes)
            assert int(comprobantes[1][-7:]) == int(comprobantes[0][-7:]) + 1
    finally:
        get_settings.cache_clear()
        engine.dispose()
