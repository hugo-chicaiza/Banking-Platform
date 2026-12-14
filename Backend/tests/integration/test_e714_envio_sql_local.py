"""Fase 3 · Resultados y conciliación en las copias SQL desechables."""

import csv
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.modules.contabilidad import cierre_diario_repository as cierre
from app.modules.contabilidad import repository as conta
from app.modules.contabilidad.asientos import ErrorContable
from app.modules.interbancarias import finanzas, lotes, ordenes, resultados, seguimiento
from app.modules.interbancarias.contratos import ResultadoOrden
from app.modules.transacciones import nucleo
from tests.integration.test_e7_interbancarias_infra_sql_local import _migrar
from tests.integration.test_e714_sql_local import (
    AGENCIA,
    CREA,
    CTX,
    DECIDE,
    ORG,
    _alta,
    _ciclo,
    _laboratorio,
    _saldo,
    _solicitud,
)
from tests.integration.test_e714_sql_local import caso as caso_base

caso = caso_base

pytestmark = pytest.mark.skipif(
    os.getenv("E7_TIB_SQL_LOCAL") != "1", reason="SQL Server local desechable"
)

OPERA = replace(DECIDE, permisos=lotes.OPERAR)
RECHAZO = ResultadoOrden(resultado="Rechazada", motivo="QA-RECHAZO")
CONFIRMA = ResultadoOrden(resultado="Confirmada", referencia="QA-LIQUIDACION")


@pytest.fixture(scope="module")
def laboratorio():
    with _laboratorio(envio=True) as entorno:
        servicio, _ = entorno
        scripts = Path(__file__).resolve().parents[2] / "scripts/sql/verificacion"
        for base, archivo in (
            (servicio.cooperativa, "e7_interbancarias_cooperativa.sql"),
            (servicio.seguridad, "e7_interbancarias_seguridad.sql"),
        ):
            with base.connect() as conn:
                conn.exec_driver_sql(
                    (scripts / archivo).read_text(encoding="utf-8")
                ).close()
        yield entorno


def configurar(conn, fecha):
    banco = conta.insertar_cuenta(
        conn,
        {
            "codigo": "19999897",
            "nombre": "QA banco",
            "naturaleza": "DEUDORA",
            "id_superior": None,
            "imputable": 1,
            "valuacion": 0,
        },
    )
    conn.execute(
        text("""
        DECLARE @Aux int=(SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='29999896');
        DECLARE @Plantilla int;
        INSERT Contabilidad.PlantillaAsiento
            (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
        SELECT 'QA_TIB_LIQUIDA',IdConceptoContable,Origen,IdTipoAsiento,'QA liquida',1,1,'20200101'
        FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='QA_TIB_ALTA';
        SET @Plantilla=SCOPE_IDENTITY();
        INSERT Contabilidad.PlantillaAsientoDetalle
            (IdPlantillaAsiento,Orden,TipoMovimiento,ComponenteImporte,OrigenCuenta,IdCuentaContable)
        VALUES (@Plantilla,1,'DEBITO','PRINCIPAL','FIJA',@Aux),
               (@Plantilla,2,'CREDITO','PRINCIPAL','FIJA',:banco);
        UPDATE Transacciones.InterbancariaConfiguracion SET CodigoPlantilla='QA_TIB_LIQUIDA'
        WHERE Hito='I02' AND IdOrganizacion=:org AND IdAgencia=:agencia;
        INSERT Transacciones.InterbancariaAuxiliar VALUES (:org,:agencia,@Aux,:fecha);
        INSERT Catalogo.InterbancariaMotivoRechazo VALUES ('QA-RECHAZO',N'Motivo sintético',1);
        INSERT Parametros.ParametroValor(IdParametro,Valor,VigenciaDesde)
        SELECT IdParametro,'["09:00","09:30"]',:fecha FROM Parametros.Parametro WHERE Clave='TIB_HORA_CORTE';
        """),
        {"org": ORG, "agencia": AGENCIA, "fecha": fecha, "banco": banco},
    )


def aprobar(servicio, orden, fecha_utc):
    _ciclo(servicio)
    servicio.aprobar(DECIDE, _solicitud(servicio, orden), None, CTX)
    with servicio.cooperativa.begin() as conn:
        # El calendario sintético puede diferir del reloj real de SYSUTCDATETIME.
        conn.execute(
            text("""
            INSERT Transacciones.InterbancariaEvento
              (IdOrganizacion,IdAgencia,TipoObjetivo,IdObjetivo,Evento,EstadoAnterior,EstadoNuevo,Actor,FechaUtc)
            VALUES (:org,:agencia,'ORDEN',:id,'TIB_ORDEN_ESTADO','Creada','Aprobada','sistema',:fecha)
            """),
            {"org": ORG, "agencia": AGENCIA, "id": orden.id_orden, "fecha": fecha_utc},
        )


