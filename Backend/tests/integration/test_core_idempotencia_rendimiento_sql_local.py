"""Perfil deliberado de E7-01 y AC-01 en copias desechables de SQL Server."""

import json
import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, time
from decimal import Decimal
from math import ceil
from pathlib import Path
from threading import Barrier, Event, Thread, local
from time import perf_counter
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.security import audit
from app.modules.caja import service, transferencias
from app.modules.caja.schemas import (
    DepositoVentanilla,
    RetiroVentanilla,
    TransferenciaVentanilla,
)
from app.modules.transacciones import nucleo, numeracion, repository
from app.modules.transacciones.contabilidad_ventanilla import (
    DependenciasDeposito,
    DependenciasRetiro,
)
from tests.copias_sql import ODBC, conexion_migracion, copia_desechable
from tests.copias_sql import motor as motor_copia
from tests.e7_jornadas import jornada_nueva
from tests.integration.test_e711_sql_local import _habilitar_transferencia, _preparar
from tests.sesion import usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CORE_ESCALABILIDAD_LOCAL") != "1", reason="Carga SQL local optativa"
)


@pytest.fixture(scope="module")
def laboratorio():
    copia = contextmanager(copia_desechable)
    with (
        copia("CooperativaDB_E7_Actual_Lab", "CooperativaDB_TIB") as fisica,
        copia("SeguridadDB_E7_Actual_Lab", "SeguridadDB_TIB") as seguridad,
    ):
        coop, seg = motor_copia(fisica), motor_copia(seguridad)
        try:
            with coop.connect() as conn:
                dia = conn.exec_driver_sql("""
                    SELECT MAX(f.Fecha) FROM Contabilidad.FechaContable f
                    JOIN Contabilidad.PeriodoContable p ON p.Anio=YEAR(f.Fecha) AND p.Mes=MONTH(f.Fecha)
                    WHERE f.EsDiaContable=1 AND f.Fecha>='20260101' AND p.Estado='ABIERTO'
                      AND NOT EXISTS (
                          SELECT 1 FROM Contabilidad.CierreDiario c WHERE c.IdFechaContable=f.IdFechaContable
                      )
                """).scalar_one()
            assert dia is not None
            from types import SimpleNamespace

            yield (
                SimpleNamespace(cooperativa=coop, seguridad=seg),
                datetime.combine(dia, time(10)),
            )
        finally:
            coop.dispose()
            seg.dispose()


def migrar(base, sentido):
    ruta = Path(__file__).resolve().parents[2] / "migrations/cooperativa"
    with closing(conexion_migracion(base)) as conn:
        cursor = conn.execute(
            (ruta / f"202612131000_core_numeracion_busquedas.{sentido}.sql").read_text(
                encoding="utf-8"
            )
        )
        while cursor.nextset():
            pass


