"""Resolución y conciliación de tránsito en ambas bases SQL desechables."""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.modules.aprobaciones.servicio import Servicio, causa
from app.modules.caja import interbancarias_fin_dia
from app.modules.contabilidad import cierre_diario_repository as cierre
from app.modules.contabilidad.asientos import OperacionContable, generar_asiento
from app.modules.interbancarias import conciliacion_transito, finanzas, transito
from app.modules.interbancarias.aprobaciones import OPERACION_TRANSITO
from app.modules.interbancarias.recuperacion import Recuperador
from app.modules.transacciones import nucleo
from tests.integration.test_e7_interbancarias_infra_sql_local import _migrar
from tests.integration.test_e715_sql_local import (
    AGENCIA,
    APRUEBA,
    CSV,
    CTX,
    ORG,
    PREPARA,
    cuenta,
    habilitar,
    presentar,
    publicar,
    saldo,
)
from tests.integration.test_e715_sql_local import laboratorio as laboratorio_base

laboratorio = laboratorio_base
OTRO_OPERADOR = replace(
    PREPARA, sujeto="user_tib_segundo_operador", id_interno=PREPARA.id_interno + 7
)

pytestmark = pytest.mark.skipif(
    os.getenv("E7_TIB_SQL_LOCAL") != "1", reason="SQL Server local desechable"
)


@pytest.fixture(scope="module")
def entorno(laboratorio):
    servicio, instante = laboratorio
    servicio.registro.agregar(OPERACION_TRANSITO)
    for motor, migracion in (
        (servicio.cooperativa, "cooperativa/202612121590_interbancarias_transito"),
        (servicio.seguridad, "seguridad/202612121600_interbancarias_resolucion"),
    ):
        with motor.connect() as conn:
            base = conn.scalar(text("SELECT DB_NAME()"))
        assert base is not None
        for accion in ("up", "down", "up", "up"):
            _migrar(base, migracion, accion)
    verificadores = Path(__file__).resolve().parents[2] / "scripts/sql/verificacion"
    for motor, nombre in (
        (servicio.cooperativa, "e7_interbancarias_cooperativa.sql"),
        (servicio.seguridad, "e7_interbancarias_seguridad.sql"),
    ):
        with motor.connect() as conn:
            conn.exec_driver_sql(
                (verificadores / nombre).read_text(encoding="utf-8")
            ).close()
    with servicio.cooperativa.begin() as conn:
        conn.execute(
            text("""
        DECLARE @Banco int=(SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='19999895');
        DECLARE @Transito int=(SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='29999895');
        INSERT Transacciones.InterbancariaTransitoAuxiliar
          (IdOrganizacion,IdAgencia,VigenciaDesde,IdCuentaContable,LadoIngreso,ReferenciaRatificacion)
        VALUES (:org,:agencia,:fecha,@Transito,'CREDITO','QA ratificación exclusiva de laboratorio');
        INSERT Contabilidad.PlantillaAsiento
          (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
        SELECT 'QA_TIB_I06A',IdConceptoContable,Origen,IdTipoAsiento,'QA asignación',1,1,'20200101'
        FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='QA_TIB_ALTA';
        DECLARE @Asigna int=SCOPE_IDENTITY();
        INSERT Contabilidad.PlantillaAsiento
          (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
        SELECT 'QA_TIB_I06D',IdConceptoContable,Origen,IdTipoAsiento,'QA devolución',1,1,'20200101'
        FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='QA_TIB_ALTA';
        DECLARE @Devuelve int=SCOPE_IDENTITY();
        INSERT Contabilidad.PlantillaAsientoDetalle
          (IdPlantillaAsiento,Orden,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol,IdCuentaContable)
        VALUES (@Asigna,1,'DEBITO','PRINCIPAL','FIJA',NULL,@Transito),
               (@Asigna,2,'CREDITO','PRINCIPAL','PRODUCTO','CAPITAL',NULL),
               (@Devuelve,1,'DEBITO','PRINCIPAL','FIJA',NULL,@Transito),
               (@Devuelve,2,'CREDITO','PRINCIPAL','FIJA',NULL,@Banco);
        INSERT Transacciones.InterbancariaConfiguracion
           (IdOrganizacion,IdAgencia,Hito,VigenciaDesde,CodigoTipo,CodigoCanal,CodigoPlantilla)
        VALUES (:org,:agencia,'I06A','20200101','QA_TIB_C','SIS','QA_TIB_I06A'),
               (:org,:agencia,'I06D','20200101','QA_TIB_T','SIS','QA_TIB_I06D');
        """),
            {"org": ORG, "agencia": AGENCIA, "fecha": instante.date()},
        )
    return Servicio(
        servicio.seguridad,
        servicio.cooperativa,
        servicio.registro,
        lambda sujeto, org: (
            OTRO_OPERADOR
            if sujeto == OTRO_OPERADOR.sujeto
            else servicio.identidad_vigente(sujeto, org)
        ),
    ), instante


