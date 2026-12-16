"""Ensayo de rollback del productor sobre la proyección ficticia local."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, time
from decimal import Decimal
from importlib import import_module
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pyodbc
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text

from app.core.database.db import cooperativa
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones import router as cola_api
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo, Registro
from app.modules.aprobaciones.servicio import Servicio
from app.modules.caja import aprobacion_monetaria, transferencias
from app.modules.caja.router import router
from app.modules.caja.schemas import TransferenciaVentanilla
from app.modules.caja.service import fecha_contable
from app.modules.caja.transferencias import ENVIO, AdaptadorTransferencia
from app.modules.contabilidad.asientos import ErrorContable
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.cuentas.router import router as cuentas_router
from app.modules.parametros.repository import operaciones_previas
from app.modules.transacciones import contabilidad_ventanilla, nucleo, repository
from app.modules.transacciones.contabilidad_ventanilla import (
    DependenciasRetiro,
    dependencias_retiro,
)
from app.modules.transacciones.dependencias import DependenciasNoConfiguradas
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
    reservar_comprobante_ventanilla,
)
from tests.copias_sql import conexion_migracion, copia_desechable, ejecutar_lote
from tests.copias_sql import motor as motor_local
from tests.e7_jornadas import jornada_nueva
from tests.sesion import simular_sesion, usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("E711_SQL_LOCAL") != "1",
    reason="Requiere la proyección ficticia local E7",
)


def test_configuracion_vent_usa_prefijo_existente_y_rechaza_deriva():
    script = (
        Path(__file__).resolve().parents[2] / "scripts/sql/e7/configurar_e711_vent.sql"
    ).read_text(encoding="utf-8")
    base = f"E711_Config_{uuid4().hex}"
    odbc = "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;Trusted_Connection=yes;TrustServerCertificate=yes;"
    with closing(pyodbc.connect(odbc + "DATABASE=master", autocommit=True)) as admin:
        admin.execute(f"CREATE DATABASE [{base}]")
        try:
            with closing(
                pyodbc.connect(odbc + f"DATABASE={base}", autocommit=True)
            ) as conn:
                for schema in ("Canal", "Transacciones", "Contabilidad"):
                    conn.execute(f"CREATE SCHEMA {schema}")
                conn.execute("""
                    CREATE TABLE Canal.Canal (IdCanal int, CodigoCanal varchar(12), Estado char(1), RequiereJornadaCaja bit);
                    CREATE TABLE Transacciones.TipoTransaccion (CodigoTipo varchar(40), Naturaleza char(1), Estado char(1), AfectaSaldo bit);
                    CREATE TABLE Transacciones.TipoTransaccionCanal (
                        CodigoTipo varchar(40), IdCanal int, Permitido bit, CodigoProcesamiento varchar(6),
                        CodigoTipoAsiento varchar(40), CodigoMovimientoCaja varchar(40), PrefijoComprobante varchar(3),
                        PRIMARY KEY (IdCanal, CodigoTipo)
                    );
                    CREATE TABLE Contabilidad.PlantillaAsiento (CodigoPlantilla varchar(40), Estado bit);
                    INSERT Canal.Canal VALUES (1,'VENT','A',1);
                    INSERT Transacciones.TipoTransaccion VALUES
                        ('Transferencia_Enviada','D','A',1),('Transferencia_Recibida','C','A',1);
                    INSERT Transacciones.TipoTransaccionCanal VALUES
                        ('Deposito',1,1,'210000','CAJA_DEPOSITO','DEPOSITO','VEN'),
                        ('Retiro',1,1,'010000','CAJA_RETIRO','RETIRO','VEN');
                    INSERT Contabilidad.PlantillaAsiento VALUES ('CUENTAS_TRANSFERENCIA_INTERNA',1);
                """)
                conn.execute(
                    "EXEC sys.sp_set_session_context N'migration_database', ?", base
                )
                with pytest.raises(pyodbc.Error, match="57902"):
                    conn.execute(script)
                conn.execute(
                    "EXEC sys.sp_set_session_context N'e711_procesamiento_envio', '000111'"
                )
                conn.execute(
                    "EXEC sys.sp_set_session_context N'e711_procesamiento_recepcion', '000222'"
                )
                for _ in range(2):
                    cursor = conn.execute(script)
                    while cursor.nextset():
                        pass
                assert [
                    tuple(row)
                    for row in conn.execute("""
                    SELECT CodigoProcesamiento,PrefijoComprobante,Permitido,CodigoMovimientoCaja
                    FROM Transacciones.TipoTransaccionCanal WHERE CodigoTipo LIKE 'Transferencia%'
                    ORDER BY CodigoProcesamiento
                """)
                ] == [("000111", "VEN", False, None), ("000222", "VEN", False, None)]
                conn.execute(
                    "EXEC sys.sp_set_session_context N'e711_procesamiento_recepcion', '000333'"
                )
                with pytest.raises(pyodbc.Error, match="57902"):
                    conn.execute(script)
                assert conn.execute("SELECT @@TRANCOUNT").fetchval() == 0
        finally:
            admin.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{base}]")


def _preparar(conn, clave, fallo_contable):
    migracion = (
        Path(__file__).resolve().parents[2]
        / "migrations/cooperativa/202612031640_e711_cupo_recepcion.up.sql"
    )
    conn.exec_driver_sql(
        "DECLARE @base sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_database', @base"
    )
    conn.exec_driver_sql(migracion.read_text(encoding="utf-8"))
    conn.exec_driver_sql(migracion.read_text(encoding="utf-8"))
    assert (
        "t.IdCuentaDestino = @IdCuenta"
        in conn.exec_driver_sql(
            "SELECT OBJECT_DEFINITION(OBJECT_ID(N'Transacciones.usp_AutorizarOperacion'))"
        ).scalar_one()
    )
    conn.execute(
        text("""
            IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo=:tipo)
                INSERT Transacciones.TipoTransaccion
                    (CodigoTipo,Nombre,Naturaleza,AfectaSaldo,Estado)
                VALUES (:tipo,'Transferencia SQL ficticia','D',1,'A');
        """),
        {"tipo": ENVIO},
    )
    if not fallo_contable:
        conn.exec_driver_sql("""
            SET NOCOUNT ON;
            IF NOT EXISTS (SELECT 1 FROM Contabilidad.TiposAsiento WHERE Codigo='CUENTAS_TRANSFERENCIA')
                INSERT Contabilidad.TiposAsiento(Codigo,Nombre,Descripcion,EsManual,Estado)
                VALUES ('CUENTAS_TRANSFERENCIA','Transferencia ficticia','Ensayo local',0,'A');
            IF NOT EXISTS (SELECT 1 FROM Contabilidad.ConceptoContable WHERE CodigoConcepto='CUENTAS_TRANSFERENCIA')
                INSERT Contabilidad.ConceptoContable(CodigoConcepto,ConceptoDetalle,Estado)
                VALUES ('CUENTAS_TRANSFERENCIA','Transferencia ficticia','Activo');
            IF NOT EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='CUENTAS_TRANSFERENCIA_INTERNA')
            BEGIN
                INSERT Contabilidad.PlantillaAsiento
                    (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
                SELECT 'CUENTAS_TRANSFERENCIA_INTERNA',c.IdConceptoContable,'TRANSACCIONES',
                    t.IdTipoAsiento,'Transferencia ficticia',1,1,'20000101'
                FROM Contabilidad.ConceptoContable c CROSS JOIN Contabilidad.TiposAsiento t
                WHERE c.CodigoConcepto='CUENTAS_TRANSFERENCIA' AND t.Codigo='CUENTAS_TRANSFERENCIA';
                DECLARE @id int=SCOPE_IDENTITY();
                INSERT Contabilidad.PlantillaAsientoDetalle
                    (IdPlantillaAsiento,Orden,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol)
                VALUES (@id,1,'DEBITO','PRINCIPAL','PRODUCTO','CAPITAL'),
                       (@id,2,'CREDITO','PRINCIPAL','CONTRAPRODUCTO','CAPITAL');
            END;
        """)
    cuentas = [
        conn.execute(
            text("""
            INSERT Cuentas.Cuenta
                (NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,Estado,CreadoPor,Saldo)
            OUTPUT INSERTED.IdCuenta
            SELECT :numero,IdCliente,IdAgencia,IdProducto,IdSubProducto,'Activa',CreadoPor,100
            FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA';
        """),
            {"numero": f"{clave}{n}"},
        ).scalar_one()
        for n in (1, 2)
    ]
    return cuentas


@pytest.mark.parametrize("fallo_contable", [False, True], ids=["asiento", "rollback"])
def test_transferencia_con_dos_movimientos_y_ac01(monkeypatch, fallo_contable):
    motor = create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
            "DATABASE=CooperativaDB_E7_Actual_Lab;Trusted_Connection=yes;"
            "Encrypt=yes;TrustServerCertificate=yes;"
        ),
    )
    clave = uuid4().hex[:12].upper()
    try:
        with (
            pytest.raises(
                HTTPException,
                match="CONTABILIZACION_TRANSFERENCIA_RECHAZADA"
                if fallo_contable
                else "ENSAYO_REVERTIDO",
            ),
            motor.begin() as conn,
        ):
            assert (
                conn.exec_driver_sql("SELECT DB_NAME()").scalar_one()
                == "CooperativaDB_E7_Actual_Lab"
            )
            cuentas = _preparar(conn, clave, fallo_contable)
            origen, destino = cuentas
            dia = conn.execute(
                text("""
                    SELECT MAX(f.Fecha) FROM Contabilidad.FechaContable AS f
                    JOIN Contabilidad.PeriodoContable AS p
                      ON p.Anio=YEAR(f.Fecha) AND p.Mes=MONTH(f.Fecha)
                    WHERE f.EsDiaContable=1 AND p.Estado='ABIERTO'
                      AND NOT EXISTS (SELECT 1 FROM Contabilidad.CierreDiario AS c
                                      WHERE c.IdFechaContable=f.IdFechaContable)
                """)
            ).scalar_one()
            assert dia is not None, "El laboratorio necesita un día contable abierto"
            ahora = datetime.combine(dia, time(10))
            jornada = jornada_nueva(conn, 7, Decimal(500))
            fecha = fecha_contable(conn, ahora)
            canal = conn.exec_driver_sql(
                "SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'"
            ).scalar_one()
            assert bloquear_numeracion(conn)
            numero = numerar_transaccion(
                conn,
                ahora,
                "VEN",
                "210000",
                reservar_comprobante_ventanilla(conn, "001", canal),
            )
            datos = TransferenciaVentanilla.model_validate(
                {
                    "idCuenta": origen,
                    "numeroCuentaDestino": f"{clave}2",
                    "idClientePresentante": 9,
                    "monto": "80.00",
                    "registroUnico": clave,
                }
            )
            adaptador = AdaptadorTransferencia(
                DependenciasNoConfiguradas(),
                usuario_con_roles("CAJERO"),
                7,
                jornada,
                datos,
                b"",
                "",
            )
            adaptador.agencia, adaptador.destino, adaptador.fecha_hora = (
                "001",
                destino,
                ahora,
            )

            def registrar():
                tx = repository.insertar_transaccion(
                    conn,
                    {
                        "numero_comprobante": numero.numero_comprobante,
                        "secuencial": numero.secuencial,
                        "registro_unico": clave,
                        "numero_autorizacion": None,
                        "codigo_procesamiento": numero.codigo_procesamiento,
                        "stan": numero.stan,
                        "rrn": numero.rrn,
                        "mti": "0200",
                        "tipo_operacion": "Normal",
                        "tipo_transaccion": ENVIO,
                        "id_cuenta": origen,
                        "id_cuenta_destino": destino,
                        "id_canal": canal,
                        "id_agencia": "001",
                        "id_jornada": jornada,
                        "id_relacionada": None,
                        "monto": Decimal(80),
                        "codigo_pais": "ECU",
                        "codigo_respuesta": "00",
                        "ip": "127.0.0.1",
                        "estado": "Completada",
                        "creado_por": 7,
                        "id_fecha_contable": fecha,
                        "fecha_hora": ahora,
                    },
                )
                return tx, fecha

            generar = transferencias.generar_asiento

            def comprobar_contable(conexion, asiento):
                assert conexion.execute(
                    text("""
                    SELECT TipoMovimiento,SaldoPosterior FROM Cuentas.MovimientoTransaccion
                    WHERE IdTransaccion=:id ORDER BY IdCuenta
                """),
                    {"id": asiento.id_transaccion},
                ).all() == [
                    ("D", Decimal(20)),
                    ("C", Decimal(180)),
                ]
                if fallo_contable:
                    raise ErrorContable("Fallo SQL local controlado")
                id_asiento = generar(conexion, asiento)
                assert conexion.execute(
                    text("""
                        SELECT Estado,TotalDebito,TotalCredito
                        FROM Contabilidad.AsientoContable WHERE IdAsientoContable=:id
                    """),
                    {"id": id_asiento},
                ).one() == ("CONTABILIZADO", Decimal(80), Decimal(80))
                return id_asiento

            monkeypatch.setattr(transferencias, "generar_asiento", comprobar_contable)
            nucleo.registrar_operacion(
                conn,
                ENVIO,
                canal,
                origen,
                Decimal(80),
                nucleo.ContextoRegistro(
                    deps=None,
                    agencia="001",
                    naturaleza="D",
                    cobros=[],
                    comision=Decimal(0),
                    registrar=registrar,
                    registrar_efectivo=lambda *_: None,
                    finalizar=lambda _: None,
                    contabilizar=lambda info: adaptador.contabilizar(conn, info),
                ),
            )
            raise HTTPException(409, "ENSAYO_REVERTIDO")
        with motor.connect() as conn:
            assert (
                conn.execute(
                    text(
                        "SELECT COUNT(*) FROM Transacciones.Transaccion WHERE RegistroUnico=:clave"
                    ),
                    {"clave": clave},
                ).scalar_one()
                == 0
            )
    finally:
        motor.dispose()


@pytest.fixture
def cooperativa_http():
    origen = os.getenv("E711_HTTP_BASE", "CooperativaDB_E7_Actual_Lab")
    with contextmanager(copia_desechable)(origen, "CooperativaDB_E711_Lab") as base:
        migracion = (
            Path(__file__).resolve().parents[2]
            / "migrations/cooperativa"
            / "202612161000_e705_exoneracion_codigo_prioridad.up.sql"
        )
        with closing(conexion_migracion(base)) as conn:
            ejecutar_lote(conn, migracion.read_text(encoding="utf-8"))
            reversos = migracion.with_name(
                "202612031610_e708_reverso_ventanilla.up.sql"
            )
            ejecutar_lote(conn, reversos.read_text(encoding="utf-8"))
            clasificacion_d9 = migracion.with_name(
                "202612171300_d9_tipo_cuenta_aportacion.up.sql"
            )
            ejecutar_lote(conn, clasificacion_d9.read_text(encoding="utf-8"))
        yield base


@pytest.fixture
def seguridad_http():
    yield from copia_desechable("SeguridadDB_E7_Actual_Lab", "SeguridadDB_E711_Lab")


@pytest.mark.skipif(
    os.getenv("E711_HTTP_SQL_LOCAL") != "1", reason="Requiere la copia local desechable"
)
@pytest.mark.parametrize("segunda", [False, True], ids=["directa", "dos_personas"])
def test_dos_solicitudes_http_concurrentes_comparten_una_transferencia(
    monkeypatch, segunda, cooperativa_http, seguridad_http
):
    motor = motor_local(cooperativa_http)
    fallos = []
    event.listen(
        motor, "handle_error", lambda ctx: fallos.append(str(ctx.original_exception))
    )
    clave = uuid4().hex[:12].upper()
    limite = None
    seguridad = motor_local(seguridad_http) if segunda else None
    cola: Servicio | None = None
    cajero: Actor | None = None
    supervisor: Actor | None = None
    try:
        with motor.begin() as conn:
            assert (
                conn.exec_driver_sql("SELECT DB_NAME()").scalar_one()
                == cooperativa_http
            )
            origen, destino = _preparar(conn, clave, False)
            _cuenta_en_sucursal(conn, origen)
            canal = conn.exec_driver_sql(
                "SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'"
            ).scalar_one()
            conn.exec_driver_sql("""
                IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion
                               WHERE CodigoTipo='Transferencia_Recibida')
                    INSERT Transacciones.TipoTransaccion
                        (CodigoTipo,Nombre,Naturaleza,AfectaSaldo,Estado)
                    VALUES ('Transferencia_Recibida','Recepción SQL ficticia','C',1,'A');
                INSERT Transacciones.TipoTransaccionCanal
                    (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,PrefijoComprobante)
                SELECT t.Tipo,c.IdCanal,1,t.Procesamiento,'CUENTAS_TRANSFERENCIA','VEN'
                FROM (VALUES ('Transferencia_Enviada','400000'),('Transferencia_Recibida','400001')) t(Tipo,Procesamiento)
                CROSS JOIN Canal.Canal c
                WHERE c.CodigoCanal='VENT' AND NOT EXISTS (
                    SELECT 1 FROM Transacciones.TipoTransaccionCanal cfg
                    WHERE cfg.IdCanal=c.IdCanal AND cfg.CodigoTipo=t.Tipo
                );
            """)
            _habilitar_transferencia(conn)
            if segunda:
                limite = conn.execute(
                    text("""
                    INSERT Parametros.LimiteOperacion
                        (CodigoTipoTransaccion,IdCanal,IdAgencia,MontoRequiereAprobacion,VigenciaDesde)
                    OUTPUT INSERTED.IdLimiteOperacion
                    VALUES ('Transferencia_Recibida',:canal,'001',10,'20200101');
                """),
                    {"canal": canal},
                ).scalar_one()
            semilla = (
                Path(__file__).resolve().parents[1]
                / "sql/e7_comisiones_semilla_local.sql"
            ).read_text(encoding="ascii")
            semilla = (
                semilla.split("INSERT Transacciones.ExoneracionComision", 1)[0]
                .replace("CooperativaDB_E7_Actual_Lab", cooperativa_http)
                .replace(
                    "CONVERT(date,SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time')",
                    "(SELECT MIN(Fecha) FROM Contabilidad.FechaContable WHERE EsDiaContable=1)",
                )
                .replace(
                    "VALUES ('Retiro',@canal,@comision",
                    "VALUES ('Transferencia_Recibida',@canal,@comision",
                )
            )
            codigo_comision = "E711QAREC"
            if (
                conn.scalar(
                    text("""
                SELECT 1 FROM Transacciones.Comisiones WHERE CodigoComision=:codigo
            """),
                    {"codigo": codigo_comision},
                )
                is None
            ):
                conn.execute(text(semilla), {"codigo": codigo_comision})
            jornada = jornada_nueva(conn, 7, Decimal(500))
            dia = conn.execute(
                text("""
                    SELECT MIN(f.Fecha) FROM Contabilidad.FechaContable AS f
                    JOIN Contabilidad.PeriodoContable AS p
                      ON p.Anio=YEAR(f.Fecha) AND p.Mes=MONTH(f.Fecha)
                    WHERE f.EsDiaContable=1 AND p.Estado='ABIERTO'
                      AND NOT EXISTS (SELECT 1 FROM Contabilidad.CierreDiario AS c
                                      WHERE c.IdFechaContable=f.IdFechaContable)
                """),
            ).scalar_one()
            assert dia is not None, "El laboratorio necesita un día contable abierto"
            instante = datetime.combine(dia, time(10))
            conn.execute(
                text(
                    "UPDATE Caja.JornadasCaja SET FechaHoraApertura=:inicio WHERE IdJornadaCaja=:jornada"
                ),
                {"inicio": instante, "jornada": jornada},
            )
            monkeypatch.setattr(nucleo, "reloj", lambda _: instante)
            titular, tipo_documento, documento = conn.execute(
                text("""
                    SELECT cli.IdCliente,cli.TipoDocumento,cli.Identificacion
                    FROM Cuentas.Cuenta c JOIN Clientes.Cliente cli ON cli.IdCliente=c.IdCliente
                    WHERE c.IdCuenta=:origen
                """),
                {"origen": origen},
            ).one()

        app = FastAPI()
        app.include_router(router)
        usuario = replace(usuario_con_roles("CAJERO"), id_interno=7)

        def conexion():
            with motor.connect() as conn:
                yield conn

        app.dependency_overrides[cooperativa] = conexion
        deps = DependenciasRetiro()
        app.dependency_overrides[dependencias_retiro] = lambda: deps
        if segunda and seguridad is not None:
            org = f"e711-aprobacion-{clave}"
            usuario = replace(
                usuario, id_organizacion=org, id_usuario="user_e711_cajero"
            )
            cajero = Actor(
                usuario.id_usuario,
                org,
                None,
                7,
                ("CAJERO",),
                frozenset(usuario.permisos),
                ("001",),
            )
            supervisor = Actor(
                "user_e711_supervisor",
                org,
                None,
                9,
                ("SUPERVISOR",),
                frozenset({"caja:aprobar-monetaria"}),
                ("001",),
            )
            personas = {a.sujeto: a for a in (cajero, supervisor)}

            def vigente(sujeto, organizacion):
                assert organizacion == org
                return personas[sujeto]

            monkeypatch.setattr(identidad, "vigente", vigente)
            monkeypatch.setattr(
                contabilidad_ventanilla, "dependencias_retiro", lambda _: deps
            )
            registro = Registro()
            registro.agregar(aprobacion_monetaria.OPERACION)
            cola = Servicio(seguridad, motor, registro, vigente)
            monkeypatch.setattr(cola_api, "servicio", lambda: cola)
        simular_sesion(app, usuario)
        ruta = f"/caja/jornadas/{jornada}/transferencias"
        cuerpo = {
            "idCuenta": origen,
            "idClientePresentante": titular,
            "numeroCuentaDestino": f"{clave}2",
            "monto": "80.00",
            "registroUnico": clave,
            "tipoDocumentoVerificado": tipo_documento.strip(),
            "numeroDocumentoVerificado": documento.strip(),
        }
        barrera = Barrier(2)

        def enviar(_):
            barrera.wait(timeout=10)
            return TestClient(app).post(ruta, json=cuerpo)

        with ThreadPoolExecutor(max_workers=2) as pool:
            respuestas = list(pool.map(enviar, (1, 2)))
        assert not fallos, "\n".join(fallos)
        assert sorted(r.status_code for r in respuestas) == (
            [202, 202] if segunda else [200, 201]
        ), ([r.text for r in respuestas], fallos)
        assert respuestas[0].json() == respuestas[1].json()
        if segunda:
            assert cola is not None and cajero is not None and supervisor is not None
            solicitud = respuestas[0].json()["idSolicitud"]
            conflicto = TestClient(app).post(
                ruta, json=cuerpo | {"numeroCuentaDestino": f"{clave}1"}
            )
            assert conflicto.status_code == 409
            assert conflicto.json()["code"] == "REGISTRO_UNICO_REUTILIZADO"
            with motor.connect() as conn:
                assert conn.execute(
                    text("""
                    SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta IN (:a,:b)
                    ORDER BY IdCuenta
                """),
                    {"a": origen, "b": destino},
                ).scalars().all() == [Decimal(100), Decimal(100)]
            with pytest.raises(HTTPException, match="APROBADOR_ES_SOLICITANTE"):
                cola.aprobar(cajero, solicitud, None, ContextoAuditoria())
            assert (
                cola.aprobar(supervisor, solicitud, None, ContextoAuditoria())["estado"]
                == "Ejecutada"
            )
            respuestas = [TestClient(app).post(ruta, json=cuerpo)]
            assert respuestas[0].status_code == 200
        assert Decimal(respuestas[0].json()["comision"]) == 0
        id_transferencia = respuestas[0].json()["idTransaccion"]
        assert (
            TestClient(app).post(ruta, json=cuerpo | {"monto": "79.00"}).status_code
            == 409
        )
        with motor.connect() as conn:
            assert (
                conn.execute(
                    text("""
                    SELECT COUNT(*) FROM Auditoria.EventoPendiente
                    WHERE CodigoEvento='CAJ_TRANSFERENCIA'
                      AND JSON_VALUE(Contenido,'$.idObjetivo')=:id
                """),
                    {"id": str(id_transferencia)},
                ).scalar_one()
                == 1
            )
            assert (
                operaciones_previas(
                    conn, destino, transferencias.RECEPCION, canal, instante
                )
                == 1
            )
            assert (
                operaciones_previas(
                    conn, origen, transferencias.RECEPCION, canal, instante
                )
                == 0
            )
            assert conn.execute(
                text("""
                SELECT IdAgencia FROM Cuentas.Cuenta WHERE IdCuenta IN (:a,:b)
                ORDER BY IdCuenta
            """),
                {"a": origen, "b": destino},
            ).scalars().all() == ["002", "001"]
            assert (
                conn.scalar(
                    text("""
                SELECT IdAgencia FROM Transacciones.Transaccion WHERE IdTransaccion=:id
            """),
                    {"id": id_transferencia},
                )
                == "001"
            )
            assert conn.execute(
                text("""
                SELECT IdCuenta,Saldo FROM Cuentas.Cuenta WHERE IdCuenta IN (:a,:b) ORDER BY IdCuenta
            """),
                {"a": origen, "b": destino},
            ).all() == [
                (origen, Decimal(20)),
                (destino, Decimal(178)),
            ]
            assert (
                conn.execute(
                    text("""
                SELECT COUNT(*) FROM Contabilidad.AsientoContable WHERE IdTransaccion=:id
            """),
                    {"id": id_transferencia},
                ).scalar_one()
                == 1
            )
            assert (
                conn.execute(
                    text("""
                SELECT COUNT(*) FROM Caja.MovimientosCaja WHERE IdTransaccion=:id
            """),
                    {"id": id_transferencia},
                ).scalar_one()
                == 0
            )
            assert conn.execute(
                text("""
                SELECT t.IdCuenta,c.MontoAplicado
                FROM Transacciones.TransaccionComision c
                JOIN Transacciones.Transaccion t ON t.IdTransaccion=c.IdTransaccionCobro
                WHERE c.IdTransaccion=:id
            """),
                {"id": id_transferencia},
            ).one() == (destino, Decimal(2))
        if os.getenv("E711_REVERSO_SQL_LOCAL") == "1":
            reversos = import_module("app.modules.transacciones.reversos")
            contabilidad = import_module("app.modules.contabilidad.service")
            monkeypatch.setattr(reversos, "ahora_ecuador", lambda: instante)
            monkeypatch.setattr(contabilidad, "ahora_ecuador", lambda: instante)
            permiso_vent = text("""
                UPDATE Transacciones.TipoTransaccionCanal SET Permitido=:permitido
                WHERE IdCanal=:canal
                  AND CodigoTipo IN ('Transferencia_Enviada','Transferencia_Recibida')
            """)
            with motor.begin() as conn:
                conn.execute(permiso_vent, {"permitido": 0, "canal": canal})
                conn.exec_driver_sql("""
                    INSERT Parametros.ParametroValor
                        (IdParametro,IdAgencia,Valor,VigenciaDesde,CreadoPor)
                    SELECT IdParametro,'001','true','20261201','user_e711_qa'
                    FROM Parametros.Parametro WHERE Clave='FUNCION_TRANSACCION_REVERSO';
                """)
            try:
                _reversar_integrado(
                    monkeypatch,
                    motor,
                    seguridad_http,
                    id_transferencia,
                    origen,
                    destino,
                )
            finally:
                with motor.begin() as conn:
                    conn.execute(permiso_vent, {"permitido": 1, "canal": canal})
            if not segunda:
                _rechazar_tarifa_compartida(
                    motor, app, ruta, cuerpo, canal, origen, destino
                )
    finally:
        if limite is not None:
            with motor.begin() as conn:
                conn.execute(
                    text(
                        "DELETE Parametros.LimiteOperacion WHERE IdLimiteOperacion=:id"
                    ),
                    {"id": limite},
                )
        if seguridad is not None:
            seguridad.dispose()
        motor.dispose()


def _habilitar_transferencia(conn) -> None:
    """D10: bandera sensible de la migración y encendida solo en la agencia 001."""
    conn.exec_driver_sql(
        (
            Path(__file__).resolve().parents[2]
            / "migrations/cooperativa/202612121410_d10_funcion_caja_transferencia.up.sql"
        ).read_text(encoding="utf-8")
    )
    conn.exec_driver_sql("""
        INSERT Parametros.ParametroValor (IdParametro, IdAgencia, Valor, VigenciaDesde, CreadoPor)
        SELECT p.IdParametro, '001', 'true', '20260101', 'user_qa_e711'
        FROM Parametros.Parametro p
        WHERE p.Clave = 'FUNCION_CAJA_TRANSFERENCIA'
          AND NOT EXISTS (SELECT 1 FROM Parametros.ParametroValor v
                          WHERE v.IdParametro = p.IdParametro AND v.IdAgencia = '001'
                            AND v.Estado = 'A' AND v.Valor = 'true');
    """)


def _rechazar_tarifa_compartida(motor, app, ruta, cuerpo, canal, origen, destino):
    clave = uuid4().hex[:12].upper()
    with motor.begin() as conn:
        enlace = conn.execute(
            text("""
            INSERT Transacciones.ComisionTipoTransaccion
                (CodigoTipoTransaccion,IdCanal,IdComision,VigenciaDesde,Estado,RegistradoPor)
            OUTPUT INSERTED.IdComisionTipoTransaccion
            SELECT 'Transferencia_Enviada',:canal,IdComision,'20200101','A',7
            FROM Transacciones.Comisiones WHERE CodigoComision='E711QAREC'
        """),
            {"canal": canal},
        ).scalar_one()
    try:
        respuesta = TestClient(app).post(ruta, json=cuerpo | {"registroUnico": clave})
        assert respuesta.status_code == 409, respuesta.text
        assert respuesta.json()["code"] == "COMISION_TRANSFERENCIA_AMBIGUA"
        with motor.connect() as conn:
            assert conn.execute(
                text("""
                SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta IN (:a,:b) ORDER BY IdCuenta
            """),
                {"a": origen, "b": destino},
            ).scalars().all() == [Decimal(100), Decimal(100)]
            assert (
                conn.scalar(
                    text(
                        "SELECT COUNT(*) FROM Transacciones.Transaccion WHERE ClaveIdempotencia=:clave"
                    ),
                    {"clave": clave},
                )
                == 0
            )
    finally:
        with motor.begin() as conn:
            conn.execute(
                text("""
                DELETE Transacciones.ComisionTipoTransaccion WHERE IdComisionTipoTransaccion=:id
            """),
                {"id": enlace},
            )


def _reversar_integrado(monkeypatch, motor, seguridad_http, principal, origen, destino):
    reversos = import_module("app.modules.transacciones.reversos")
    seguridad = motor_local(seguridad_http)
    org = "e711-qa"
    cajero = Actor(
        "user_e711_qa", org, None, 7, ("CAJERO",), frozenset({"trx-reversar"}), ("001",)
    )
    supervisor = Actor(
        "user_e711_qa_supervisor",
        org,
        None,
        9,
        ("SUPERVISOR",),
        frozenset({"trx-aprobar-reverso"}),
        ("001",),
    )
    actores = {a.sujeto: a for a in (cajero, supervisor)}

    def vigente(sujeto, organizacion):
        assert organizacion == org
        return actores[sujeto]

    monkeypatch.setattr(identidad, "vigente", vigente)
    registro = Registro()
    registro.agregar(reversos.OPERACION)
    cola = Servicio(seguridad, motor, registro, vigente)
    contexto = ContextoAuditoria()
    objetivo = Objetivo("Transaccion", str(principal), "001")
    datos = reversos.PropuestaReverso(
        motivo="Reverso ficticio de transferencia",
        id_solicitante=7,
        organizacion=org,
        ip="127.0.0.1",
    )
    try:
        solicitud = cola.solicitar(
            cajero,
            reversos.CODIGO,
            objetivo,
            datos.model_dump(),
            ahora_ecuador().date(),
            contexto,
        )
        with pytest.raises(HTTPException, match="APROBADOR_ES_SOLICITANTE"):
            cola.aprobar(cajero, solicitud, None, contexto)
        foto = text("""
            SELECT (SELECT SUM(Saldo) FROM Cuentas.Cuenta WHERE IdCuenta=:a),
                   (SELECT SUM(Saldo) FROM Cuentas.Cuenta WHERE IdCuenta=:b),
                   (SELECT COUNT(*) FROM Transacciones.Transaccion),
                   (SELECT COUNT(*) FROM Contabilidad.AsientoContable),
                   (SELECT COUNT(*) FROM Auditoria.EventoPendiente),
                   (SELECT COUNT(*) FROM Transacciones.Transaccion WHERE Estado='Reversada')
        """)
        cuentas = {"a": origen, "b": destino}
        with motor.connect() as conn:
            antes = conn.execute(foto, cuentas).one()
        real = reversos.reversar_asientos_transaccion

        def fallar_principal(conn, original, *args, **kwargs):
            # La comisión ya se devolvió; el principal falla y todo se revierte.
            if original == principal:
                conn.exec_driver_sql("THROW 57751, 'Fallo contable de prueba.', 1")
            return real(conn, original, *args, **kwargs)

        with monkeypatch.context() as fallo:
            fallo.setattr(reversos, "reversar_asientos_transaccion", fallar_principal)
            with pytest.raises(
                HTTPException, match="APROBACION_PENDIENTE_RECUPERACION"
            ):
                cola.aprobar(supervisor, solicitud, None, contexto)
        with motor.connect() as conn:
            assert conn.execute(foto, cuentas).one() == antes
        # La recuperación aplica una sola vez la misma solicitud aprobada.
        for _ in range(2):
            assert (
                cola.ejecutar(solicitud, org, supervisor, contexto)["estado"]
                == "Ejecutada"
            )
        with pytest.raises(HTTPException, match="YA_REVERSADA"):
            cola.solicitar(
                cajero,
                reversos.CODIGO,
                objetivo,
                datos.model_dump(),
                ahora_ecuador().date(),
                contexto,
            )
        with motor.connect() as conn:
            # Principal y comisión de recepción: ambos con un solo espejo.
            assert conn.execute(
                text("""
                SELECT o.TipoTransaccion,o.Estado,COUNT(r.IdTransaccion)
                FROM Transacciones.Transaccion o
                JOIN Transacciones.Transaccion r
                  ON r.IdTransaccionRelacionada=o.IdTransaccion AND r.TipoOperacion='Reverso'
                WHERE o.IdTransaccion=:id OR o.IdTransaccion IN (
                    SELECT IdTransaccionCobro FROM Transacciones.TransaccionComision
                    WHERE IdTransaccion=:id)
                GROUP BY o.TipoTransaccion,o.Estado ORDER BY o.TipoTransaccion
            """),
                {"id": principal},
            ).all() == [
                ("Cobro_Comision", "Reversada", 1),
                (ENVIO, "Reversada", 1),
            ]
            contrarios = conn.execute(
                text("""
                SELECT m.IdCuenta,RTRIM(m.TipoMovimiento)
                FROM Cuentas.MovimientoTransaccion m
                JOIN Transacciones.Transaccion r ON r.IdTransaccion=m.IdTransaccion
                WHERE r.IdTransaccionRelacionada=:id AND r.TipoOperacion='Reverso'
            """),
                {"id": principal},
            ).tuples()
            assert dict(contrarios.all()) == {origen: "C", destino: "D"}
            assert conn.execute(
                text("""
                SELECT IdCuenta,Saldo FROM Cuentas.Cuenta WHERE IdCuenta IN (:a,:b) ORDER BY IdCuenta
            """),
                {"a": origen, "b": destino},
            ).all() == [
                (origen, Decimal(100)),
                (destino, Decimal(100)),
            ]
            inversa = conn.execute(
                text("""
                SELECT t.IdTransaccion FROM Transacciones.Transaccion t
                WHERE t.IdTransaccionRelacionada=:id AND t.TipoOperacion='Reverso'
            """),
                {"id": principal},
            ).scalar_one()
            assert (
                conn.execute(
                    text("""
                SELECT COUNT(*) FROM Caja.MovimientosCaja WHERE IdTransaccion=:id
            """),
                    {"id": inversa},
                ).scalar_one()
                == 0
            )
            assert (
                conn.execute(
                    text("""
                SELECT Estado,IdAsientoReversion FROM Contabilidad.AsientoContable
                WHERE IdTransaccion=:id
            """),
                    {"id": inversa},
                )
                .one()
                .Estado
                == "CONTABILIZADO"
            )
    finally:
        seguridad.dispose()


def _cuenta_en_sucursal(conn, cuenta):
    conn.execute(
        text("""
        IF NOT EXISTS (SELECT 1 FROM Organizacion.Agencia WHERE IdAgencia='002')
            INSERT Organizacion.Agencia (IdAgencia, Codigo, TipoAgencia, IdCiudad)
            SELECT '002','E711-QA','Sucursal',IdCiudad
            FROM Organizacion.Agencia WHERE IdAgencia='001';
        UPDATE Cuentas.Cuenta SET IdAgencia='002' WHERE IdCuenta=:cuenta;
    """),
        {"cuenta": cuenta},
    )


@pytest.mark.skipif(
    os.getenv("E711_HTTP_SQL_LOCAL") != "1", reason="Copia local desechable"
)
def test_deposito_y_retiro_de_otra_agencia(monkeypatch, cooperativa_http):
    motor = motor_local(cooperativa_http)
    clave = uuid4().hex[:11].upper()
    with motor.begin() as conn:
        cuenta, _ = _preparar(conn, clave, False)
        _cuenta_en_sucursal(conn, cuenta)
        dia = conn.scalar(
            text("""
            SELECT MIN(f.Fecha) FROM Contabilidad.FechaContable f
            WHERE f.EsDiaContable=1 AND NOT EXISTS (
                SELECT 1 FROM Contabilidad.CierreDiario c WHERE c.IdFechaContable=f.IdFechaContable
            )
        """)
        )
        instante = datetime.combine(dia, time(10))
        jornada = jornada_nueva(conn, 7, Decimal(500))
        conn.execute(
            text("""
            UPDATE Caja.JornadasCaja SET FechaHoraApertura=:inicio WHERE IdJornadaCaja=:id;
            INSERT Parametros.ParametroValor (IdParametro,IdAgencia,Valor,VigenciaDesde,CreadoPor)
            SELECT IdParametro,'001','true','20261201','user_lab_e7' FROM Parametros.Parametro
            WHERE Clave IN ('FUNCION_CAJA_DEPOSITO','FUNCION_CAJA_RETIRO');
        """),
            {"inicio": instante, "id": jornada},
        )
        titular, tipo, documento = conn.execute(
            text("""
            SELECT cli.IdCliente,cli.TipoDocumento,cli.Identificacion
            FROM Clientes.Cliente cli JOIN Cuentas.Cuenta c ON c.IdCliente=cli.IdCliente
            WHERE c.IdCuenta=:cuenta
        """),
            {"cuenta": cuenta},
        ).one()
        denominacion = conn.scalar(
            text("""
            SELECT IdDenominacion FROM Catalogo.Denominacion WHERE Valor=10 AND Estado='A';
        """)
        )
    monkeypatch.setattr(nucleo, "reloj", lambda _: instante)
    app = FastAPI()
    app.include_router(router)
    app.include_router(cuentas_router)

    def conexion():
        with motor.connect() as conn:
            yield conn

    app.dependency_overrides[cooperativa] = conexion
    persona = replace(usuario_con_roles("CAJERO"), id_interno=7)
    simular_sesion(app, persona)
    cliente = TestClient(app)
    encontrado = cliente.post("/cuentas/busqueda", json={"numeroCuenta": clave + "1"})
    assert encontrado.status_code == 200, encontrado.text
    assert [(f["idCuenta"], f["idAgencia"]) for f in encontrado.json()["items"]] == [
        (cuenta, "002")
    ]
    limitado = cliente.post(
        "/cuentas/busqueda", json={"numeroCuenta": clave + "1", "idAgencia": "001"}
    )
    assert limitado.status_code == 200 and limitado.json()["items"] == []
    ruta = f"/caja/jornadas/{jornada}"
    deposito = {
        "idCuenta": cuenta,
        "monto": "10.00",
        "registroUnico": clave + "D",
        "desglose": [{"idDenominacion": denominacion, "cantidad": 1}],
    }
    ingreso = cliente.post(ruta + "/depositos", json=deposito)
    assert ingreso.status_code == 201, ingreso.text
    retiro = {
        "idCuenta": cuenta,
        "monto": "10.00",
        "registroUnico": clave + "R",
        "idClientePresentante": titular,
        "tipoDocumentoVerificado": tipo.strip(),
        "numeroDocumentoVerificado": documento.strip(),
        "desglose": deposito["desglose"],
    }
    egreso = cliente.post(ruta + "/retiros", json=retiro)
    assert egreso.status_code == 201, egreso.text

    with motor.connect() as conn:
        operaciones = conn.execute(
            text("""
            SELECT t.TipoTransaccion,t.IdAgencia,m.IdAgencia,c.IdAgencia,a.IdAgencia
            FROM Transacciones.Transaccion t
            JOIN Cuentas.Cuenta c ON c.IdCuenta=t.IdCuenta
            JOIN Caja.MovimientosCaja m ON m.IdTransaccion=t.IdTransaccion
            JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=t.IdTransaccion
            WHERE t.IdTransaccion IN (:deposito,:retiro) ORDER BY t.IdTransaccion;
        """),
            {
                "deposito": ingreso.json()["idTransaccion"],
                "retiro": egreso.json()["idTransaccion"],
            },
        ).all()
        assert operaciones == [
            ("Deposito", "001", "001", "002", "001"),
            ("Retiro", "001", "001", "002", "001"),
        ], repr(operaciones)
    simular_sesion(app, replace(persona, id_agencia="002"))
    denegado = TestClient(app).post(
        ruta + "/retiros", json=retiro | {"registroUnico": clave + "X"}
    )
    assert denegado.status_code in (403, 404), denegado.text
    motor.dispose()