def _preparar_caja(cola, instante):
    with cola.cooperativa.begin() as conn:
        _preparar(conn, "911000", False)
        conn.exec_driver_sql("""
            IF NOT EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo='Transferencia_Recibida')
                INSERT Transacciones.TipoTransaccion (CodigoTipo,Nombre,Naturaleza,AfectaSaldo,Estado)
                  VALUES ('Transferencia_Recibida','QA rendimiento','C',1,'A');
            INSERT Transacciones.TipoTransaccionCanal
                (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,PrefijoComprobante)
            SELECT t.Tipo,c.IdCanal,1,t.Procesamiento,'CUENTAS_TRANSFERENCIA','VEN'
            FROM (VALUES ('Transferencia_Enviada','400000'),('Transferencia_Recibida','400001')) t(Tipo,Procesamiento)
            CROSS JOIN Canal.Canal c WHERE c.CodigoCanal='VENT' AND NOT EXISTS (
                SELECT 1 FROM Transacciones.TipoTransaccionCanal cfg
                WHERE cfg.IdCanal=c.IdCanal AND cfg.CodigoTipo=t.Tipo);
            UPDATE tc SET Permitido=1 FROM Transacciones.TipoTransaccionCanal tc
            JOIN Canal.Canal c ON c.IdCanal=tc.IdCanal AND c.CodigoCanal='VENT'
            WHERE tc.CodigoTipo IN ('Deposito','Retiro','Transferencia_Enviada','Transferencia_Recibida');
            UPDATE v SET Valor='true' FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
            WHERE p.Clave IN ('FUNCION_CAJA_TRANSFERENCIA','FUNCION_CAJA_DEPOSITO','FUNCION_CAJA_RETIRO') AND v.IdAgencia IS NULL;
            UPDATE cup SET CupoDiarioMaximo=100000,CupoMensualMaximo=200000,
                           MontoMaxTransaccion=5000,MaxTransaccionesDia=4000
            FROM ProductosFinancieros.ProductoCanalCupo cup
            JOIN Cuentas.Cuenta c ON c.IdSubProducto=cup.IdSubProducto AND c.NumeroCuenta='E7LAB-CUENTA'
            JOIN Canal.Canal can ON can.IdCanal=cup.IdCanal AND can.CodigoCanal='VENT';
            INSERT Catalogo.CodigosRespuesta(CodigoRespuesta,Descripcion,Categoria)
            SELECT '65','Frecuencia excedida','RechazoLimite' WHERE NOT EXISTS
                (SELECT 1 FROM Catalogo.CodigosRespuesta WHERE CodigoRespuesta='65');
        """)
        conn.exec_driver_sql("""
            INSERT Organizacion.Agencia (IdAgencia,Codigo,TipoAgencia,IdCiudad,Estado)
            SELECT '002','QA-CORE','Sucursal',IdCiudad,'A' FROM Organizacion.Agencia
            WHERE IdAgencia='001' AND NOT EXISTS (SELECT 1 FROM Organizacion.Agencia WHERE IdAgencia='002');
        """)
        _habilitar_transferencia(conn)
        conn.exec_driver_sql("""
            INSERT Parametros.ParametroValor(IdParametro,IdAgencia,Valor,VigenciaDesde,CreadoPor)
            SELECT IdParametro,'002','true','20260101','user_qa_core'
            FROM Parametros.Parametro WHERE Clave='FUNCION_CAJA_TRANSFERENCIA';
        """)
        cajas, sujetos = [], []
        for i in range(32):
            agencia = "001" if i < 16 else "002"
            operador = 7000 + i
            jornada = jornada_nueva(conn, operador, Decimal(3000))
            conn.execute(
                text("""
                INSERT Caja.CajaFisica(IdAgencia,CodigoCaja,Estado,FechaCreacion)
                VALUES (:agencia,:codigo,1,SYSDATETIME());
                UPDATE Caja.JornadasCaja SET IdCajaFisica=CONVERT(int,SCOPE_IDENTITY()),
                    IdAgencia=:agencia,FechaHoraApertura=:inicio
                WHERE IdJornadaCaja=:jornada;
            """),
                {
                    "agencia": agencia,
                    "jornada": jornada,
                    "inicio": instante,
                    "codigo": f"QA-C{i}",
                },
            )
            cajas.append((jornada, operador, agencia))
            numero = f"920000{i}"
            documento = f"QACORE{i:03}"
            titular = conn.execute(
                text("""
                INSERT Clientes.Cliente
                    (Identificacion,TipoDocumento,TipoCliente,Nombres,Apellidos,Genero,EstadoCivil,FechaNacimiento,
                     TelefonoCelular,Email,ConsentimientoDatos,FechaConsentimiento,CreadoPor,Estado)
                OUTPUT inserted.IdCliente
                VALUES (:doc,'P','Natural','Cliente','QA local','M','Soltero','19900101','0990000000',
                        :email,1,SYSUTCDATETIME(),7,'Activo')
            """),
                {"doc": documento, "email": f"qa-core-{i}@example.invalid"},
            ).scalar_one()
            cuenta_sintetica = text("""
                INSERT Cuentas.Cuenta(NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,Estado,CreadoPor,Saldo)
                OUTPUT inserted.IdCuenta
                SELECT :numero,:titular,:agencia,IdProducto,IdSubProducto,'Activa',CreadoPor,10000
                FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA'
            """)
            id_cuenta = conn.execute(
                cuenta_sintetica,
                {"numero": numero, "agencia": agencia, "titular": titular},
            ).scalar_one()
            numero_destino = f"940000{i}"
            id_destino = conn.execute(
                cuenta_sintetica,
                {"numero": numero_destino, "agencia": agencia, "titular": titular},
            ).scalar_one()
            sujetos.append(
                (numero, id_cuenta, titular, documento, (numero_destino, id_destino))
            )
        denominacion, monto = conn.exec_driver_sql("""
            SELECT TOP(1) IdDenominacion,Valor FROM Catalogo.Denominacion
            WHERE Valor>=1 ORDER BY Valor,IdDenominacion
        """).one()
    return cajas, sujetos, denominacion, monto


def _cuantil(valores, nivel):
    return round(sorted(valores)[max(0, ceil(len(valores) * nivel) - 1)], 2)


def _resumen(filas, segundos):
    exitos = [f for f in filas if f[1] == "ok"]
    return {
        "n": len(filas),
        "exitos": len(exitos),
        "ops_s": round(len(exitos) / segundos, 2),
        "ms": [_cuantil([f[0] for f in filas], p) for p in (0.5, 0.95, 0.99)],
        "ms_ok": [_cuantil([f[0] for f in exitos], p) for p in (0.5, 0.95, 0.99)]
        if exitos
        else [],
        "sql_mediana": _cuantil([f[2] for f in filas], 0.50),
        "tx_ms_p95": _cuantil([f[3] for f in filas], 0.95),
        "conexion_ms_p95": _cuantil([f[4] for f in filas], 0.95),
        "errores": dict(Counter(f[1] for f in filas if f[1] != "ok")),
    }


def _muestra(lector, detener, datos):
    # Contadores y bloqueos de la copia, sin capturar parámetros ni SQL de clientes.
    with lector.connect() as conn:
        while not detener.is_set():
            filas = conn.exec_driver_sql("""
                SELECT r.session_id,r.wait_type,r.wait_time,r.blocking_session_id,
                       COALESCE(l.recurso,''),
                       CASE
                           WHEN consulta.sentencia LIKE '%ClaveIdempotencia%OR%RegistroUnico%' THEN 'buscar_por_clave'
                           WHEN consulta.sentencia LIKE '%MAX(TRY_CONVERT(int, Secuencial))%' THEN 'siguiente_secuencial'
                           WHEN consulta.sentencia LIKE '%WHERE NumeroComprobante =%@%' THEN 'identificadores_ocupados'
                           WHEN consulta.sentencia LIKE '%sp_getapplock%' THEN 'sp_getapplock'
                           ELSE 'otra'
                       END
                FROM sys.dm_exec_requests r
                OUTER APPLY sys.dm_exec_sql_text(r.sql_handle) st
                OUTER APPLY (SELECT SUBSTRING(st.text, r.statement_start_offset / 2 + 1,
                    (CASE WHEN r.statement_end_offset<0 THEN DATALENGTH(st.text)
                     ELSE r.statement_end_offset END - r.statement_start_offset) / 2 + 1) AS sentencia) consulta
                OUTER APPLY (
                    SELECT TOP (1) CASE WHEN l.resource_type='APPLICATION'
                           THEN l.resource_description COLLATE DATABASE_DEFAULT
                           ELSE CONCAT(OBJECT_NAME(p.object_id) COLLATE DATABASE_DEFAULT,
                                ' ',i.name COLLATE DATABASE_DEFAULT) END AS recurso
                    FROM sys.dm_tran_locks l
                    LEFT JOIN sys.partitions p ON l.resource_associated_entity_id=p.hobt_id
                    LEFT JOIN sys.indexes i ON i.object_id=p.object_id AND i.index_id=p.index_id
                    WHERE l.request_session_id=r.session_id AND l.request_status IN ('WAIT','CONVERT')
                      AND l.resource_database_id=DB_ID()
                ) l
                WHERE r.database_id=DB_ID() AND r.session_id<>@@SPID AND r.wait_type IS NOT NULL
            """).all()
            datos.extend(tuple(f) for f in filas)
            detener.wait(0.10)