def crear_pendientes(servicio, prefijo, cantidad):
    habilitar(servicio, "true")
    contenido = CSV + b"".join(
        f"808080,5.00,QA,{prefijo}-{i}\r\n".encode() for i in range(cantidad)
    )
    lote = presentar(servicio, contenido)
    servicio.aprobar(APRUEBA, publicar(servicio, lote), None, CTX)
    with servicio.cooperativa.connect() as conn:
        filas = conn.execute(
            text("""
            SELECT IdRecibida,Estado FROM Transacciones.TransferenciaRecibida WHERE IdLote=:id ORDER BY IdRecibida
            """),
            {"id": lote},
        ).all()
        assert [fila.Estado for fila in filas] == ["EnTransito"] * cantidad
        return [fila.IdRecibida for fila in filas]


def solicitar(servicio, id_, clave, *, destino=None, actor=PREPARA, agencia=AGENCIA):
    peticion = {
        "cuenta": destino,
        "motivo": "QA devolución simulada" if destino is None else None,
        "referencia": "DEV-QA-1" if destino is None else None,
    }
    with servicio.cooperativa.begin() as conn:
        return transito.preparar(conn, actor, agencia, id_, clave, peticion)


def publicar_resolucion(servicio, id_):
    worker = Recuperador(servicio)
    for _ in range(50):
        if not worker.procesar_uno(ORG):
            break
    with servicio.seguridad.connect() as conn:
        solicitud = conn.scalar(
            text("""
            SELECT IdSolicitud FROM Seguridad.SolicitudAprobacion
            WHERE IdOrganizacion=:org AND CodigoTransaccion='TIB-RESOLUCION' AND IdObjetivo=:id
            """),
            {"org": ORG, "id": str(id_)},
        )
    assert solicitud is not None
    return solicitud


def relevar(servicio):
    with servicio.cooperativa.begin() as conn:
        conn.execute(
            text("""
            UPDATE Transacciones.InterbancariaTrabajo SET ProximaUtc=SYSUTCDATETIME()
            WHERE IdOrganizacion=:org AND Operacion='TIB-RESOLUCION' AND Estado='Pendiente'
            """),
            {"org": ORG},
        )
    worker = Recuperador(servicio)
    for _ in range(50):
        if not worker.procesar_uno(ORG):
            return


