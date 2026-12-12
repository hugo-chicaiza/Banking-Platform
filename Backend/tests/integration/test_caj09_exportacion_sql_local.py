"""CAJ-09 contra la exportación institucional local, con datos ficticios."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from typing import cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.pool import NullPool

from app.core.config.settings import get_settings
from app.core.database.db import cooperativa
from app.core.database.procedimientos import ejecutar_con_salidas
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones import router as rutas_aprobaciones
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.servicio import Servicio
from app.modules.caja import service
from app.modules.caja.router import router
from app.modules.caja.schemas import RetiroVentanilla
from app.modules.transacciones import nucleo
from app.modules.transacciones.contabilidad_ventanilla import DependenciasRetiro
from app.modules.transacciones.router import router as router_transacciones
from tests.caja_contexto import usuario
from tests.e7_jornadas import dinero_inicial_consistente, jornada_nueva
from tests.sesion import simular_sesion

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CAJ09_EXPORTACION_SQL") != "1",
    reason="Requiere una exportación institucional restaurada y la semilla CAJ-09.",
)

# Tipo de documento del cliente ficticio de la semilla E7LAB.
DOCUMENTO_LAB = "P"
IDENTIFICACION_LAB = "E7FICTICIO"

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


@contextmanager
def caducar_plantillas_qa(engine: Engine, codigo: str):
    # El motor protege Estado, incluso en QA, para plantillas ya utilizadas.
    with engine.begin() as conn:
        anteriores = (
            conn.execute(
                text(
                    "SELECT IdPlantillaAsiento AS id, VigenciaHasta AS hasta FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla=:codigo"
                ),
                {"codigo": codigo},
            )
            .mappings()
            .all()
        )
        assert anteriores
        conn.execute(
            text(
                "UPDATE Contabilidad.PlantillaAsiento SET VigenciaHasta=VigenciaDesde WHERE CodigoPlantilla=:codigo"
            ),
            {"codigo": codigo},
        )
    try:
        yield
    finally:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE Contabilidad.PlantillaAsiento SET VigenciaHasta=:hasta WHERE IdPlantillaAsiento=:id"
                ),
                [dict(fila) for fila in anteriores],
            )


def comprobar_aprobacion_real(
    app: FastAPI,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    jornada: int,
    canal: int,
    cuenta: int,
    titular: int,
) -> None:
    def abrir_seguridad():
        return pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
            "DATABASE=SeguridadDB_E7_Actual_Lab;Trusted_Connection=yes;"
            "Encrypt=yes;TrustServerCertificate=yes;",
            timeout=5,
        )

    seguridad = create_engine(
        "mssql+pyodbc://", creator=abrir_seguridad, poolclass=NullPool
    )
    # La traducción rol → GrupoID es de E1-11 (parametros.limites); aquí se sustituye.
    monkeypatch.setattr(
        nucleo, "grupos_limite", lambda roles: (71,) if "CAJERO" in roles else ()
    )
    org = "org_e7lab"
    cajero = replace(
        usuario("CAJERO"), id_organizacion=org, id_usuario="user_e7_cajero"
    )
    supervisor = replace(
        usuario("SUPERVISOR"), id_organizacion=org, id_usuario="user_e7_supervisor"
    )
    actores = {
        cajero.id_usuario: identidad.Actor(
            cajero.id_usuario, org, "Cajero", 7, ("CAJERO",), frozenset(), ("001",)
        ),
        supervisor.id_usuario: identidad.Actor(
            supervisor.id_usuario,
            org,
            "Supervisor",
            9,
            ("SUPERVISOR",),
            frozenset({"caja:aprobar-monetaria"}),
            ("001",),
        ),
    }

    def vigente(sujeto: str, organizacion: str) -> identidad.Actor:
        assert organizacion == org
        return actores[sujeto]

    cola = Servicio(seguridad, engine, registro_inicial(), vigente)
    monkeypatch.setattr(identidad, "vigente", vigente)
    fabrica = rutas_aprobaciones.servicio
    app.include_router(rutas_aprobaciones.router)
    app.include_router(router_transacciones)
    app.dependency_overrides[fabrica] = lambda: cola
    monkeypatch.setattr(rutas_aprobaciones, "servicio", lambda: cola)
    with engine.begin() as conn:
        limite = conn.scalar(
            text("""
            INSERT Parametros.LimiteOperacion (
                CodigoTipoTransaccion,IdCanal,IdAgencia,GrupoID,MontoRequiereAprobacion,
                MontoMaximoOperacion,VigenciaDesde
            )
            OUTPUT inserted.IdLimiteOperacion
            VALUES ('Retiro',:canal,'001',71,10,100,'20200101')
        """),
            {"canal": canal},
        )
        antes = tuple(conn.execute(ESTADO_OPERACIONES).one())
    try:
        simular_sesion(app, cajero)
        ruta = f"/caja/jornadas/{jornada}/retiros"
        datos = {
            "idCuenta": cuenta,
            "idClientePresentante": titular,
            "tipoDocumentoVerificado": DOCUMENTO_LAB,
            "numeroDocumentoVerificado": IDENTIFICACION_LAB,
            "monto": "20.00",
            "registroUnico": uuid4().hex[:12].upper(),
        }
        with TestClient(app) as cliente:
            pendiente = cliente.post(ruta, json=datos)
            assert pendiente.status_code == 202, pendiente.text
            id_solicitud = pendiente.json()["idSolicitud"]
            repetido = cliente.post(ruta, json=datos)
            assert repetido.status_code == 202 and repetido.json() == pendiente.json()
            conflicto = cliente.post(ruta, json={**datos, "monto": "21.00"})
            assert conflicto.status_code == 409
            cuadre = cliente.post(f"/caja/jornadas/{jornada}/cuadre", json={})
            assert (
                cuadre.status_code == 409
                and cuadre.json()["code"] == "SOLICITUDES_PENDIENTES"
            )
            self_approval = cliente.post(
                f"/aprobaciones/{id_solicitud}/aprobar", json={}
            )
            assert self_approval.status_code == 403, self_approval.text
            with engine.connect() as conn:
                assert tuple(conn.execute(ESTADO_OPERACIONES).one()) == antes
            maximo = cliente.post(
                ruta,
                json={
                    **datos,
                    "monto": "101.00",
                    "registroUnico": uuid4().hex[:12].upper(),
                },
            )
            assert (
                maximo.status_code == 422
                and maximo.json()["code"] == "LIMITE_INSTITUCIONAL_EXCEDIDO"
            )
            simular_sesion(app, supervisor)
            ficha = cliente.get(f"/caja/solicitudes/{id_solicitud}")
            assert (
                ficha.status_code == 200 and ficha.json()["despues"]["monto"] == "20.00"
            )
            aprobado = cliente.post(f"/aprobaciones/{id_solicitud}/aprobar", json={})
            assert aprobado.status_code == 200, aprobado.text
            assert aprobado.json()["estado"] == "Ejecutada"
            hoy = service.ahora_ecuador().date().isoformat()
            consulta = cliente.get(
                "/transacciones",
                params={
                    "desde": hoy,
                    "hasta": hoy,
                    "idCuenta": 2147483647,
                    "estado": "Rechazada",
                    "idCanal": canal,
                },
            )
            assert consulta.status_code == 200, consulta.text
            assert consulta.json()["total"] >= 2
            assert all(
                fila["codigoRespuesta"] == "14"
                and fila["cuentaSolicitada"] == 2147483647
                for fila in consulta.json()["items"]
            )
            simular_sesion(app, cajero)
            ejecucion = cliente.post(ruta, json=datos)
            assert (
                ejecucion.status_code == 200
                and ejecucion.headers["Idempotent-Replay"] == "true"
            )
            with engine.connect() as conn:
                assert (
                    conn.scalar(
                        text("""
                    SELECT COUNT(*) FROM Transacciones.Transaccion
                    WHERE IdSolicitud=:id AND Estado='Completada'
                """),
                        {"id": id_solicitud},
                    )
                    == 1
                )
        with TestClient(app) as cliente:
            nueva = {**datos, "registroUnico": uuid4().hex[:12].upper()}
            espera = cliente.post(ruta, json=nueva)
            assert espera.status_code == 202, espera.text
            id_revalidar = espera.json()["idSolicitud"]
            with engine.begin() as conn:
                conn.execute(
                    text("""
                    UPDATE Parametros.LimiteOperacion SET MontoMaximoOperacion=15
                    WHERE IdLimiteOperacion=:id
                """),
                    {"id": limite},
                )
                antes_revalidacion = tuple(conn.execute(ESTADO_OPERACIONES).one())
            simular_sesion(app, supervisor)
            denegada = cliente.post(f"/aprobaciones/{id_revalidar}/aprobar", json={})
            # E0-08: un rechazo definitivo confirmado sin comprobante cierra la
            # solicitud como Fallida con el codigo real; no queda en recuperacion.
            assert denegada.status_code == 422, denegada.text
            assert denegada.json()["code"] == "LIMITE_INSTITUCIONAL_EXCEDIDO"
            with engine.begin() as conn:
                assert (
                    tuple(conn.execute(ESTADO_OPERACIONES).one()) == antes_revalidacion
                )
                conn.execute(
                    text("""
                    UPDATE Parametros.LimiteOperacion SET MontoMaximoOperacion=100
                    WHERE IdLimiteOperacion=:id
                """),
                    {"id": limite},
                )
            id_denegada = id_revalidar
            with seguridad.connect() as seg:
                assert tuple(
                    seg.execute(
                        text(
                            "SELECT Estado,EnCurso,CodigoError FROM Seguridad.SolicitudAprobacion WHERE IdSolicitud=:id"
                        ),
                        {"id": id_denegada},
                    ).one()
                ) == ("Fallida", False, "LIMITE_INSTITUCIONAL_EXCEDIDO")
            with pytest.raises(HTTPException, match="SOLICITUD_NO_PENDIENTE"):
                cola.ejecutar(
                    id_denegada,
                    org,
                    actores[supervisor.id_usuario],
                    ContextoAuditoria(),
                )
            # Con el limite restituido se solicita de nuevo y se aplica una sola vez.
            simular_sesion(app, cajero)
            otra = cliente.post(
                ruta, json={**datos, "registroUnico": uuid4().hex[:12].upper()}
            )
            assert otra.status_code == 202, otra.text
            id_revalidar = otra.json()["idSolicitud"]
            simular_sesion(app, supervisor)
            aplicada = cliente.post(f"/aprobaciones/{id_revalidar}/aprobar", json={})
            assert aplicada.status_code == 200, aplicada.text
            assert aplicada.json()["estado"] == "Ejecutada"
            barrera = Barrier(2)

            def recuperar():
                barrera.wait(timeout=10)
                return cola.ejecutar(
                    id_revalidar,
                    org,
                    actores[supervisor.id_usuario],
                    ContextoAuditoria(),
                )

            with ThreadPoolExecutor(max_workers=2) as ejecutores:
                uno, dos = [ejecutores.submit(recuperar) for _ in range(2)]
                assert (
                    uno.result(timeout=25)["estado"]
                    == dos.result(timeout=25)["estado"]
                    == "Ejecutada"
                )
            with engine.connect() as conn:
                assert (
                    conn.scalar(
                        text("""
                    SELECT COUNT(*) FROM Transacciones.Transaccion WHERE IdSolicitud=:id
                """),
                        {"id": id_revalidar},
                    )
                    == 1
                )
                assert (
                    conn.scalar(
                        text("""
                    SELECT COUNT(*) FROM Seguridad.AprobacionAplicada
                    WHERE IdSolicitud=:id AND IdOrganizacion=:org
                """),
                        {"id": id_revalidar, "org": org},
                    )
                    == 1
                )
    finally:
        with engine.begin() as conn:
            conn.execute(
                text("DELETE Parametros.LimiteOperacion WHERE IdLimiteOperacion=:id"),
                {"id": limite},
            )
        seguridad.dispose()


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
            jornada = jornada_nueva(conn, 7, Decimal(500))
            denominacion = conn.scalar(
                text("SELECT IdDenominacion FROM Catalogo.Denominacion WHERE Valor=10")
            )
            canal = conn.scalar(
                text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'")
            )

        monkeypatch.setenv("APP_ENV", "development")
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
                with engine.connect() as conn:
                    antes_apertura = tuple(conn.execute(ESTADO_OPERACIONES).one())
                for _ in range(2):
                    rechazo = client.post(ruta, json=bajo)
                    assert rechazo.status_code == 422, rechazo.text
                    assert rechazo.json()["code"] == "MONTO_BAJO_APERTURA"
                with engine.connect() as conn:
                    assert tuple(conn.execute(ESTADO_OPERACIONES).one()) == (
                        antes_apertura[0] + 1,
                        *antes_apertura[1:5],
                        antes_apertura[5] + 1,
                        antes_apertura[6] + 1,
                        antes_apertura[7],
                    )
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
                    restriccion = ejecutar_con_salidas(
                        conn,
                        """
                            SET NOCOUNT ON;
                            INSERT ProductosFinancieros.ProductoRestriccion (
                                IdSubProducto,TipoRestriccion,Monto,Descripcion,
                                VigenciaDesde,Estado,RegistradoPor
                            )
                            SELECT IdSubProducto,'SALDO_MAXIMO',50,'Prueba ficticia AC5',
                                   '20200101','A',7
                            FROM Cuentas.Cuenta WHERE IdCuenta=?;
                            SELECT CONVERT(int,SCOPE_IDENTITY()) AS id;
                        """,
                        (cuenta,),
                    )["id"]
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
                            WHERE t.ClaveIdempotencia=:clave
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
            with caducar_plantillas_qa(engine, "CAJA_DEPOSITO"):
                with engine.connect() as conn:
                    antes_sin_plantilla = tuple(conn.execute(ESTADO_OPERACIONES).one())
                fallo = client.post(ruta, json=cuerpo)
                assert fallo.status_code >= 400, fallo.text
                with engine.connect() as conn:
                    assert tuple(conn.execute(ESTADO_OPERACIONES).one()) == (
                        antes_sin_plantilla
                    )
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
            registro_institucional, clave_cliente = conn.execute(
                text("""
                    SELECT RegistroUnico,ClaveIdempotencia
                    FROM Transacciones.Transaccion WHERE IdTransaccion=:id
                """),
                {"id": transaccion},
            ).one()
            assert clave_cliente == cuerpo["registroUnico"]
            assert len(registro_institucional) == 12
            assert registro_institucional != clave_cliente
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
                # Jornada nueva en cada corrida: antes era persistente y su efectivo
                # dependía de qué retiro concurrente había ganado en corridas previas.
                jornada_segundo = jornada_nueva(conn, 8, Decimal(500))
                for id_jornada in (jornada, jornada_segundo):
                    assert dinero_inicial_consistente(conn, id_jornada), id_jornada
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

            if os.getenv("E7_CAJ11_EXPORTACION_SQL") == "1":
                adaptador = DependenciasRetiro()
                with engine.connect() as conn:
                    presentante = conn.scalar(
                        text("SELECT IdCliente FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                        {"id": cuenta},
                    )
                barrera_retiros = Barrier(2)

                def retirar(cajero: int, id_jornada: int):
                    intento = RetiroVentanilla.model_validate(
                        {
                            "idCuenta": cuenta,
                            "monto": "200.00",
                            "idClientePresentante": presentante,
                            "tipoDocumentoVerificado": DOCUMENTO_LAB,
                            "numeroDocumentoVerificado": IDENTIFICACION_LAB,
                            "registroUnico": uuid4().hex[:12].upper(),
                        }
                    )

                    def ejecutar(conn: Connection):
                        try:
                            comprobante, replay = service.operacion_ventanilla(
                                conn,
                                usuario("CAJERO"),
                                cajero,
                                id_jornada,
                                intento,
                                "127.0.0.1",
                                adaptador,
                                "Retiro",
                            )
                        except HTTPException as error:
                            detalle = error.detail
                            assert isinstance(detalle, dict)
                            return error.status_code, cast(dict[str, str], detalle)[
                                "code"
                            ]
                        return (200 if replay else 201), comprobante.id_transaccion

                    with engine.connect() as conn:
                        barrera_retiros.wait(timeout=10)
                        return ejecutar(conn), ejecutar(conn)

                assert jornada is not None and jornada_segundo is not None
                # Precondición: ambas cajas pueden pagar 200; así el único límite del
                # segundo retiro es el saldo de la cuenta, gane quien gane la carrera.
                with engine.connect() as conn:
                    for id_jornada in (jornada, jornada_segundo):
                        efectivo = service.saldo_esperado(
                            service._totales(conn, id_jornada)
                        )
                        assert efectivo >= Decimal(200), (id_jornada, efectivo)
                with ThreadPoolExecutor(max_workers=2) as ejecutores:
                    retiro_a = ejecutores.submit(retirar, 7, jornada)
                    retiro_b = ejecutores.submit(retirar, 8, jornada_segundo)
                    retiros = sorted(
                        [retiro_a.result(timeout=25), retiro_b.result(timeout=25)]
                    )
                (exito, replay_exito), (rechazo, replay_rechazo) = retiros
                assert exito[0] == 201, retiros
                assert replay_exito == (200, exito[1])
                assert rechazo == replay_rechazo == (422, "FONDOS_INSUFICIENTES")
                comprobante = exito[1]
                with engine.connect() as conn:
                    assert conn.scalar(
                        text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                        {"id": cuenta},
                    ) == Decimal(100)
                    assert conn.execute(
                        text("""
                            SELECT t.Estado,t.CodigoRespuesta
                            FROM Transacciones.Transaccion t
                            WHERE t.IdCuenta=:id AND t.TipoTransaccion='Retiro'
                            ORDER BY t.CodigoRespuesta
                        """),
                        {"id": cuenta},
                    ).all() == [("Completada", "00"), ("Rechazada", "51")]
                    assert conn.execute(
                        text("""
                            SELECT m.TipoMovimiento, m.Monto, caja.Monto,
                                   a.Estado, a.TotalDebito, a.TotalCredito,
                                   p.CodigoPlantilla, t.Codigo
                            FROM Cuentas.MovimientoTransaccion m
                            JOIN Caja.MovimientosCaja caja ON caja.IdTransaccion=m.IdTransaccion
                            JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=caja.IdAsientoContable
                            JOIN Contabilidad.PlantillaAsiento p ON p.IdPlantillaAsiento=a.IdPlantillaAsiento
                            JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento=a.IdTipoAsiento
                            WHERE m.IdTransaccion=:id
                        """),
                        {"id": comprobante},
                    ).one() == (
                        "D",
                        Decimal(200),
                        Decimal(200),
                        "CONTABILIZADO",
                        Decimal(200),
                        Decimal(200),
                        "RET_EFECTIVO_CAJA",
                        "CAJA_RETIRO",
                    )
                for identidad, codigo_esperado in (
                    (None, "PERSONA_NO_AUTORIZADA"),
                    (presentante, "FONDOS_INSUFICIENTES"),
                ):
                    with engine.begin() as conn:
                        conn.execute(
                            text(
                                "UPDATE Cuentas.Cuenta SET SaldoRetenido=80 WHERE IdCuenta=:id"
                            ),
                            {"id": cuenta},
                        )
                    intento = RetiroVentanilla.model_validate(
                        {
                            "idCuenta": cuenta,
                            "idClientePresentante": identidad,
                            "tipoDocumentoVerificado": DOCUMENTO_LAB,
                            "numeroDocumentoVerificado": IDENTIFICACION_LAB,
                            "monto": "40.00",
                            "registroUnico": uuid4().hex[:12].upper(),
                        }
                    )
                    try:
                        with engine.connect() as conn:
                            with pytest.raises(HTTPException) as error_retiro:
                                service.operacion_ventanilla(
                                    conn,
                                    usuario("CAJERO"),
                                    7,
                                    jornada,
                                    intento,
                                    "127.0.0.1",
                                    adaptador,
                                    "Retiro",
                                )
                            detalle = error_retiro.value.detail
                            assert isinstance(detalle, dict)
                            assert (
                                cast(dict[str, str], detalle)["code"] == codigo_esperado
                            )
                            assert conn.execute(
                                text(
                                    "SELECT Saldo,SaldoRetenido FROM Cuentas.Cuenta WHERE IdCuenta=:id"
                                ),
                                {"id": cuenta},
                            ).one() == (Decimal(100), Decimal(80))
                    finally:
                        with engine.begin() as conn:
                            conn.execute(
                                text(
                                    "UPDATE Cuentas.Cuenta SET SaldoRetenido=0 WHERE IdCuenta=:id"
                                ),
                                {"id": cuenta},
                            )

                if os.getenv("E7_LIMITES_EXPORTACION_SQL") == "1":
                    with TestClient(app) as client:
                        ingreso = client.post(
                            ruta,
                            json={
                                **cuerpo,
                                "monto": "900.00",
                                "registroUnico": uuid4().hex[:12].upper(),
                                "desglose": [
                                    {"idDenominacion": denominacion, "cantidad": 90}
                                ],
                            },
                        )
                    assert ingreso.status_code == 201, ingreso.text
                    with engine.begin() as conn:
                        producto, maximo_previo = conn.execute(
                            text("""
                            SELECT p.IdProductoCanalCupo,p.MontoMaxTransaccion
                            FROM ProductosFinancieros.ProductoCanalCupo p WITH(UPDLOCK,HOLDLOCK)
                            JOIN Cuentas.Cuenta c ON c.IdSubProducto=p.IdSubProducto
                            WHERE c.IdCuenta=:cuenta AND p.IdCanal=:canal
                        """),
                            {"cuenta": cuenta, "canal": canal},
                        ).one()
                        conn.execute(
                            text(
                                "UPDATE ProductosFinancieros.ProductoCanalCupo SET MontoMaxTransaccion=800 WHERE IdProductoCanalCupo=:id"
                            ),
                            {"id": producto},
                        )

                        limite = conn.scalar(
                            text("""
                            INSERT Parametros.LimiteOperacion
                              (CodigoTipoTransaccion,IdCanal,IdAgencia,MontoMaximoOperacion,VigenciaDesde)
                            OUTPUT inserted.IdLimiteOperacion
                            VALUES ('Retiro',:canal,'001',1000,'20200101')
                        """),
                            {"canal": canal},
                        )
                        conn.execute(
                            text("""
                            INSERT Canal.CanalCupoClienteCustom
                              (IdCuenta,IdCanal,CupoDiario,CupoMensual,MontoMaxTransaccion,
                               MaxTransaccionesDia,Estado,ModificadoPor)
                            VALUES (:cuenta,:canal,1000,10000,500,10,'A',7)
                        """),
                            {"cuenta": cuenta, "canal": canal},
                        )
                        antes = tuple(conn.execute(ESTADO_OPERACIONES).one())
                    try:
                        intento_limite = RetiroVentanilla.model_validate(
                            {
                                "idCuenta": cuenta,
                                "monto": "600.00",
                                "idClientePresentante": presentante,
                                "tipoDocumentoVerificado": DOCUMENTO_LAB,
                                "numeroDocumentoVerificado": IDENTIFICACION_LAB,
                                "registroUnico": uuid4().hex[:12].upper(),
                            }
                        )
                        with engine.connect() as conn:
                            with pytest.raises(HTTPException) as error_limite:
                                service.operacion_ventanilla(
                                    conn,
                                    usuario("CAJERO"),
                                    7,
                                    jornada,
                                    intento_limite,
                                    "127.0.0.1",
                                    adaptador,
                                    "Retiro",
                                )
                            assert error_limite.value.status_code == 422
                            assert conn.execute(
                                text("""
                                SELECT Estado,CodigoRespuesta
                                FROM Transacciones.Transaccion WHERE ClaveIdempotencia=:clave
                            """),
                                {"clave": intento_limite.registro_unico},
                            ).one() == ("Rechazada", "61")
                            assert tuple(conn.execute(ESTADO_OPERACIONES).one()) == (
                                antes[0] + 1,
                                *antes[1:5],
                                antes[5] + 1,
                                antes[6] + 1,
                                antes[7],
                            )
                    finally:
                        with engine.begin() as conn:
                            conn.execute(
                                text("""
                                DELETE Canal.CanalCupoClienteCustom WHERE IdCuenta=:cuenta AND IdCanal=:canal;
                                DELETE Parametros.LimiteOperacion WHERE IdLimiteOperacion=:limite;
                                UPDATE ProductosFinancieros.ProductoCanalCupo
                                SET MontoMaxTransaccion=:maximo WHERE IdProductoCanalCupo=:producto;
                            """),
                                {
                                    "cuenta": cuenta,
                                    "canal": canal,
                                    "limite": limite,
                                    "maximo": maximo_previo,
                                    "producto": producto,
                                },
                            )
                if os.getenv("E7_COMISIONES_EXPORTACION_SQL") == "1":
                    app = aplicacion(7)
                    semilla = (
                        Path(__file__).resolve().parents[1]
                        / "sql/e7_comisiones_semilla_local.sql"
                    )
                    with engine.begin() as conn:
                        id_comision = conn.scalar(
                            text(semilla.read_text(encoding="ascii")),
                            {"codigo": "E" + uuid4().hex[:9]},
                        )
                    try:
                        get_settings.cache_clear()
                        with engine.begin() as conn:
                            # La bandera la crea 202612021300 (apagada): valor temporal
                            # de agencia, que prevalece sobre el global y se borra al final.
                            id_bandera = conn.scalar(
                                text("""
                                SET NOCOUNT ON;
                                IF NOT EXISTS (SELECT 1 FROM Parametros.Parametro
                                               WHERE Clave='FUNCION_CAJA_RETIRO')
                                    INSERT Parametros.Parametro (Clave,Modulo,Descripcion,TipoDato)
                                    VALUES ('FUNCION_CAJA_RETIRO','Caja','Fixture local E7','Booleano');
                                INSERT Parametros.ParametroValor
                                    (IdParametro,IdAgencia,Valor,VigenciaDesde)
                                OUTPUT inserted.IdParametroValor
                                SELECT IdParametro,'001','true','20200101'
                                FROM Parametros.Parametro WHERE Clave='FUNCION_CAJA_RETIRO';
                            """)
                            )
                        try:
                            with engine.begin() as conn:
                                conn.execute(
                                    text("""
                                    IF NOT EXISTS (SELECT 1 FROM Catalogo.CodigosRespuesta WHERE CodigoRespuesta='14')
                                        INSERT Catalogo.CodigosRespuesta (CodigoRespuesta,Descripcion,Categoria)
                                        VALUES ('14','Cuenta inexistente','RechazoSeguridad');
                                """)
                                )
                                antes_sin_cuenta = tuple(
                                    conn.execute(ESTADO_OPERACIONES).one()
                                )
                            claves_sin_cuenta = []
                            with TestClient(app) as client:
                                for operacion, datos_base in (
                                    ("depositos", cuerpo),
                                    (
                                        "retiros",
                                        {
                                            "monto": "20.00",
                                            "idClientePresentante": presentante,
                                            "tipoDocumentoVerificado": DOCUMENTO_LAB,
                                            "numeroDocumentoVerificado": IDENTIFICACION_LAB,
                                        },
                                    ),
                                ):
                                    clave = uuid4().hex[:12].upper()
                                    claves_sin_cuenta.append(clave)
                                    ruta_sin_cuenta = (
                                        f"/caja/jornadas/{jornada}/{operacion}"
                                    )
                                    intento_sin_cuenta = {
                                        **datos_base,
                                        "registroUnico": clave,
                                        "idCuenta": 2147483647,
                                    }
                                    for _ in range(2):
                                        rechazo_sin_cuenta = client.post(
                                            ruta_sin_cuenta, json=intento_sin_cuenta
                                        )
                                        assert rechazo_sin_cuenta.status_code == 422, (
                                            rechazo_sin_cuenta.text
                                        )
                                        assert (
                                            rechazo_sin_cuenta.json()["code"]
                                            == "CUENTA_NO_ENCONTRADA"
                                        )
                            with engine.connect() as conn:
                                registrados = conn.execute(
                                    text("""
                                    SELECT r.TipoTransaccion,r.CodigoRespuesta
                                    FROM Transacciones.RechazoVentanillaSinCuenta r
                                    WHERE r.ClaveIdempotencia IN (:uno,:dos)
                                    GROUP BY r.TipoTransaccion,r.CodigoRespuesta
                                    ORDER BY r.TipoTransaccion
                                """),
                                    {
                                        "uno": claves_sin_cuenta[0],
                                        "dos": claves_sin_cuenta[1],
                                    },
                                ).all()
                                assert [(fila[0], fila[1]) for fila in registrados] == [
                                    ("Deposito", "14"),
                                    ("Retiro", "14"),
                                ]
                                despues_sin_cuenta = tuple(
                                    conn.execute(ESTADO_OPERACIONES).one()
                                )
                                assert despues_sin_cuenta == (
                                    *antes_sin_cuenta[:6],
                                    antes_sin_cuenta[6] + 2,
                                    antes_sin_cuenta[7],
                                )
                            barrera_comisiones = Barrier(2)

                            def retirar_con_comision(cajero: int, id_jornada: int):
                                datos = {
                                    "idCuenta": cuenta,
                                    "idClientePresentante": presentante,
                                    "tipoDocumentoVerificado": DOCUMENTO_LAB,
                                    "numeroDocumentoVerificado": IDENTIFICACION_LAB,
                                    "monto": "20.00",
                                    "registroUnico": uuid4().hex[:12].upper(),
                                }
                                ruta_retiro = f"/caja/jornadas/{id_jornada}/retiros"
                                with TestClient(aplicacion(cajero)) as cliente:
                                    barrera_comisiones.wait(timeout=10)
                                    respuesta = cliente.post(ruta_retiro, json=datos)
                                    assert respuesta.status_code == 201, respuesta.text
                                    replay = cliente.post(ruta_retiro, json=datos)
                                    assert (
                                        replay.status_code == 200
                                        and replay.json() == respuesta.json()
                                    )
                                return respuesta.json()

                            with ThreadPoolExecutor(max_workers=2) as ejecutores:
                                primero = ejecutores.submit(
                                    retirar_con_comision, 7, jornada
                                )
                                segundo = ejecutores.submit(
                                    retirar_con_comision, 8, jornada_segundo
                                )
                                cobrados = [
                                    primero.result(timeout=25),
                                    segundo.result(timeout=25),
                                ]
                            assert sorted(Decimal(r["comision"]) for r in cobrados) == [
                                Decimal(0),
                                Decimal(2),
                            ]
                            with engine.connect() as conn:
                                detalle = conn.execute(
                                    text("""
                                    SELECT c.MontoAplicado,c.IdExoneracion,c.IdTransaccionCobro,
                                           m.Monto,a.Estado,a.TotalDebito,canal.CodigoCanal,t.IdJornadaCaja
                                    FROM Transacciones.TransaccionComision c
                                    LEFT JOIN Transacciones.Transaccion t ON t.IdTransaccion=c.IdTransaccionCobro
                                    LEFT JOIN Canal.Canal canal ON canal.IdCanal=t.IdCanal
                                    LEFT JOIN Cuentas.MovimientoTransaccion m
                                        ON m.IdTransaccion=c.IdTransaccionCobro
                                    LEFT JOIN Contabilidad.MovimientosContables l
                                        ON l.IdTransaccion=c.IdTransaccionCobro AND l.TipoMovimiento='DEBITO'
                                    LEFT JOIN Contabilidad.AsientoContable a
                                        ON a.IdAsientoContable=l.IdAsientoContable
                                    WHERE c.IdComision=:id ORDER BY c.MontoAplicado
                                """),
                                    {"id": id_comision},
                                ).all()
                            exonerado, pagado = detalle
                            assert exonerado[0] == 0 and exonerado[1] is not None
                            assert exonerado[2:] == (None, None, None, None, None, None)
                            assert (
                                pagado[0] == 2
                                and pagado[1] is None
                                and pagado[2] is not None
                            )
                            assert pagado[3:] == (2, "CONTABILIZADO", 2, "SIS", None)
                            with engine.connect() as conn:
                                saldo_para_retiro = conn.scalar(
                                    text(
                                        "SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"
                                    ),
                                    {"id": cuenta},
                                )
                                assert (
                                    conn.scalar(
                                        text("""
                                    SELECT COUNT(*)
                                    FROM Auditoria.EventoPendiente a
                                    JOIN Transacciones.TransaccionComision c
                                      ON TRY_CONVERT(bigint, JSON_VALUE(a.Contenido,'$.idObjetivo'))
                                         = c.IdTransaccion
                                    WHERE a.CodigoEvento='REGISTRAR_RETIRO' AND c.IdComision=:id
                                """),
                                        {"id": id_comision},
                                    )
                                    == 2
                                )
                            with TestClient(app) as client:
                                fondos = client.post(
                                    f"/caja/jornadas/{jornada}/retiros",
                                    json={
                                        "idCuenta": cuenta,
                                        "idClientePresentante": presentante,
                                        "tipoDocumentoVerificado": DOCUMENTO_LAB,
                                        "numeroDocumentoVerificado": IDENTIFICACION_LAB,
                                        "monto": str(saldo_para_retiro),
                                        "registroUnico": uuid4().hex[:12].upper(),
                                    },
                                )
                            assert fondos.status_code == 422, fondos.text
                            assert fondos.json()["code"] == "FONDOS_INSUFICIENTES"
                            assert Decimal(fondos.json()["montoRequerido"]) == (
                                Decimal(str(saldo_para_retiro)) + 2
                            )
                            with engine.begin() as conn:
                                conn.execute(
                                    text("""
                                    UPDATE Contabilidad.PlantillaAsiento SET Estado=0
                                    WHERE CodigoPlantilla='CUENTAS_COMISION'
                                """)
                                )
                                antes_cobro = tuple(
                                    conn.execute(ESTADO_OPERACIONES).one()
                                )
                            try:
                                with TestClient(app) as client:
                                    fallo_cobro = client.post(
                                        f"/caja/jornadas/{jornada}/retiros",
                                        json={
                                            "idCuenta": cuenta,
                                            "idClientePresentante": presentante,
                                            "tipoDocumentoVerificado": DOCUMENTO_LAB,
                                            "numeroDocumentoVerificado": IDENTIFICACION_LAB,
                                            "monto": "20.00",
                                            "registroUnico": uuid4().hex[:12].upper(),
                                        },
                                    )
                                assert fallo_cobro.status_code == 409, fallo_cobro.text
                                assert (
                                    fallo_cobro.json()["code"]
                                    == "PLANTILLA_NO_DEFINIDA"
                                )
                                with engine.connect() as conn:
                                    assert (
                                        tuple(conn.execute(ESTADO_OPERACIONES).one())
                                        == antes_cobro
                                    )
                            finally:
                                with engine.begin() as conn:
                                    conn.execute(
                                        text("""
                                        UPDATE Contabilidad.PlantillaAsiento SET Estado=1
                                        WHERE CodigoPlantilla='CUENTAS_COMISION'
                                    """)
                                    )
                            with engine.begin() as conn:
                                cajero_prueba = int(uuid4().hex[:7], 16) + 100
                                caja_prueba = conn.scalar(
                                    text("""
                                    INSERT Caja.CajaFisica (IdAgencia,CodigoCaja)
                                    OUTPUT inserted.IdCajaFisica VALUES ('001',:codigo)
                                """),
                                    {"codigo": f"E7J-{uuid4().hex[:9]}"},
                                )
                                jornadas_tempranas = conn.execute(
                                    text("""
                                    INSERT Caja.JornadasCaja (IdUsuario,IdCajaFisica,IdAgencia,DineroInicial,Estado)
                                    OUTPUT inserted.IdJornadaCaja,inserted.Estado
                                    VALUES (:cajero,:caja,'001',0,'ABIERTA'),(:cajero,:caja,'001',0,'CANCELADA')
                                """),
                                    {"caja": caja_prueba, "cajero": cajero_prueba},
                                ).all()
                                antes_jornadas = tuple(
                                    conn.execute(ESTADO_OPERACIONES).one()
                                )
                            with TestClient(aplicacion(cajero_prueba)) as cliente:
                                for (
                                    jornada_temprana,
                                    estado_jornada,
                                ) in jornadas_tempranas:
                                    intento_temprano = {
                                        "idCuenta": cuenta,
                                        "idClientePresentante": presentante,
                                        "tipoDocumentoVerificado": DOCUMENTO_LAB,
                                        "numeroDocumentoVerificado": IDENTIFICACION_LAB,
                                        "monto": "20.00",
                                        "registroUnico": uuid4().hex[:12].upper(),
                                    }
                                    for _ in range(2):
                                        rechazo_jornada = cliente.post(
                                            f"/caja/jornadas/{jornada_temprana}/retiros",
                                            json=intento_temprano,
                                        )
                                        assert rechazo_jornada.status_code == 409, (
                                            rechazo_jornada.text
                                        )
                                        codigo_temprano = (
                                            "DOTACION_INICIAL_PENDIENTE"
                                            if estado_jornada == "ABIERTA"
                                            else "JORNADA_NO_ABIERTA"
                                        )
                                        assert (
                                            rechazo_jornada.json()["code"]
                                            == codigo_temprano
                                        )
                            with engine.connect() as conn:
                                assert tuple(
                                    conn.execute(ESTADO_OPERACIONES).one()
                                ) == (
                                    antes_jornadas[0] + 2,
                                    *antes_jornadas[1:5],
                                    antes_jornadas[5] + 2,
                                    antes_jornadas[6] + 2,
                                    antes_jornadas[7],
                                )
                            if os.getenv("E7_APROBACIONES_EXPORTACION_SQL") == "1":
                                comprobar_aprobacion_real(
                                    app,
                                    engine,
                                    monkeypatch,
                                    int(jornada),
                                    int(canal),
                                    int(cuenta),
                                    int(presentante),
                                )
                        finally:
                            with engine.begin() as conn:
                                conn.execute(
                                    text("""
                                    DELETE Parametros.ParametroValor WHERE IdParametroValor=:id;
                                """),
                                    {"id": id_bandera},
                                )
                    finally:
                        with engine.begin() as conn:
                            # Comision y asociacion: una asociacion activa seguiria cobrando.
                            conn.execute(
                                text("""
                                UPDATE Transacciones.ComisionTipoTransaccion SET Estado='I'
                                WHERE IdComision=:id;
                                UPDATE Transacciones.Comisiones SET Estado='I'
                                WHERE IdComision=:id;
                            """),
                                {"id": id_comision},
                            )
    finally:
        get_settings.cache_clear()
        engine.dispose()