def test_perfil_core(laboratorio, monkeypatch):
    cola, instante = laboratorio
    monkeypatch.setattr(nucleo, "reloj", lambda _: instante)
    monkeypatch.setattr(audit, "get_engine", lambda _: cola.seguridad)
    cajas, cuentas, denominacion, monto = _preparar_caja(cola, instante)
    with cola.cooperativa.connect() as conn:
        base = conn.exec_driver_sql("SELECT DB_NAME()").scalar_one()
    assert base.startswith("CooperativaDB_TIB_")
    migrar(base, "up")
    migrar(base, "up")
    motor = create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(ODBC + f"DATABASE={base}", timeout=5),
        pool_size=5,
        max_overflow=10,
        pool_timeout=30,
        pool_pre_ping=True,
    )
    hilo = local()

    @event.listens_for(motor, "before_cursor_execute")
    def _contar(_conn, _cursor, _sql, _param, _ctx, _muchos):
        hilo.sql = getattr(hilo, "sql", 0) + 1

    @event.listens_for(motor, "begin")
    def _inicio(_conn):
        hilo.tx = perf_counter()

    @event.listens_for(motor, "commit")
    @event.listens_for(motor, "rollback")
    def _fin(_conn):
        hilo.tx_ms = max(getattr(hilo, "tx_ms", 0), (perf_counter() - hilo.tx) * 1000)

    def operar(tipo, caja, cuenta_origen, cuenta_destino, clave=None):
        jornada, operador, agencia = caja
        usuario = replace(
            usuario_con_roles("CAJERO"), id_interno=operador, id_agencia=agencia
        )
        hilo.sql, hilo.tx_ms = 0, 0
        inicio = perf_counter()
        conexion_ms = 0.0
        resultado = "ok"
        datos = {
            "idCuenta": cuenta_origen[1],
            "monto": str(monto),
            "registroUnico": clave or uuid4().hex[:12].upper(),
        }
        presentante = {
            "idClientePresentante": cuenta_origen[2],
            "tipoDocumentoVerificado": "P",
            "numeroDocumentoVerificado": cuenta_origen[3],
        }
        try:
            with motor.connect() as conn:
                conexion_ms = (perf_counter() - inicio) * 1000
                if tipo == "transferencia":
                    transferencias.transferir(
                        conn,
                        usuario,
                        operador,
                        jornada,
                        TransferenciaVentanilla.model_validate(
                            datos
                            | {
                                "numeroCuentaDestino": cuenta_destino[0],
                            }
                            | presentante
                        ),
                        "",
                        DependenciasRetiro(),
                    )
                else:
                    deposito = tipo == "deposito"
                    if deposito:
                        datos["desglose"] = [
                            {"idDenominacion": denominacion, "cantidad": 1}
                        ]
                    modelo = (
                        DepositoVentanilla.model_validate(datos)
                        if deposito
                        else RetiroVentanilla.model_validate(datos | presentante)
                    )
                    service.operacion_ventanilla(
                        conn,
                        usuario,
                        operador,
                        jornada,
                        modelo,
                        "",
                        DependenciasDeposito() if deposito else DependenciasRetiro(),
                        "Deposito" if deposito else "Retiro",
                    )
        except HTTPException as error:
            detalle = error.detail if isinstance(error.detail, dict) else {}
            resultado = str(detalle.get("code") or error.status_code)
        except SQLAlchemyError as error:
            diagnostico = str(getattr(error, "orig", ""))
            resultado = next(
                (c for c in ("1205", "1222", "56106", "HYT00") if c in diagnostico),
                type(error).__name__,
            )
            if resultado == "IntegrityError":
                restriccion = re.search(
                    r'(?:constraint|index) ["\x27]([\w.]+)["\x27]',
                    diagnostico,
                    re.IGNORECASE,
                )
                numero = re.search(r"\b(?:547|2601|2627|515)\b", diagnostico)
                resultado += ":" + (
                    restriccion.group(1) if restriccion else "sin_nombre"
                )
                if numero:
                    resultado += ":" + numero.group()
            if resultado == "ProgrammingError":
                raise
        return (
            1000 * (perf_counter() - inicio),
            resultado,
            hilo.sql,
            hilo.tx_ms,
            conexion_ms,
        )

    def carga(nombre, tipos, participantes, repeticiones, selector):
        principio = Barrier(len(participantes))
        esperas = []
        detener = Event()

        def ejecutar(indice, i):
            principio.wait()
            return [
                operar(tipos[n % len(tipos)], cajas[i], *selector(indice, i, n))
                for n in range(repeticiones)
            ]

        errores_monitor = []

        def observar():
            try:
                _muestra(cola.cooperativa, detener, esperas)
            except SQLAlchemyError as error:
                errores_monitor.append(error)

        monitor = Thread(target=observar)
        monitor.start()
        try:
            with ThreadPoolExecutor(len(participantes)) as pool:
                inicio = perf_counter()
                tareas = [
                    pool.submit(ejecutar, j, i) for j, i in enumerate(participantes)
                ]
                filas = [f for tarea in tareas for f in tarea.result()]
                segundos = perf_counter() - inicio
        finally:
            detener.set()
            monitor.join()
        if errores_monitor:
            raise errores_monitor[0]
        tiempos = [e[2] for e in esperas if e[1].startswith("LCK_")]
        print(
            "MEDIDA",
            nombre,
            json.dumps(
                _resumen(filas, segundos)
                | {
                    "esperas_muestras": dict(Counter(e[1] for e in esperas)),
                    "recursos": dict(Counter(e[4] for e in esperas if e[4])),
                    "consultas_en_espera": dict(
                        Counter(e[5] for e in esperas if e[1].startswith("LCK_"))
                    ),
                    "bloqueo_max_observado_ms": max(tiempos, default=0),
                }
            ),
            flush=True,
        )
        return filas

    try:
        tipos = ("deposito", "retiro", "transferencia")
        for tipo in tipos:
            prueba = operar(tipo, cajas[0], cuentas[0], cuentas[1])
            print("SONDA", tipo, prueba, flush=True)
            assert prueba[1] == "ok"
        distintas = lambda _j, i, _n: (cuentas[i], cuentas[i][4])
        _prueba_idempotencia(motor, cajas, cuentas, operar)
        _prueba_rollback_numeracion(motor, instante.date())
        _plan_numerador(motor, instante, "sonda")
        _comparar_consultas(motor, instante.date())
        _planes_ejecutados(motor, "sonda")
        if os.getenv("E7_CORE_HUMO_LOCAL") != "1":
            _medir_historia(motor, carga, tipos, distintas, instante)
        else:
            _crecer_libro(motor, 20, 0, instante.date())
        _verificar_movimientos(motor)
        migrar(base, "down")
        migrar(base, "down")
    finally:
        motor.dispose()