def solicitud(servicio, id_orden, clave, datos):
    with servicio.cooperativa.begin() as conn:
        return resultados.solicitar(conn, OPERA, AGENCIA, id_orden, clave, datos)


def test_lote_resultados_recuperables_y_conciliacion(caso, laboratorio, monkeypatch):
    servicio, datos = caso
    _, instante = laboratorio
    corte = (instante - timedelta(hours=1)).replace(tzinfo=lotes.ECUADOR)
    with pytest.raises(HTTPException):
        _alta(servicio, datos.model_copy(update={"monto": Decimal(10)}))
    with servicio.cooperativa.begin() as conn:
        configurar(conn, instante.date())
    original = datos.model_copy(
        update={
            "monto": Decimal(10),
            "nombre_beneficiario": "=2+2",
            "concepto": "trámite, segunda línea",
        }
    )
    rechazada = _alta(servicio, original)
    confirmable = _alta(servicio, original)
    confirmada = _alta(servicio, original)
    creada = _alta(servicio, original)
    assert _saldo(servicio, datos) == 60
    id_rechazo = rechazada.id_orden
    id_confirmable = confirmable.id_orden
    id_confirmada = confirmada.id_orden
    assert id_rechazo and id_confirmable and id_confirmada and creada.id_orden
    for aprobada in (rechazada, confirmable, confirmada):
        aprobar(
            servicio,
            aprobada,
            seguimiento.utc(corte.replace(tzinfo=None) - timedelta(minutes=1)),
        )

    with servicio.cooperativa.begin() as conn:
        assert seguimiento.recordatorios(conn, ORG) == 3
        assert seguimiento.recordatorios(conn, ORG) == 0
        dia = cierre.dia_por_fecha(conn, instante.date())
        assert dia is not None
        assert seguimiento.pendientes_envio(conn, ORG, AGENCIA, dia) == 3
        with pytest.raises(HTTPException) as error:
            lotes.generar(conn, replace(OPERA, agencias=("002",)), "002", "otra", corte)
        assert error.value.status_code == 409
        conn.execute(
            text("""
            UPDATE v SET Valor='false' FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
            WHERE p.Clave='FUNCION_INTERBANCARIA_SALIDA'
            """)
        )
    barrera_lote = Barrier(2)
    clave_lote = uuid4().hex

    def generar(_):
        barrera_lote.wait(timeout=30)
        with servicio.cooperativa.begin() as conn:
            return lotes.generar(conn, OPERA, AGENCIA, clave_lote, corte)

    with ThreadPoolExecutor(2) as ejecutor:
        primero, segundo = list(ejecutor.map(generar, range(2)))
    assert primero == segundo and primero.cantidad == 3 and primero.monto_total == 30

    with servicio.cooperativa.begin() as conn:
        meta, archivo = lotes.descargar(conn, OPERA, AGENCIA, primero.id_lote)
        assert hashlib.sha256(archivo).hexdigest() == meta.sha256
        contenido = list(csv.DictReader(StringIO(archivo.decode())))
        assert [int(f["orden"]) for f in contenido] == sorted(
            [id_rechazo, id_confirmable, id_confirmada]
        )
        assert all(
            f["beneficiario"] == "'=2+2" and f["monto"] == "10.00" for f in contenido
        )
        assert seguimiento.pendientes_envio(conn, ORG, AGENCIA, dia) == 0
        with pytest.raises(HTTPException) as error:
            lotes.descargar(conn, CREA, AGENCIA, primero.id_lote)
        assert error.value.status_code == 403
        otra = replace(OPERA, agencias=("002",))
        with pytest.raises(HTTPException) as error:
            lotes.descargar(conn, otra, "002", primero.id_lote)
        assert error.value.status_code == 404
    with pytest.raises(SQLAlchemyError), servicio.cooperativa.begin() as conn:
        conn.execute(
            text(
                "UPDATE Transacciones.LoteInterbancario SET Cantidad=1 WHERE IdLote=:id"
            ),
            {"id": primero.id_lote},
        )
    with pytest.raises(HTTPException) as error:
        solicitud(
            servicio,
            id_rechazo,
            "invalido",
            ResultadoOrden(resultado="Rechazada", motivo="QA-NO-EXISTE"),
        )
    assert error.value.status_code == 422

    barrera_resultado = Barrier(2)

    def reservar(par):
        clave, resultado = par
        barrera_resultado.wait(timeout=30)
        try:
            return (
                clave,
                resultado,
                solicitud(servicio, id_confirmable, clave, resultado).estado,
            )
        except HTTPException as error:
            return clave, resultado, error.status_code

    with ThreadPoolExecutor(2) as ejecutor:
        salidas = list(
            ejecutor.map(reservar, (("aceptar", CONFIRMA), ("rechazar", RECHAZO)))
        )
    assert {s[2] for s in salidas} == {"Pendiente", 409}
    clave, elegido, _ = next(s for s in salidas if s[2] == "Pendiente")
    assert solicitud(servicio, id_confirmable, clave, elegido).estado == "Pendiente"
    assert solicitud(servicio, id_rechazo, "rechazo", RECHAZO).estado == "Pendiente"
    assert (
        solicitud(servicio, id_confirmada, "confirma", CONFIRMA).estado == "Pendiente"
    )

    with pytest.raises(SQLAlchemyError), servicio.cooperativa.begin() as conn:
        conn.execute(
            text("DELETE Transacciones.InterbancariaResultado WHERE IdOrden=:id"),
            {"id": id_rechazo},
        )

    datos_cierre = {
        "id": dia["id_fecha_contable"],
        "actor": OPERA.id_interno,
        "numero_asientos": 0,
        "total_debitos": 0,
        "total_creditos": 0,
    }
    with servicio.cooperativa.begin() as conn:
        temporal = conn.begin_nested()
        cierre.insertar_cierre(conn, datos_cierre)
        candidato = resultados.obtener(conn, id_rechazo)
        with pytest.raises(HTTPException):
            resultados.aplicar(conn, ORG, candidato)
        temporal.rollback()

    def fallar(*_args, **_kwargs):
        raise ErrorContable("QA")

    with monkeypatch.context() as mp:
        mp.setattr(resultados, "generar_asiento", fallar)
        mp.setattr(finanzas, "generar_asiento", fallar)
        assert resultados.procesar(servicio.cooperativa, ORG) == (0, 3)
    assert _saldo(servicio, datos) == 60
    with servicio.cooperativa.begin() as conn:
        conn.execute(
            text("""
            UPDATE Transacciones.InterbancariaResultado SET ProximaUtc=SYSUTCDATETIME()
            WHERE IdOrganizacion=:org
            """),
            {"org": ORG},
        )
        # Cerrar la admisión no cancela las obligaciones anteriormente registradas.
        conn.execute(
            text("""
            UPDATE v SET Valor='false' FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
            WHERE p.Clave='FUNCION_INTERBANCARIA_SALIDA'
            """)
        )
    servicio.cooperativa.dispose()
    barrera_worker = Barrier(2)

    def recuperar(_):
        barrera_worker.wait(timeout=30)
        return resultados.procesar(servicio.cooperativa, ORG)

    with ThreadPoolExecutor(2) as ejecutor:
        procesados = list(ejecutor.map(recuperar, range(2)))
    assert sum(n for n, _ in procesados) == 3
    assert sum(errores for _, errores in procesados) == 0
    assert resultados.procesar(servicio.cooperativa, ORG) == (0, 0)
    assert solicitud(servicio, id_rechazo, "rechazo", RECHAZO).estado == "Hecho"
    assert _saldo(servicio, datos) == (80 if elegido == RECHAZO else 70)

    with servicio.cooperativa.begin() as conn:
        assert seguimiento.conciliar(conn, ORG, AGENCIA, instante.date()) is None
        cierre.insertar_cierre(conn, datos_cierre)
        assert seguimiento.conciliar(conn, ORG, AGENCIA, instante.date()) == 0
        assert seguimiento.conciliar(conn, ORG, AGENCIA, instante.date()) == 0
        assert ordenes.detalle(conn, OPERA, AGENCIA, id_rechazo).estado == "Rechazada"
        assert (
            ordenes.detalle(conn, OPERA, AGENCIA, id_confirmada).estado == "Confirmada"
        )
        conn.execute(
            text("""
            INSERT Transacciones.InterbancariaAuxiliar(IdOrganizacion,IdAgencia,IdCuentaContable,VigenciaDesde)
            SELECT 'org_qa_diferencia',:agencia,IdCuentaContable,:fecha
            FROM Contabilidad.CuentasContables WHERE CodigoCuenta='19999897'
            """),
            {"agencia": AGENCIA, "fecha": instante.date()},
        )
    monkeypatch.setattr(nucleo, "reloj", lambda _: instante + timedelta(days=1))
    assert seguimiento.nocturna(servicio.cooperativa, ORG) == (0, 0)
    assert seguimiento.nocturna(servicio.cooperativa, "org_qa_diferencia") == (1, 1)
    with servicio.cooperativa.connect() as conn:
        base = conn.scalar(text("SELECT DB_NAME()"))
    assert base is not None
    with pytest.raises(pyodbc.Error, match="58224"):
        _migrar(base, "cooperativa/202612121550_interbancarias_envio", "down")
