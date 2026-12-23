"""Reverso E7-08 contra la proyección ficticia de Caja, sin leer .env."""

import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, time
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from typing import cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text

from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo, Registro
from app.modules.aprobaciones.servicio import Servicio
from app.modules.caja import inventario
from app.modules.caja import repository as caja
from app.modules.caja.schemas import Desglose
from app.modules.caja.service import fecha_contable, saldo_esperado
from app.modules.contabilidad import cierre_diario
from app.modules.contabilidad import service as contabilidad
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.cuentas.service import activar_si_corresponde
from app.modules.parametros.schemas import CobroComision
from app.modules.transacciones import cobro_ventanilla, reversos
from app.modules.transacciones import repository as repo
from app.modules.transacciones.contabilidad_ventanilla import contabilizar_por_plantilla
from app.modules.transacciones.dependencias import DatosAsiento
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
    reservar_comprobante_ventanilla,
)
from tests.e7_jornadas import jornada_nueva
from tests.sesion import usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("E708_SQL_LOCAL") != "1",
    reason="Requiere la proyección ficticia E7 local",
)


@pytest.mark.parametrize(
    ("fallo_contable", "otro_dia", "comision", "rechazo", "retiro"),
    [
        (False, False, False, None, False),
        (True, False, False, None, False),
        (False, True, False, None, False),
        (False, False, True, None, False),
        (False, False, False, "SALDO_INSUFICIENTE_REVERSO", False),
        (False, True, False, "JORNADA_REQUERIDA", False),
        (False, False, False, "PIEZAS_INSUFICIENTES", False),
        (False, False, False, None, True),
    ],
)
def test_reverso_sql_ventanilla(
    monkeypatch, fallo_contable, otro_dia, comision, rechazo, retiro
):
    cierre_formal = os.getenv("E708_CIERRE_FORMAL_LOCAL") == "1"
    if cierre_formal and not (
        otro_dia and not fallo_contable and not comision and rechazo is None
    ):
        pytest.skip("El laboratorio desechable se reserva para el cierre formal.")
    cooperativa = (
        os.environ["E708_CIERRE_COOPERATIVA_LOCAL"]
        if cierre_formal
        else "CooperativaDB_E7_Actual_Lab"
    )
    seguridad_base = (
        os.environ["E708_CIERRE_SEGURIDAD_LOCAL"]
        if cierre_formal
        else "SeguridadDB_E7_Actual_Lab"
    )
    if cierre_formal:
        assert re.fullmatch(r"CooperativaDB_E708_Cierre_Lab_[0-9a-f]{10}", cooperativa)
        assert re.fullmatch(r"SeguridadDB_E708_Cierre_Lab_[0-9a-f]{10}", seguridad_base)

    def abrir(base):
        return pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
            f"DATABASE={base};Trusted_Connection=yes;"
            "Encrypt=yes;TrustServerCertificate=yes;",
            timeout=5,
        )

    motor = create_engine("mssql+pyodbc://", creator=lambda: abrir(cooperativa))
    seguridad = create_engine("mssql+pyodbc://", creator=lambda: abrir(seguridad_base))
    actor = Actor(
        "qa-e708",
        "org-e708",
        None,
        7,
        ("CAJERO",),
        frozenset({"trx-reversar"}),
        ("001",),
    )
    supervisor = Actor(
        "qa-e708-dos",
        actor.organizacion,
        None,
        9,
        ("SUPERVISOR",),
        frozenset({"trx-aprobar-reverso"}),
        ("001",),
    )
    identidades = {a.sujeto: a for a in (actor, supervisor)}

    def vigente(sujeto, organizacion):
        assert organizacion == actor.organizacion
        return identidades[sujeto]

    monkeypatch.setattr(identidad, "vigente", vigente)
    # D10: el reverso diferido vuelve a comprobar su bandera al aplicarse. El
    # laboratorio compartido la tiene apagada y no se modifica: se registra la
    # comprobación y se exige que haya ocurrido (test_d10_* cubre la bandera real).
    comprobadas: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        reversos,
        "verificar_funcion",
        lambda _conn, clave, _fecha, agencia: comprobadas.append((clave, agencia)),
    )
    operaciones = Registro()
    operaciones.agregar(reversos.OPERACION)
    cola = Servicio(seguridad, motor, operaciones, vigente)
    contexto = ContextoAuditoria()
    monto = Decimal(40)
    activacion = (
        not fallo_contable
        and not otro_dia
        and not comision
        and rechazo is None
        and not retiro
    )
    tipo_operacion = "Retiro" if retiro else "Deposito"
    saldo_inicial = Decimal(100 if retiro else 0)
    try:
        with motor.connect() as conn:
            assert conn.scalar(text("SELECT DB_NAME()")) == cooperativa
            assert (
                conn.scalar(
                    text(
                        "SELECT COUNT(*) FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA'"
                    )
                )
                == 1
            )
            conn.rollback()
            with conn.begin():
                conn.exec_driver_sql(
                    "EXEC sys.sp_set_session_context N'migration_database', ?",
                    (cooperativa,),
                )
                if cierre_formal:
                    conn.exec_driver_sql("""
                        UPDATE Caja.JornadasCaja SET Estado='CERRADA',
                            FechaHoraCierre=DATEADD(minute,1,FechaHoraApertura)
                        WHERE Estado='ABIERTA';
                        UPDATE c SET SaldoRetenido=r.SumaRetenciones
                        FROM Cuentas.Cuenta c
                        JOIN Cuentas.vw_RetenidoDescuadrado r ON r.IdCuenta=c.IdCuenta;
                    """)
                migraciones = (
                    Path(__file__).resolve().parents[2] / "migrations/cooperativa"
                )
                for archivo in (
                    "202612031630_e708_movimiento_caja_denominacion.up.sql",
                    "202612031650_e708_inventario_jornada.up.sql",
                ):
                    conn.exec_driver_sql(
                        (migraciones / archivo).read_text(encoding="utf-8")
                    )
                denominacion = conn.execute(
                    text("""
                    SELECT TOP (1) IdDenominacion FROM Catalogo.Denominacion
                    WHERE Valor=10 ORDER BY IdDenominacion
                """)
                ).scalar_one()
                pieza_reverso, cantidad_reverso = denominacion, 4
                if rechazo == "PIEZAS_INSUFICIENTES":
                    pieza_reverso = conn.execute(
                        text("""
                        SET NOCOUNT ON;
                        IF NOT EXISTS (SELECT 1 FROM Catalogo.Denominacion WHERE Valor=5 AND Estado='A')
                            INSERT Catalogo.Denominacion(TipoPieza,Valor,Descripcion,Estado,FechaRegistro)
                            VALUES ('Billete',5,'Pieza ficticia para prueba E7-08','A',SYSDATETIME());
                        SELECT TOP (1) IdDenominacion FROM Catalogo.Denominacion
                        WHERE Valor=5 AND Estado='A' ORDER BY IdDenominacion
                    """)
                    ).scalar_one()
                    cantidad_reverso = 8

                def jornada_con_piezas() -> int:
                    jornada = jornada_nueva(conn, 7, Decimal(500))
                    dotacion_inicial = conn.execute(
                        text(
                            "SELECT IdDotacionCaja FROM Caja.DotacionesCaja WHERE IdJornadaCaja=:jornada"
                        ),
                        {"jornada": jornada},
                    ).scalar_one()
                    conn.execute(
                        text("""
                            INSERT Caja.DotacionCajaDenominacion(IdDotacionCaja,IdDenominacion,Cantidad)
                            VALUES (:dotacion,:denominacion,50)
                        """),
                        {"dotacion": dotacion_inicial, "denominacion": denominacion},
                    )
                    inventario.iniciar(conn, jornada, dotacion_inicial)
                    return jornada

                # Una corrida previa del caso de otro día puede dejar una
                # jornada ficticia con apertura posterior al reloj del servidor.
                conn.exec_driver_sql("""
                    UPDATE Caja.JornadasCaja
                    SET Estado='CERRADA',FechaHoraCierre=DATEADD(second,1,FechaHoraApertura)
                    WHERE IdUsuario=7 AND Estado='ABIERTA' AND FechaHoraApertura>SYSDATETIME();
                """)
                cuenta = conn.execute(
                    text("""
                        SET NOCOUNT ON;
                        DECLARE @cuenta table (IdCuenta bigint NOT NULL);
                        INSERT Cuentas.Cuenta (
                            NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,Estado,CreadoPor,MontoAperturaAplicado,Saldo
                        )
                        OUTPUT inserted.IdCuenta INTO @cuenta
                        SELECT :numero,IdCliente,IdAgencia,IdProducto,IdSubProducto,:estado,CreadoPor,20,:saldo
                        FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA';
                        SELECT IdCuenta FROM @cuenta;
                    """),
                    {
                        "numero": f"E708-{uuid4().hex[:12]}",
                        "estado": "PendienteDeposito" if activacion else "Activa",
                        "saldo": saldo_inicial,
                    },
                ).scalar_one()
                if activacion:
                    assert activar_si_corresponde(conn, cuenta, monto, 7)
                jornada_original = jornada_con_piezas()
                hoy = ahora_ecuador()
                if cierre_formal:
                    dia_anterior = conn.execute(
                        text("""
                        DECLARE @ultimo date = (
                            SELECT MAX(f.Fecha) FROM Contabilidad.CierreDiario AS c
                            JOIN Contabilidad.FechaContable AS f ON f.IdFechaContable=c.IdFechaContable
                        );
                        IF @ultimo IS NULL
                            SELECT MAX(Fecha) FROM Contabilidad.FechaContable
                            WHERE Fecha<:fecha AND EsDiaContable=1;
                        ELSE
                            SELECT MIN(Fecha) FROM Contabilidad.FechaContable
                            WHERE Fecha>@ultimo AND EsDiaContable=1;
                    """),
                        {"fecha": hoy.date()},
                    ).scalar_one()
                    assert dia_anterior is not None, (
                        "El laboratorio necesita un día anterior abierto"
                    )
                else:
                    dia_anterior = conn.execute(
                        text("""
                            SELECT f.Fecha FROM Contabilidad.FechaContable AS f
                            JOIN Contabilidad.PeriodoContable AS p
                              ON p.Anio=YEAR(f.Fecha) AND p.Mes=MONTH(f.Fecha)
                            WHERE f.EsDiaContable=1 AND p.Estado='ABIERTO'
                              AND NOT EXISTS (SELECT 1 FROM Contabilidad.CierreDiario AS c
                                              WHERE c.IdFechaContable=f.IdFechaContable)
                            ORDER BY f.Fecha DESC OFFSET :posteriores ROWS FETCH NEXT 1 ROW ONLY
                        """),
                        {"posteriores": int(otro_dia)},
                    ).scalar_one_or_none()
                    assert dia_anterior is not None, (
                        "Faltan días contables abiertos en el laboratorio"
                    )
                hoy = datetime.combine(dia_anterior, time(10))
                conn.execute(
                    text("""
                        UPDATE Caja.JornadasCaja SET FechaHoraApertura=:apertura
                        WHERE IdJornadaCaja=:jornada
                    """),
                    {"apertura": hoy, "jornada": jornada_original},
                )
                monkeypatch.setattr(reversos, "ahora_ecuador", lambda: hoy)
                monkeypatch.setattr(contabilidad, "ahora_ecuador", lambda: hoy)
                id_fecha = fecha_contable(conn, hoy)
                canal = conn.scalar(
                    text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT'")
                )
                assert bloquear_numeracion(conn)
                numero = numerar_transaccion(
                    conn,
                    hoy,
                    "VEN",
                    "010000" if retiro else "210000",
                    reservar_comprobante_ventanilla(conn, "001", canal),
                )
                original = repo.insertar_transaccion(
                    conn,
                    {
                        "numero_comprobante": numero.numero_comprobante,
                        "secuencial": numero.secuencial,
                        "registro_unico": uuid4().hex[:12].upper(),
                        "numero_autorizacion": None,
                        "codigo_procesamiento": numero.codigo_procesamiento,
                        "stan": numero.stan,
                        "rrn": numero.rrn,
                        "mti": "0200",
                        "tipo_operacion": "Normal",
                        "tipo_transaccion": tipo_operacion,
                        "id_cuenta": cuenta,
                        "id_cuenta_destino": None,
                        "id_canal": canal,
                        "id_agencia": "001",
                        "id_jornada": jornada_original,
                        "id_relacionada": None,
                        "monto": monto,
                        "codigo_pais": "ECU",
                        "codigo_respuesta": "00",
                        "ip": "127.0.0.1",
                        "estado": "Completada",
                        "creado_por": 7,
                        "id_fecha_contable": id_fecha,
                        "fecha_hora": hoy,
                    },
                )
                repo.aplicar_movimiento_cuenta(
                    conn,
                    original,
                    cuenta,
                    "D" if retiro else "C",
                    None,
                    monto,
                    id_fecha,
                )
                asiento = contabilizar_por_plantilla(
                    conn,
                    DatosAsiento(
                        original, tipo_operacion, "Normal", monto, "001", id_fecha
                    ),
                    "CAJA_RETIRO" if retiro else "CAJA_DEPOSITO",
                )
                tipo = repo.id_tipo_movimiento_caja(
                    conn, tipo_operacion.upper(), "E" if retiro else "I"
                )
                assert tipo is not None
                repo.insertar_movimiento_caja(
                    conn,
                    original,
                    jornada_original,
                    "001",
                    tipo,
                    monto,
                    None,
                    asiento,
                    id_fecha,
                    f'[{{"IdDenominacion":{denominacion},"Cantidad":4}}]',
                )
                id_cobro = None
                if comision:
                    semilla = (
                        Path(__file__).resolve().parents[1]
                        / "sql/e7_comisiones_semilla_local.sql"
                    )
                    id_comision = conn.scalar(
                        text(semilla.read_text(encoding="ascii")),
                        {"codigo": "E" + uuid4().hex[:9]},
                    )
                    cobro_ventanilla.registrar(
                        conn,
                        original,
                        [
                            CobroComision(
                                id_comision=id_comision,
                                monto_base=monto,
                                monto_cobrar=Decimal(2),
                                id_exoneracion=None,
                            )
                        ],
                    )
                    id_cobro = conn.scalar(
                        text(
                            "SELECT IdTransaccionCobro FROM Transacciones.TransaccionComision WHERE IdTransaccion=:id"
                        ),
                        {"id": original},
                    )
                    assert (
                        conn.scalar(
                            text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                            {"id": cuenta},
                        )
                        == monto - 2
                    )
                jornada_actual = jornada_con_piezas()
                conn.execute(
                    text(
                        "UPDATE Caja.JornadasCaja SET FechaHoraApertura=:fecha WHERE IdJornadaCaja=:id"
                    ),
                    {"fecha": hoy, "id": jornada_actual},
                )
                fecha_reverso = id_fecha
                if otro_dia:
                    fecha_reverso, dia = conn.execute(
                        text("""
                            SELECT TOP (1) IdFechaContable, Fecha FROM Contabilidad.FechaContable
                            WHERE Fecha>(SELECT Fecha FROM Contabilidad.FechaContable WHERE IdFechaContable=:id)
                              AND EsDiaContable=1 ORDER BY Fecha
                        """),
                        {"id": id_fecha},
                    ).one()
                    instante = datetime.combine(dia, time(10))
                    conn.execute(
                        text(
                            "UPDATE Caja.JornadasCaja SET FechaHoraApertura=:fecha WHERE IdJornadaCaja=:id"
                        ),
                        {"fecha": instante, "id": jornada_actual},
                    )
                    monkeypatch.setattr(reversos, "ahora_ecuador", lambda: instante)
                    monkeypatch.setattr(contabilidad, "ahora_ecuador", lambda: instante)
                    if cierre_formal:
                        monkeypatch.setattr(
                            cierre_diario, "ahora_ecuador", lambda: instante
                        )
                if rechazo == "SALDO_INSUFICIENTE_REVERSO":
                    conn.execute(
                        text(
                            "UPDATE Cuentas.Cuenta SET SaldoRetenido=:monto WHERE IdCuenta=:id"
                        ),
                        {"monto": monto, "id": cuenta},
                    )
                if rechazo == "JORNADA_REQUERIDA":
                    conn.execute(
                        text("""
                            UPDATE Caja.JornadasCaja SET Estado='CERRADA',
                                FechaHoraCierre=DATEADD(minute,1,FechaHoraApertura)
                            WHERE IdJornadaCaja=:id
                        """),
                        {"id": jornada_actual},
                    )
            registro_cierre = None
            asientos_cerrados = None
            lineas_cerradas = None
            consultar_asientos = text("""
                SELECT IdAsientoContable,NumeroAsiento,FechaAsiento,FechaSistema,
                       IdTipoAsiento,Origen,Concepto,TotalDebito,TotalCredito,
                       IdAsientoReversion,IdUsuarioCreacion,IdAgencia,
                       IdConceptoContable,IdFechaContable,IdPlantillaAsiento,
                       ClaveEventoContable,HuellaEventoContable,IdTransaccion,
                       CASE WHEN IdAsientoContable=:original
                            THEN 'ORIGINAL_DE_REVERSO' ELSE Estado END AS Estado
                FROM Contabilidad.AsientoContable
                WHERE IdFechaContable=:id ORDER BY IdAsientoContable
            """)
            consultar_lineas = text("""
                SELECT m.*
                FROM Contabilidad.MovimientosContables AS m
                JOIN Contabilidad.AsientoContable AS a
                    ON a.IdAsientoContable=m.IdAsientoContable
                WHERE a.IdFechaContable=:id
                ORDER BY m.IdMovimientoContable
            """)
            if cierre_formal:
                with motor.connect() as cierre_conn:
                    registro_cierre = cierre_diario.cerrar(
                        cierre_conn,
                        usuario_con_roles("CONTADOR"),
                        9,
                        "127.0.0.1",
                        hoy.date(),
                    )
                    assert registro_cierre["estado"] == "CERRADO"
                    assert registro_cierre["id_fecha_contable"] == id_fecha
                    asientos_cerrados = cierre_conn.execute(
                        consultar_asientos, {"id": id_fecha, "original": asiento}
                    ).all()
                    lineas_cerradas = cierre_conn.execute(
                        consultar_lineas, {"id": id_fecha}
                    ).all()
                    assert asientos_cerrados and lineas_cerradas
            objetivo = Objetivo("Transaccion", str(original), "001")
            contenido = reversos.PropuestaReverso(
                motivo="Prueba ficticia",
                desglose=[
                    Desglose.model_validate(
                        {"idDenominacion": pieza_reverso, "cantidad": cantidad_reverso}
                    )
                ],
                id_solicitante=7,
                organizacion=actor.organizacion,
                ip="127.0.0.1",
            ).model_dump()
            if rechazo is not None:
                with pytest.raises(HTTPException, match=rechazo) as error:
                    cola.solicitar(
                        actor,
                        reversos.CODIGO,
                        objetivo,
                        contenido,
                        hoy.date(),
                        contexto,
                    )
                assert error.value.status_code == 409
                assert not repo.existe_reverso(conn, original)
                assert inventario.existencias(conn, jornada_actual) == {
                    denominacion: 50
                }
                return
            barrera = Barrier(2)

            def solicitar():
                barrera.wait(timeout=5)
                try:
                    return cola.solicitar(
                        actor,
                        reversos.CODIGO,
                        objetivo,
                        contenido,
                        hoy.date(),
                        contexto,
                    )
                except HTTPException as error:
                    assert error.status_code == 409
                    assert (
                        cast(dict[str, str], error.detail)["code"]
                        == "SOLICITUD_YA_PENDIENTE"
                    )
                    return None

            with ThreadPoolExecutor(max_workers=2) as pool:
                intentos = [pool.submit(solicitar) for _ in range(2)]
                (id_solicitud,) = [
                    identificador
                    for f in intentos
                    if (identificador := f.result(timeout=20)) is not None
                ]
            with pytest.raises(HTTPException, match="APROBADOR_ES_SOLICITANTE"):
                cola.aprobar(actor, id_solicitud, None, contexto)
            with pytest.raises(HTTPException, match="SIN_PERMISO"):
                cola.aprobar(
                    replace(supervisor, permisos=frozenset()),
                    id_solicitud,
                    None,
                    contexto,
                )
            assert not repo.existe_reverso(conn, original)
            conn.rollback()
            if fallo_contable:

                def fallar(conn, *args, **kwargs):
                    conn.exec_driver_sql("THROW 57751, 'Fallo contable de prueba.', 1")

                monkeypatch.setattr(reversos, "reversar_asientos_transaccion", fallar)
                with pytest.raises(
                    HTTPException, match="APROBACION_PENDIENTE_RECUPERACION"
                ):
                    cola.aprobar(supervisor, id_solicitud, None, contexto)
                assert (
                    conn.scalar(
                        text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                        {"id": cuenta},
                    )
                    == monto
                )
                assert not repo.existe_reverso(conn, original)
                assert inventario.existencias(conn, jornada_actual) == {
                    denominacion: 50
                }
                assert (
                    conn.scalar(
                        text("""
                            SELECT COUNT(*) FROM Auditoria.EventoPendiente
                            WHERE CodigoEvento IN ('REVERSAR_TRANSACCION','TRX_REVERSO_APLICADO')
                              AND JSON_VALUE(Contenido,'$.idSolicitud')=:id
                        """),
                        {"id": str(id_solicitud)},
                    )
                    == 0
                )
            else:
                aprobaciones = Barrier(2)

                def aprobar():
                    aprobaciones.wait(timeout=5)
                    try:
                        return cola.aprobar(supervisor, id_solicitud, None, contexto)[
                            "estado"
                        ]
                    except HTTPException as error:
                        assert error.status_code == 409
                        return None

                with ThreadPoolExecutor(max_workers=2) as pool:
                    resultados = [pool.submit(aprobar) for _ in range(2)]
                    estados = [f.result(timeout=20) for f in resultados]
                assert estados.count("Ejecutada") >= 1
                assert (
                    conn.scalar(
                        text("""
                            SELECT COUNT(*) FROM Transacciones.Transaccion
                            WHERE IdTransaccionRelacionada=:id AND TipoOperacion='Reverso'
                        """),
                        {"id": original},
                    )
                    == 1
                )
                conn.rollback()
                with pytest.raises(HTTPException, match="SOLICITUD_NO_PENDIENTE"):
                    cola.aprobar(supervisor, id_solicitud, None, contexto)
                assert (
                    cola.ejecutar(
                        id_solicitud, actor.organizacion, supervisor, contexto
                    )["estado"]
                    == "Ejecutada"
                )
                assert ("FUNCION_TRANSACCION_REVERSO", "001") in comprobadas
                with pytest.raises(HTTPException, match="YA_REVERSADA"):
                    cola.solicitar(
                        actor,
                        reversos.CODIGO,
                        objetivo,
                        contenido,
                        hoy.date(),
                        contexto,
                    )
                assert (
                    conn.scalar(
                        text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                        {"id": cuenta},
                    )
                    == saldo_inicial
                )
                if activacion:
                    assert conn.execute(
                        text(
                            "SELECT Estado,FechaActivacion FROM Cuentas.Cuenta WHERE IdCuenta=:id"
                        ),
                        {"id": cuenta},
                    ).one() == ("PendienteDeposito", None)
                    assert conn.execute(
                        text("""
                            SELECT EstadoAnterior,EstadoActual
                            FROM Cuentas.CuentaEvento
                            WHERE IdCuenta=:id AND TipoEvento='ReversoActivacion'
                        """),
                        {"id": cuenta},
                    ).one() == ("Activa", "PendienteDeposito")
                if id_cobro is not None:
                    assert conn.execute(
                        text("""
                            SELECT m.TipoMovimiento,m.Monto, a.IdAsientoReversion
                            FROM Transacciones.Transaccion t
                            JOIN Cuentas.MovimientoTransaccion m ON m.IdTransaccion=t.IdTransaccion
                            JOIN Contabilidad.AsientoContable a ON a.IdTransaccion=t.IdTransaccion
                            WHERE t.IdTransaccionRelacionada=:id AND t.TipoOperacion='Reverso'
                        """),
                        {"id": id_cobro},
                    ).one()[:2] == ("C", Decimal(2))
                assert conn.execute(
                    text("""
                        SELECT t.IdJornadaCaja,t.IdFechaContable,t.MTI,a.IdAsientoReversion,
                               t.MotivoReverso
                        FROM Transacciones.Transaccion t JOIN Contabilidad.AsientoContable a
                          ON a.IdTransaccion=t.IdTransaccion
                        WHERE t.IdSolicitud=:solicitud AND t.IdTransaccionRelacionada=:original
                    """),
                    {"solicitud": id_solicitud, "original": original},
                ).one() == (
                    jornada_actual,
                    fecha_reverso,
                    "0400",
                    asiento,
                    "Prueba ficticia",
                )
                assert conn.execute(
                    text("""
                        SELECT IdJornadaCaja,IdFechaContable,Estado
                        FROM Transacciones.Transaccion WHERE IdTransaccion=:id
                    """),
                    {"id": original},
                ).one() == (jornada_original, id_fecha, "Reversada")
                totales = caja.calcular_totales(conn, jornada_actual)
                assert totales is not None
                assert totales["TotalRetiros" if retiro else "TotalDepositos"] == -monto
                valor_pieza = conn.scalar(
                    text(
                        "SELECT Valor FROM Catalogo.Denominacion WHERE IdDenominacion=:id"
                    ),
                    {"id": denominacion},
                )
                assert saldo_esperado(totales) == sum(
                    cantidad * valor_pieza
                    for cantidad in inventario.existencias(
                        conn, jornada_actual
                    ).values()
                )
                assert conn.execute(
                    text("""
                        SELECT SUM(CASE WHEN m.TipoMovimiento='DEBITO' THEN m.Monto ELSE 0 END)
                             - SUM(CASE WHEN m.TipoMovimiento='CREDITO' THEN m.Monto ELSE 0 END),
                               COUNT(*)
                        FROM Contabilidad.MovimientosContables m
                        JOIN Transacciones.Transaccion t ON t.IdTransaccion=m.IdTransaccion
                        WHERE t.IdSolicitud=:solicitud
                    """),
                    {"solicitud": id_solicitud},
                ).one() == (Decimal(0), 2)
                assert inventario.existencias(conn, jornada_actual) == {
                    denominacion: 54 if retiro else 46
                }
                assert inventario.existencias(conn, jornada_original) == {
                    denominacion: 46 if retiro else 54
                }
                if registro_cierre is not None:
                    # E4-01 exige marcar el original; ninguna otra columna
                    # del encabezado ni las partidas del día cerrado cambian.
                    assert (
                        conn.scalar(
                            text("""
                            SELECT Estado FROM Contabilidad.AsientoContable
                            WHERE IdAsientoContable=:id
                        """),
                            {"id": asiento},
                        )
                        == "REVERSADO"
                    )
                    assert (
                        conn.execute(
                            consultar_asientos, {"id": id_fecha, "original": asiento}
                        ).all()
                        == asientos_cerrados
                    )
                    assert (
                        conn.execute(consultar_lineas, {"id": id_fecha}).all()
                        == lineas_cerradas
                    )
                    assert conn.execute(
                        text("""
                        SELECT Estado,NumeroAsientos,TotalDebitos,TotalCreditos
                        FROM Contabilidad.CierreDiario WHERE IdFechaContable=:id
                    """),
                        {"id": id_fecha},
                    ).one() == (
                        "CERRADO",
                        registro_cierre["numero_asientos"],
                        registro_cierre["total_debitos"],
                        registro_cierre["total_creditos"],
                    )
                consulta_eventos = text("""
                    SELECT COUNT(*) FROM Auditoria.EventoPendiente
                    WHERE CodigoEvento=:codigo AND JSON_VALUE(Contenido,'$.idSolicitud')=:id
                """)
                assert (
                    conn.scalar(
                        consulta_eventos,
                        {"codigo": "TRX_REVERSO_APLICADO", "id": str(id_solicitud)},
                    )
                    == 1
                )
                # E8-09 cuenta los reversos por el operador que los pidió.
                assert conn.execute(
                    text("""
                        SELECT JSON_VALUE(Contenido,'$.idInterno'),
                               JSON_VALUE(Contenido,'$.idObjetivo'),
                               JSON_VALUE(Contenido,'$.resultado')
                        FROM Auditoria.EventoPendiente
                        WHERE CodigoEvento='REVERSAR_TRANSACCION'
                          AND JSON_VALUE(Contenido,'$.idSolicitud')=:id
                    """),
                    {"id": str(id_solicitud)},
                ).one() == (str(actor.id_interno), str(original), "Exitoso")
                with seguridad.connect() as seg:
                    assert (
                        seg.scalar(
                            consulta_eventos,
                            {
                                "codigo": "TRX_REVERSO_SOLICITADO",
                                "id": str(id_solicitud),
                            },
                        )
                        == 1
                    )
    finally:
        motor.dispose()
        seguridad.dispose()