def _prueba_idempotencia(motor, cajas, cuentas, operar):
    clave = "QACORE000001"
    with motor.connect() as conn:
        previo = conn.execute(
            text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:cuenta"),
            {"cuenta": cuentas[0][1]},
        ).scalar_one()
    barrera = Barrier(2)

    def pedir():
        barrera.wait()
        return operar("deposito", cajas[0], cuentas[0], cuentas[0][4], clave)

    with ThreadPoolExecutor(2) as pool:
        tareas = [pool.submit(pedir) for _ in range(2)]
        assert all(tarea.result()[1] == "ok" for tarea in tareas)
    with motor.begin() as conn:
        canal = conn.exec_driver_sql(
            "SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'"
        ).scalar_one()
        fila = repository.buscar_por_clave(conn, canal, clave)
        assert fila is not None
        saldo, efectos = conn.execute(
            text("""
                SELECT c.Saldo,(SELECT COUNT(*) FROM Contabilidad.AsientoContable WHERE IdTransaccion=:tx)
                FROM Cuentas.Cuenta c WHERE c.IdCuenta=:cuenta
            """),
            {"tx": fila["IdTransaccion"], "cuenta": cuentas[0][1]},
        ).one()
        assert saldo == previo + fila["Monto"] and efectos == 1
        assert repository.buscar_por_clave(conn, canal + 1000, clave) is None
        assert repository.buscar_por_clave(conn, canal, clave + "EXTRA") is None
        registro = conn.execute(
            text("""
                UPDATE Transacciones.Transaccion SET ClaveIdempotencia=NULL
                OUTPUT inserted.RegistroUnico WHERE IdTransaccion=:id
            """),
            {"id": fila["IdTransaccion"]},
        ).scalar_one()
        legado = repository.buscar_por_clave(conn, canal, registro)
        assert legado is not None and legado["IdTransaccion"] == fila["IdTransaccion"]
        conn.rollback()


def _planes_ejecutados(motor, escenario):
    with motor.connect() as conn:
        planes = (
            conn.exec_driver_sql("""
            SELECT TOP (12)
                CASE WHEN t.text LIKE '%CORE_BASE_CLAVE%' THEN 'antes-idempotencia'
                     WHEN t.text LIKE '%CORE_BASE_SECUENCIAL%' THEN 'antes-secuencial'
                     WHEN t.text LIKE '%Maximo%Invalidos%FechaSistema%' THEN 'secuencial'
                     WHEN t.text LIKE '%ClaveIdempotencia%' AND t.text LIKE '%t.RegistroUnico =%' THEN 'idempotencia'
                     ELSE 'colisiones' END AS consulta,
                q.execution_count, q.last_logical_reads, q.last_worker_time, q.last_elapsed_time, q.last_dop,
                p.query_plan.value('declare default element namespace "http://schemas.microsoft.com/sqlserver/2004/07/showplan"; count(//RelOp[@PhysicalOp="Index Seek"])','int') AS seeks,
                p.query_plan.value('declare default element namespace "http://schemas.microsoft.com/sqlserver/2004/07/showplan"; count(//RelOp[@PhysicalOp="Clustered Index Scan"])','int') AS scans,
                p.query_plan.value('declare default element namespace "http://schemas.microsoft.com/sqlserver/2004/07/showplan"; count(//PlanAffectingConvert)','int') AS conversiones,
                p.query_plan.value('declare default element namespace "http://schemas.microsoft.com/sqlserver/2004/07/showplan"; (//ParameterList/ColumnReference[@Column="@P2"]/@ParameterDataType)[1]','varchar(50)') AS tipo
            FROM sys.dm_exec_query_stats q
            CROSS APPLY sys.dm_exec_sql_text(q.sql_handle) t
            CROSS APPLY sys.dm_exec_query_plan(q.plan_handle) p
            WHERE (t.text LIKE '%Maximo%Invalidos%FechaSistema%'
                   OR t.text LIKE '%WHERE t.IdCanal = %ClaveIdempotencia%RegistroUnico%'
                   OR t.text LIKE '%WHERE NumeroComprobante = %OR EXISTS%RRN%')
              AND t.text NOT LIKE '%sys.dm_exec%'
              AND EXISTS (SELECT 1 FROM sys.dm_exec_plan_attributes(q.plan_handle) a
                          WHERE a.attribute='dbid' AND CONVERT(int,a.value)=DB_ID())
            ORDER BY CASE WHEN t.text LIKE '%CORE_BASE%' THEN 0 ELSE 1 END,q.last_execution_time DESC
        """)
            .mappings()
            .all()
        )
    print("PLANES_DRIVER", escenario, json.dumps([dict(f) for f in planes]), flush=True)