def test_carreras_efecto_unico_y_perdida_de_respuesta(entorno, monkeypatch):
    servicio, ahora = entorno
    monkeypatch.setattr(nucleo, "reloj", lambda _: ahora)
    primera, segunda = crear_pendientes(servicio, "FASE5-CARRERA", 2)
    a = cuenta(servicio, "960001", "Activa")
    b = cuenta(servicio, "960002", "Bloqueada")
    assert a and b
    with pytest.raises(HTTPException) as error:
        solicitar(servicio, primera, "sin-permiso", destino=a, actor=APRUEBA)
    assert error.value.status_code == 403
    with pytest.raises(HTTPException) as error:
        solicitar(
            servicio,
            primera,
            "fuera",
            destino=a,
            actor=replace(PREPARA, agencias=("002",)),
            agencia="002",
        )
    assert error.value.status_code == 404

    def competir(id_, destinos):
        barrera = Barrier(2)

        def intento(par):
            i, destino = par
            clave = f"compite-{i}"
            operador = (PREPARA, OTRO_OPERADOR)[i]
            barrera.wait(timeout=30)
            try:
                return (
                    clave,
                    destino,
                    operador,
                    solicitar(servicio, id_, clave, destino=destino, actor=operador),
                )
            except HTTPException as error:
                assert error.status_code == 409
                return None

        with ThreadPoolExecutor(2) as pool:
            ganado = [
                r for r in pool.map(intento, enumerate(destinos)) if r is not None
            ]
        [ganador] = ganado
        return ganador

    preparado = competir(primera, (a, b))
    clave, destino, operador, id_res = preparado
    assert (
        solicitar(servicio, primera, clave, destino=destino, actor=operador) == id_res
    )
    assert saldo(servicio, a) == saldo(servicio, b) == 100
    publicar_original = servicio.solicitar

    def perder_despues_del_commit(*args, **kwargs):
        publicar_original(*args, **kwargs)
        raise SQLAlchemyError("QA: no llegó la respuesta de SeguridadDB")

    with monkeypatch.context() as mp:
        mp.setattr(servicio, "solicitar", perder_despues_del_commit)
        id_solicitud = publicar_resolucion(servicio, id_res)
    relevar(servicio)
    assert publicar_resolucion(servicio, id_res) == id_solicitud
    with pytest.raises(HTTPException) as error:
        servicio.aprobar(operador, id_solicitud, None, CTX)
    assert causa(error.value)[0] == "APROBADOR_ES_SOLICITANTE"
    with monkeypatch.context() as mp:
        mp.setattr(
            servicio,
            "_terminar",
            Mock(side_effect=SQLAlchemyError("QA: caída después del commit")),
        )
        with pytest.raises(HTTPException) as error:
            servicio.aprobar(APRUEBA, id_solicitud, None, CTX)
        assert error.value.status_code == 503
    assert saldo(servicio, destino) == 105
    servicio.cooperativa.dispose()
    servicio.seguridad.dispose()
    assert servicio.conciliar(id_solicitud, ORG, CTX)
    assert servicio.ejecutar(id_solicitud, ORG, None, CTX)["estado"] == "Ejecutada"
    assert saldo(servicio, destino) == 105
    with pytest.raises(HTTPException) as error:
        solicitar(servicio, primera, "devuelve-tarde")
    assert error.value.status_code == 409

    _, otro_destino, _, otra_res = competir(segunda, (a, None))
    servicio.aprobar(APRUEBA, publicar_resolucion(servicio, otra_res), None, CTX)
    with servicio.cooperativa.connect() as conn:
        efectos = conn.execute(
            text("""
            SELECT r.Estado,e.Hito,e.IdTransaccion FROM Transacciones.TransferenciaRecibida r
            JOIN Transacciones.InterbancariaEfecto e ON e.IdRecibida=r.IdRecibida AND e.Etapa='Resolucion'
            WHERE r.IdRecibida IN (:primera,:segunda) ORDER BY r.IdRecibida
            """),
            {"primera": primera, "segunda": segunda},
        ).all()
    assert [(f.Estado, f.Hito) for f in efectos] == [
        ("Asignada", "I06A"),
        ("Devuelta", "I06D") if otro_destino is None else ("Asignada", "I06A"),
    ]
    if otro_destino is None:
        assert efectos[1].IdTransaccion is None


def test_cierre_de_cuenta_periodo_y_resolucion_posterior(entorno, monkeypatch):
    servicio, ahora = entorno
    monkeypatch.setattr(nucleo, "reloj", lambda _: ahora)
    (id_,) = crear_pendientes(servicio, "FASE5-CIERRE", 1)
    destino = cuenta(servicio, "960003", "Activa")
    assert destino
    id_res = solicitar(servicio, id_, "asigna", destino=destino)
    solicitud = publicar_resolucion(servicio, id_res)
    with monkeypatch.context() as mp:
        mp.setattr(finanzas.contabilidad, "periodo_abierto", lambda *_: False)
        with pytest.raises(HTTPException) as error:
            servicio.aprobar(APRUEBA, solicitud, None, CTX)
        assert error.value.status_code == 503
    with servicio.cooperativa.begin() as conn:
        assert (
            transito.buscar_recibida(conn, ORG, AGENCIA, id_)["Estado"] == "EnTransito"
        )
        conn.execute(
            text("""
            UPDATE Cuentas.Cuenta SET Estado='Cerrada',Saldo=0,SaldoRetenido=0,FechaCierre=SYSUTCDATETIME()
            WHERE IdCuenta=:id
            """),
            {"id": destino},
        )
    with pytest.raises(HTTPException) as error:
        servicio.ejecutar(solicitud, ORG, None, CTX)
    assert causa(error.value)[0] == transito.CUENTA_INVALIDA
    relevar(servicio)
    with servicio.cooperativa.connect() as conn:
        assert (
            transito.buscar_resolucion(conn, ORG, AGENCIA, id_res)["Estado"]
            == "Fallida"
        )

    id_dev = solicitar(servicio, id_, "devuelve-ahora")
    solicitud_dev = publicar_resolucion(servicio, id_dev)
    habilitar(servicio, "false")
    servicio.aprobar(APRUEBA, solicitud_dev, None, CTX)
    with servicio.cooperativa.begin() as conn:
        assert transito.buscar_recibida(conn, ORG, AGENCIA, id_)["Estado"] == "Devuelta"
    with pytest.raises(HTTPException) as error:
        solicitar(servicio, id_, "no-asignable", destino=destino)
    assert error.value.status_code == 409