def _prueba_rollback_numeracion(motor, fecha):
    with motor.begin() as conn:
        assert numeracion.bloquear_numeracion(conn)
        conn.exec_driver_sql("""
            UPDATE Transacciones.Transaccion SET Secuencial='A00001'
            WHERE ClaveIdempotencia='QACORE000001'
        """)
        assert numeracion.siguiente_secuencial(conn, fecha) is None
        conn.rollback()

    numeros = []
    for _ in range(2):
        with motor.begin() as conn:
            assert numeracion.bloquear_numeracion(conn)
            siguiente = numeracion.siguiente_secuencial(conn, fecha)
            assert siguiente is not None
            numeros.append(
                numeracion.reservar_secuencial_diario(conn, fecha, siguiente)
            )
            conn.rollback()
    assert numeros[0] == numeros[1]


def _comparar_consultas(motor, fecha):
    with motor.connect() as conn:
        canal = conn.exec_driver_sql(
            "SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'"
        ).scalar_one()
        clave = "QAXNOEXISTE1"
        for _ in range(3):
            con_conversion = conn.execute(
                text("""
                /*CORE_BASE_CLAVE*/
                SELECT t.IdTransaccion, t.NumeroComprobante, t.TipoTransaccion, t.Estado,
                       t.CodigoRespuesta, t.Monto, t.IdCuenta, t.IdAgencia, t.IdJornadaCaja,
                       t.CreadoPor, t.FechaHoraSistema, t.NumeroAutorizacion, t.IdCanal
                FROM Transacciones.Transaccion AS t WITH (UPDLOCK,HOLDLOCK)
                WHERE t.IdCanal = :canal
                  AND (t.ClaveIdempotencia = :clave
                       OR (t.ClaveIdempotencia IS NULL AND t.RegistroUnico = :clave))
            """),
                {"canal": canal, "clave": clave},
            ).first()
            assert con_conversion is None
            conn.rollback()
            assert repository.buscar_por_clave(conn, canal, clave) is None
            conn.rollback()
            secuencial = conn.execute(
                text("""
                /*CORE_BASE_SECUENCIAL: acceso agrupado que eligió el plan sin el índice nuevo*/
                SELECT COALESCE(MAX(TRY_CONVERT(int,Secuencial)),0) AS Maximo,
                       COALESCE(SUM(CAST(CASE WHEN Secuencial IS NULL OR LEN(Secuencial)<>6
                          OR Secuencial COLLATE Latin1_General_100_BIN2 LIKE '%[^0-9]%' THEN 1 ELSE 0 END AS bigint)),0) AS Invalidos
                FROM Transacciones.Transaccion WITH (UPDLOCK,HOLDLOCK,INDEX(1)) WHERE FechaSistema=:fecha
            """),
                {"fecha": fecha},
            ).one()
            conn.rollback()
            assert numeracion.siguiente_secuencial(conn, fecha) == (
                None if secuencial.Invalidos else secuencial.Maximo + 1
            )
            conn.rollback()