def test_conciliacion_mismo_corte_y_auxiliar_compartido(entorno, monkeypatch):
    servicio, ahora = entorno
    monkeypatch.setattr(nucleo, "reloj", lambda _: ahora)
    (id_,) = crear_pendientes(servicio, "FASE5-ABIERTA", 1)
    with servicio.cooperativa.begin() as conn:
        assert conciliacion_transito.conciliar(conn, ORG, AGENCIA, ahora.date()) is None
        fecha = finanzas.fecha_operacion(conn)
        cierre.insertar_cierre(
            conn,
            {
                "id": fecha.id_dia,
                "actor": APRUEBA.id_interno,
                "numero_asientos": 0,
                "total_debitos": 0,
                "total_creditos": 0,
            },
        )
        # Un corte probado en una transacción reversible no impide montar después un movimiento ajeno.
        corte = conn.begin_nested()
        assert (
            conciliacion_transito.conciliar(conn, ORG, AGENCIA, ahora.date())
            == "Cuadrada"
        )
        corte.rollback()
        conn.rollback()
    with servicio.cooperativa.begin() as conn:
        fecha = finanzas.fecha_operacion(conn)
        asiento = generar_asiento(
            conn,
            OperacionContable(
                "QA_TIB_I05",
                "QA-AJENO-TIB",
                AGENCIA,
                fecha.id_dia,
                APRUEBA.id_interno,
                fecha.ahora,
                {"PRINCIPAL": Decimal(1)},
            ),
        )
        cierre.insertar_cierre(
            conn,
            {
                "id": fecha.id_dia,
                "actor": APRUEBA.id_interno,
                "numero_asientos": 0,
                "total_debitos": 0,
                "total_creditos": 0,
            },
        )
    monkeypatch.setattr(nucleo, "reloj", lambda _: ahora + timedelta(days=1))
    assert conciliacion_transito.nocturna(servicio.cooperativa, ORG) == (1, 1)
    assert conciliacion_transito.nocturna(servicio.cooperativa, ORG) == (0, 0)
    with servicio.cooperativa.connect() as conn:
        evidencia = conn.execute(
            text("""
            SELECT c.Resultado,c.Revision,c.Motivo,c.Diferencia,d.IdAsiento
            FROM Transacciones.InterbancariaTransitoConciliacion c
            JOIN Transacciones.InterbancariaTransitoDiferencia d ON d.IdConciliacion=c.IdConciliacion
            WHERE c.IdOrganizacion=:org AND c.IdAgencia=:agencia AND d.Codigo='MOVIMIENTO_AJENO'
            """),
            {"org": ORG, "agencia": AGENCIA},
        ).one()
        assert tuple(evidencia) == (
            "NoCertificable",
            "Pendiente",
            "AUXILIAR_COMPARTIDO",
            1,
            asiento,
        )
        assert (
            transito.buscar_recibida(conn, ORG, AGENCIA, id_)["Estado"] == "EnTransito"
        )
        [salida, entrada] = interbancarias_fin_dia.consultar(
            conn, ORG, AGENCIA, fecha.id_dia, fecha.fecha, True
        )
        assert salida.estado == "NO_DISPONIBLE"
        assert (entrada.estado, entrada.cantidad) == ("FALLIDO", 1)
        assert "no puede certificarse" in entrada.detalle
        # Simula una certificación previa al hallazgo sin editar el registro inmutable.
        monkeypatch.setattr(
            interbancarias_fin_dia,
            "_ENTRANTES",
            text("""
            SELECT Cantidad,Principal,IdCuentaContable,'Cuadrada' AS Resultado,0 AS Diferencia
            FROM Transacciones.InterbancariaTransitoConciliacion
            WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND IdFechaContable=:dia
            """),
        )
        _, entrada = interbancarias_fin_dia.consultar(
            conn, ORG, AGENCIA, fecha.id_dia, fecha.fecha, True
        )
        assert entrada.estado == "FALLIDO"
        assert "no puede certificarse" in entrada.detalle