def _medir_historia(motor, carga, tipos, selector, instante):
    with motor.connect() as conn:
        indices = conn.exec_driver_sql("""
            SELECT OBJECT_NAME(i.object_id),i.name,
                   STRING_AGG(CASE WHEN ic.is_included_column=0 THEN c.name END,',')
                     WITHIN GROUP(ORDER BY ic.key_ordinal,ic.index_column_id)
            FROM sys.indexes i JOIN sys.index_columns ic ON i.object_id=ic.object_id AND i.index_id=ic.index_id
            JOIN sys.columns c ON c.object_id=ic.object_id AND c.column_id=ic.column_id
            WHERE i.object_id IN (OBJECT_ID('Transacciones.Transaccion'),OBJECT_ID('Contabilidad.AsientoContable'),
                  OBJECT_ID('Contabilidad.MovimientosContables'),OBJECT_ID('Cuentas.Cuenta'))
            GROUP BY i.object_id,i.name ORDER BY OBJECT_NAME(i.object_id),i.name
        """).all()
        print("INDICES", [tuple(f) for f in indices], flush=True)
        for nombre in (
            "Contabilidad.usp_GenerarNumeroAsiento",
            "Contabilidad.usp_ContabilizarAsiento",
            "Contabilidad.usp_E401_AplicarSaldos",
            "Cuentas.usp_AplicarMovimientoCuenta",
        ):
            definicion = conn.scalar(
                text("SELECT OBJECT_DEFINITION(OBJECT_ID(:objeto))"), {"objeto": nombre}
            )
            lineas = [
                s.strip()
                for s in (definicion or "").splitlines()
                if any(
                    p in s.upper()
                    for p in (
                        "GETAPPLOCK",
                        "UPDLOCK",
                        "HOLDLOCK",
                        "SECUENCIA",
                        "MERGE ",
                        "CURSOR",
                    )
                )
            ]
            print("SQL", nombre, lineas, flush=True)
    for nombre, cantidad, anterior, caliente, asientos, anteriores in (
        ("base", 0, 0, False, 0, 0),
        ("100k-previas", 100000, 0, False, 10000, 0),
        ("1m-previas", 900000, 100000, False, 90000, 10000),
        ("1m-previas-25k-dia", 25000, 1000000, True, 25000, 100000),
    ):
        if cantidad:
            with motor.begin() as conn:
                conn.execute(
                    text("""
                DECLARE @Total int=:cantidad,@Anterior int=:anterior,@Dia date=:dia,@Caliente bit=:caliente;
                WITH fechas AS (
                    SELECT TOP (25) Fecha,IdFechaContable,
                           ROW_NUMBER() OVER(ORDER BY Fecha DESC)-1 AS Pos
                    FROM Contabilidad.FechaContable WHERE Fecha<=@Dia ORDER BY Fecha DESC
                ), serie AS (
                    SELECT TOP (@Total) ROW_NUMBER() OVER(ORDER BY (SELECT NULL))-1 AS n
                    FROM sys.all_objects a CROSS JOIN sys.all_objects b CROSS JOIN sys.all_objects c
                ), semilla AS (
                    SELECT TOP (1) x.IdCanal,x.IdAgencia,x.CodigoPaisOrigen,x.CodigoProcesamiento,x.CreadoPor,c.IdCuenta
                    FROM Transacciones.Transaccion x
                    CROSS JOIN Cuentas.Cuenta c
                    WHERE x.TipoTransaccion='Deposito' AND x.Estado='Completada' AND c.NumeroCuenta='E7LAB-CUENTA'
                )
                INSERT Transacciones.Transaccion
                    (NumeroComprobante,Secuencial,RegistroUnico,MTI,CodigoProcesamiento,STAN,RRN,TipoOperacion,
                     TipoTransaccion,IdCanal,IdAgencia,IdCuenta,Monto,CodigoPaisOrigen,FechaHoraSistema,FechaRegistro,
                     CodigoRespuesta,Estado,CreadoPor,IdFechaContable,FechaSistema,HoraSistema,
                     FechaDispositivo,HoraDispositivo)
                SELECT CONCAT('QA-H-',s.n+@Anterior),v.Secuencial,'H'+RIGHT('00000000000'+CONVERT(varchar(11),s.n+@Anterior),11),
                    '0200',a.CodigoProcesamiento,v.Secuencial,CONVERT(char(6),f.Fecha,12)+v.Secuencial,
                    'Normal','Deposito',a.IdCanal,a.IdAgencia,a.IdCuenta,1,a.CodigoPaisOrigen,
                    DATEADD(hour,9,CAST(f.Fecha AS datetime2)),DATEADD(hour,9,CAST(f.Fecha AS datetime2)),
                    '05','Rechazada',a.CreadoPor,f.IdFechaContable,f.Fecha,'09:00',f.Fecha,'09:00'
                FROM serie s CROSS JOIN semilla a JOIN fechas f
                    ON f.Pos=CASE WHEN @Caliente=1 THEN 0 ELSE 1+(s.n+@Anterior)%20 END
                CROSS APPLY (SELECT RIGHT('000000'+CONVERT(varchar(6),
                    CASE WHEN @Caliente=1 THEN 500000+s.n ELSE 100000+(s.n+@Anterior)/20 END),6) AS Secuencial) v;
                """),
                    {
                        "cantidad": cantidad,
                        "anterior": anterior,
                        "dia": instante.date(),
                        "caliente": caliente,
                    },
                )
        if asientos:
            _crecer_libro(motor, asientos, anteriores, instante.date())
        with motor.connect() as conn:
            filas = conn.execute(
                text("""
                SELECT COUNT_BIG(*),SUM(CAST(CASE WHEN FechaSistema=:fecha THEN 1 ELSE 0 END AS bigint))
                FROM Transacciones.Transaccion
            """),
                {"fecha": instante.date()},
            ).one()
            print("HISTORIA", nombre, tuple(filas), flush=True)
        _plan_numerador(motor, instante, nombre)
        # Primero se repiten las 60 operaciones y la distribución del ensayo original.
        carga(nombre + "-4-distintas-dos-agencias", tipos, [0, 1, 16, 17], 15, selector)
        if nombre in {"base", "1m-previas"}:
            carga(
                nombre + "-4-misma-cuenta",
                tipos,
                [0, 1, 2, 3],
                4,
                lambda j, i, n: selector(j, 0, n),
            )
            carga(
                nombre + "-4-distintas-misma-agencia", tipos, [0, 1, 2, 3], 4, selector
            )
        for trabajadores, vueltas in ((1, 12), (8, 3), (16, 2), (32, 2)):
            repartidos = [i // 2 + 16 * (i % 2) for i in range(trabajadores)]
            carga(
                f"{nombre}-{trabajadores}-distintas",
                tipos,
                repartidos,
                vueltas,
                selector,
            )
        _comparar_consultas(motor, instante.date())
        _planes_ejecutados(motor, nombre)


def _crecer_libro(motor, cantidad, anteriores, fecha):
    # El disparador de cierre coteja inserted y deleted. Cargar el historial por
    # bloques acotados mantiene activas las mismas restricciones del laboratorio.
    inicio = {0: 300000, 10000: 500000, 100000: 700000}[anteriores]
    for offset in range(0, cantidad, 500):
        _sembrar_asientos(
            motor, min(500, cantidad - offset), anteriores, offset, fecha, inicio
        )
    print("LIBRO", anteriores + cantidad, (anteriores + cantidad) * 2, flush=True)


def _sembrar_asientos(motor, cantidad, anteriores, offset, fecha, inicio):
    with motor.begin() as conn:
        fila = conn.execute(
            text("""
            SET NOCOUNT ON;
            DECLARE @total int=:cantidad,@previos int=:anteriores,@fecha date=:fecha;
            DECLARE @inicio int=:inicio,@offset int=:offset;
            DECLARE @semilla int=(
                SELECT TOP(1) a.IdAsientoContable FROM Contabilidad.AsientoContable a
                JOIN Transacciones.Transaccion t ON t.IdTransaccion=a.IdTransaccion
                WHERE t.ClaveIdempotencia='QACORE000001' AND a.Estado='CONTABILIZADO'
            );
            DECLARE @aux table (TipoMovimiento varchar(10) PRIMARY KEY, IdCuentaContable int);
            INSERT @aux
            SELECT TipoMovimiento,MIN(IdCuentaContable) FROM Contabilidad.MovimientosContables
            WHERE IdAsientoContable=@semilla GROUP BY TipoMovimiento;
            IF (SELECT COUNT(*) FROM @aux)<>2 THROW 58271,'Falta una semilla contable sintética.',1;
            CREATE TABLE #LibroCore(Id int PRIMARY KEY,Fecha datetime2,Clave varchar(100));
            WITH fechas AS (
                SELECT TOP(10) f.Fecha,f.IdFechaContable,ROW_NUMBER() OVER(ORDER BY f.Fecha DESC)-1 Pos
                FROM Contabilidad.FechaContable f
                WHERE f.Fecha<=@fecha AND f.EsDiaContable=1
                  AND NOT EXISTS (SELECT 1 FROM Contabilidad.CierreDiario c WHERE c.IdFechaContable=f.IdFechaContable)
                ORDER BY f.Fecha DESC
            ), serie AS (
                SELECT TOP(@total) ROW_NUMBER() OVER(ORDER BY (SELECT NULL))-1+@previos+@offset AS n
                FROM sys.all_objects a CROSS JOIN sys.all_objects b
            )
            INSERT Contabilidad.AsientoContable(
                NumeroAsiento,FechaAsiento,FechaSistema,IdTipoAsiento,Origen,Concepto,
                TotalDebito,TotalCredito,Estado,IdUsuarioCreacion,IdAgencia,IdConceptoContable,
                IdFechaContable,IdPlantillaAsiento,ClaveEventoContable,HuellaEventoContable
            )
            OUTPUT inserted.IdAsientoContable,inserted.FechaSistema,inserted.ClaveEventoContable INTO #LibroCore
            SELECT CONCAT(CONVERT(char(8),f.Fecha,112),'-001-',@inicio+(s.n-@previos)/10),
                f.Fecha,CAST(f.Fecha AS datetime2),a.IdTipoAsiento,a.Origen,'QA volumen contable',
                0,0,'BORRADOR',a.IdUsuarioCreacion,'001',a.IdConceptoContable,
                f.IdFechaContable,a.IdPlantillaAsiento,CONCAT('QA-CORE-LIBRO-',s.n),
                CONVERT(char(64),HASHBYTES('SHA2_256',CONCAT('QA-CORE-LIBRO-',s.n)),2)
            FROM serie s JOIN fechas f ON f.Pos=s.n%10
            CROSS JOIN Contabilidad.AsientoContable a WHERE a.IdAsientoContable=@semilla;
            INSERT Contabilidad.MovimientosContables(
                IdCuentaContable,IdAgencia,TipoMovimiento,Monto,FechaHora,IdAsientoContable
            )
            SELECT aux.IdCuentaContable,'001',
                   CASE WHEN TRY_CONVERT(int,SUBSTRING(l.Clave,15,20))%2=0 THEN aux.TipoMovimiento
                        WHEN aux.TipoMovimiento='DEBITO' THEN 'CREDITO' ELSE 'DEBITO' END,
                   1,l.Fecha,l.Id
            FROM #LibroCore l CROSS JOIN @aux aux;
            UPDATE a SET Estado='CONTABILIZADO',TotalDebito=1,TotalCredito=1
            FROM Contabilidad.AsientoContable a JOIN #LibroCore l ON l.Id=a.IdAsientoContable;
            SELECT (SELECT COUNT(*) FROM #LibroCore),
                   (SELECT COUNT(*) FROM Contabilidad.MovimientosContables m JOIN #LibroCore l ON l.Id=m.IdAsientoContable);
            DROP TABLE #LibroCore;
        """),
            {
                "cantidad": cantidad,
                "anteriores": anteriores,
                "fecha": fecha,
                "offset": offset,
                "inicio": inicio,
            },
        ).one()
    assert tuple(fila) == (cantidad, cantidad * 2)


def _verificar_movimientos(motor):
    with motor.connect() as conn:
        faltantes, descuadres, repetidos, efectos = conn.exec_driver_sql("""
            WITH base AS (
                SELECT IdCuenta,Saldo FROM Cuentas.Cuenta WHERE NumeroCuenta LIKE '920000%' OR NumeroCuenta LIKE '940000%'
            )
            SELECT (
                SELECT COUNT(*) FROM base c OUTER APPLY (
                    SELECT COALESCE(SUM(SaldoPosterior-SaldoAnterior),0) delta
                    FROM Cuentas.MovimientoTransaccion m WHERE m.IdCuenta=c.IdCuenta
                ) d WHERE c.Saldo<>10000+d.delta
            ), (
                SELECT COUNT(*) FROM (
                    SELECT a.IdAsientoContable FROM Contabilidad.AsientoContable a
                    JOIN Contabilidad.MovimientosContables m ON m.IdAsientoContable=a.IdAsientoContable
                    LEFT JOIN Transacciones.Transaccion t ON t.IdTransaccion=a.IdTransaccion
                    WHERE a.ClaveEventoContable LIKE 'QA-CORE-LIBRO-%' OR EXISTS (
                        SELECT 1 FROM base c WHERE c.IdCuenta=t.IdCuenta
                    )
                    GROUP BY a.IdAsientoContable
                    HAVING SUM(CASE WHEN m.TipoMovimiento='DEBITO' THEN m.Monto ELSE -m.Monto END)<>0
                ) diferencias
            ), (
                SELECT COUNT(*) FROM (
                    SELECT NumeroComprobante FROM Transacciones.Transaccion
                    GROUP BY NumeroComprobante HAVING COUNT(*)>1
                    UNION ALL
                    SELECT t.RRN FROM Transacciones.Transaccion t LEFT JOIN base b ON b.IdCuenta=t.IdCuenta
                    WHERE t.RRN IS NOT NULL GROUP BY t.RRN HAVING COUNT(*)>1 AND MAX(b.IdCuenta) IS NOT NULL
                    UNION ALL
                    SELECT t.STAN FROM Transacciones.Transaccion t LEFT JOIN base b ON b.IdCuenta=t.IdCuenta
                    WHERE t.STAN IS NOT NULL GROUP BY t.FechaSistema,t.STAN
                    HAVING COUNT(*)>1 AND MAX(b.IdCuenta) IS NOT NULL
                    UNION ALL
                    SELECT t.Secuencial FROM Transacciones.Transaccion t LEFT JOIN base b ON b.IdCuenta=t.IdCuenta
                    GROUP BY t.FechaSistema,t.Secuencial HAVING COUNT(*)>1 AND MAX(b.IdCuenta) IS NOT NULL
                ) duplicados
            ), (
                SELECT COUNT(*) FROM Transacciones.Transaccion t JOIN base b ON t.IdCuenta=b.IdCuenta
                CROSS APPLY (
                    SELECT COUNT(*) AS total FROM Cuentas.MovimientoTransaccion m WHERE m.IdTransaccion=t.IdTransaccion
                ) movimientos
                WHERE t.ClaveIdempotencia IS NOT NULL AND t.Estado='Completada'
                  AND t.TipoTransaccion IN ('Deposito','Retiro','Transferencia_Enviada')
                  AND movimientos.total<>CASE WHEN t.TipoTransaccion='Transferencia_Enviada' THEN 2 ELSE 1 END
            )
        """).one()
    assert (faltantes, descuadres, repetidos, efectos) == (0, 0, 0, 0)
    print("INTEGRIDAD", (faltantes, descuadres, repetidos, efectos), flush=True)


def _plan_numerador(motor, instante, nombre):
    with motor.connect() as conn:
        canal = conn.exec_driver_sql(
            "SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'"
        ).scalar_one()
    consultas = {
        "PLAN": text("""
            SELECT COALESCE(MAX(TRY_CONVERT(int,Secuencial)),0),
                   SUM(CAST(CASE WHEN Secuencial IS NULL OR LEN(Secuencial)<>6
                        OR Secuencial COLLATE Latin1_General_100_BIN2 LIKE '%[^0-9]%' THEN 1 ELSE 0 END AS bigint))
            FROM Transacciones.Transaccion WITH (UPDLOCK,HOLDLOCK) WHERE FechaSistema=:fecha
        """).bindparams(fecha=instante.date()),
        "PLAN_CLAVE": text("""
            SELECT t.IdTransaccion,t.NumeroComprobante,t.Estado,t.IdCuenta
            FROM Transacciones.Transaccion t WITH (UPDLOCK,HOLDLOCK)
            WHERE t.IdCanal=:canal AND (t.ClaveIdempotencia=:clave
                OR (t.ClaveIdempotencia IS NULL AND t.RegistroUnico=:clave))
        """).bindparams(canal=canal, clave="NOEXISTE0001"),
        "PLAN_CLAVE_NVARCHAR": text("""
            DECLARE @clave nvarchar(64)=N'NOEXISTE0001';
            SELECT t.IdTransaccion,t.NumeroComprobante,t.Estado,t.IdCuenta
            FROM Transacciones.Transaccion t WITH (UPDLOCK,HOLDLOCK)
            WHERE t.IdCanal=:canal AND (t.ClaveIdempotencia=@clave
                OR (t.ClaveIdempotencia IS NULL AND t.RegistroUnico=@clave))
        """).bindparams(canal=canal),
    }
    dbapi = motor.raw_connection()
    try:
        cursor = dbapi.cursor()
        cursor.execute("SET SHOWPLAN_TEXT ON")
        try:
            for etiqueta, consulta in consultas.items():
                sql = str(
                    consulta.compile(
                        dialect=motor.dialect, compile_kwargs={"literal_binds": True}
                    )
                )
                cursor.execute(sql)
                operaciones = []
                while True:
                    if cursor.description:
                        operaciones.extend(
                            fila[0].strip()
                            for fila in cursor
                            if "Index" in fila[0] or "Scan" in fila[0]
                        )
                    if not cursor.nextset():
                        break
                print(etiqueta, nombre, operaciones, flush=True)
        finally:
            cursor.execute("SET SHOWPLAN_TEXT OFF")
            cursor.close()
    finally:
        dbapi.close()
