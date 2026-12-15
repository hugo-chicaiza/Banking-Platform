"""E7-15 con CooperativaDB y SeguridadDB en copias locales desechables."""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from time import monotonic
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.modules.aprobaciones.servicio import Servicio, causa
from app.modules.contabilidad import repository as conta
from app.modules.interbancarias import archivo_recibido as archivo
from app.modules.interbancarias import finanzas, recepcion
from app.modules.interbancarias.aprobaciones import OPERACION_RECEPCION
from app.modules.interbancarias.recuperacion import Recuperador
from app.modules.transacciones import nucleo
from tests.integration.test_e7_interbancarias_infra_sql_local import AUTOR, _migrar
from tests.integration.test_e714_sql_local import (
    AGENCIA,
    CTX,
    DECIDE,
    ORG,
    _laboratorio,
)

pytestmark = pytest.mark.skipif(
    os.getenv("E7_TIB_SQL_LOCAL") != "1", reason="SQL local desechable"
)
PREPARA = replace(AUTOR, roles=("CONTADOR",), permisos=recepcion.LECTURA)
APRUEBA = replace(DECIDE, permisos=frozenset({recepcion.APROBAR}))
CSV = b"cuenta_destino,monto,ordenante,referencia\r\n"


@pytest.fixture(scope="module")
def laboratorio():
    with _laboratorio(envio=True) as (cola, instante):
        cola.registro.agregar(OPERACION_RECEPCION)
        for engine, script in (
            (cola.cooperativa, "cooperativa/202612121570_interbancarias_recepcion"),
            (cola.seguridad, "seguridad/202612121580_interbancarias_recepcion"),
        ):
            with engine.connect() as conn:
                base = conn.scalar(text("SELECT DB_NAME()"))
            assert base is not None
            for accion in ("up", "down", "up", "up"):
                _migrar(base, script, accion)
        verificadores = Path(__file__).resolve().parents[2] / "scripts/sql/verificacion"
        for engine, nombre in (
            (cola.cooperativa, "e7_interbancarias_cooperativa.sql"),
            (cola.seguridad, "e7_interbancarias_seguridad.sql"),
        ):
            with engine.connect() as conn:
                conn.exec_driver_sql(
                    (verificadores / nombre).read_text(encoding="utf-8")
                ).close()
        with cola.cooperativa.begin() as conn:
            banco = conta.insertar_cuenta(
                conn,
                {
                    "codigo": "19999895",
                    "nombre": "QA contraparte entrante",
                    "naturaleza": "DEUDORA",
                    "id_superior": None,
                    "imputable": 1,
                    "valuacion": 0,
                },
            )
            transito = conta.insertar_cuenta(
                conn,
                {
                    "codigo": "29999895",
                    "nombre": "QA tránsito",
                    "naturaleza": "ACREEDORA",
                    "id_superior": None,
                    "imputable": 1,
                    "valuacion": 0,
                },
            )
            conn.execute(
                text("""
                DECLARE @Canal int=(SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS');
                IF @Canal IS NULL
                BEGIN
                    INSERT Canal.Canal(CodigoCanal,NombreCanal,Descripcion,RequiereTarjeta,RequierePin,RequiereTerminal,RequiereJornadaCaja,Estado)
                        VALUES('SIS','QA SIS','QA',0,0,0,0,'A');
                    SET @Canal=SCOPE_IDENTITY();
                END;
                INSERT Transacciones.TipoTransaccion(CodigoTipo,Nombre,Naturaleza,AfectaSaldo,Estado)
                    VALUES ('QA_TIB_T','QA tránsito',NULL,0,'A');
                INSERT Transacciones.TipoTransaccionCanal
                  (CodigoTipo,IdCanal,Permitido,CodigoProcesamiento,CodigoTipoAsiento,PrefijoComprobante)
                    VALUES ('QA_TIB_C',@Canal,1,'410003','QA_TIB_AS','TIB'),('QA_TIB_T',@Canal,1,'410004','QA_TIB_AS','TIB');
                INSERT Contabilidad.PlantillaAsiento
                    (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
                SELECT 'QA_TIB_I04',IdConceptoContable,Origen,IdTipoAsiento,'QA recepción',1,1,'20200101'
                FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='QA_TIB_ALTA';
                DECLARE @Credito int=SCOPE_IDENTITY();
                INSERT Contabilidad.PlantillaAsiento
                    (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
                SELECT 'QA_TIB_I05',IdConceptoContable,Origen,IdTipoAsiento,'QA tránsito',1,1,'20200101'
                FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='QA_TIB_ALTA';
                DECLARE @Transito int=SCOPE_IDENTITY();
                INSERT Contabilidad.PlantillaAsientoDetalle
                  (IdPlantillaAsiento,Orden,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol,IdCuentaContable)
                VALUES (@Credito,1,'DEBITO','PRINCIPAL','FIJA',NULL,:banco),
                       (@Credito,2,'CREDITO','PRINCIPAL','PRODUCTO','CAPITAL',NULL),
                       (@Transito,1,'DEBITO','PRINCIPAL','FIJA',NULL,:banco),
                       (@Transito,2,'CREDITO','PRINCIPAL','FIJA',NULL,:transito);
                INSERT Transacciones.InterbancariaConfiguracion
                  (IdOrganizacion,IdAgencia,Hito,VigenciaDesde,CodigoTipo,CodigoCanal,CodigoPlantilla)
                VALUES (:org,:agencia,'I04','20200101','QA_TIB_C','SIS','QA_TIB_I04'),
                       (:org,:agencia,'I05','20200101','QA_TIB_T','SIS','QA_TIB_I05');
                """),
                {"org": ORG, "agencia": AGENCIA, "banco": banco, "transito": transito},
            )
        identidades = {persona.sujeto: persona for persona in (PREPARA, APRUEBA)}
        yield (
            Servicio(
                cola.seguridad,
                cola.cooperativa,
                cola.registro,
                lambda sujeto, _org: identidades[sujeto],
            ),
            instante,
        )


def cuenta(cola, numero, estado):
    with cola.cooperativa.begin() as conn:
        return conn.scalar(
            text("""
            INSERT Cuentas.Cuenta(NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,Estado,CreadoPor,Saldo)
            OUTPUT inserted.IdCuenta
            SELECT :numero,IdCliente,IdAgencia,IdProducto,IdSubProducto,:estado,CreadoPor,
                   CASE WHEN :estado='Anulada' THEN 0 ELSE 100 END
            FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA'
            """),
            {"numero": numero, "estado": estado},
        )


def presentar(cola, bytes_, clave=None, actor=PREPARA, agencia=AGENCIA):
    with cola.cooperativa.begin() as conn:
        return recepcion.presentar(conn, actor, agencia, clave or uuid4().hex, bytes_)


def publicar(cola, id_lote):
    worker = Recuperador(cola)
    for _ in range(25):
        if not worker.procesar_uno(ORG):
            break
    with cola.seguridad.connect() as conn:
        id_ = conn.scalar(
            text("""
            SELECT IdSolicitud FROM Seguridad.SolicitudAprobacion
              WHERE IdOrganizacion=:org AND CodigoTransaccion='TIB-LOTE' AND IdObjetivo=:id
            """),
            {"org": ORG, "id": str(id_lote)},
        )
    assert id_ is not None
    return id_


def estados(cola, id_lote):
    with cola.cooperativa.connect() as conn:
        return [fila["Estado"] for fila in recepcion.registros(conn, id_lote)]


def saldo(cola, cuenta_):
    with cola.cooperativa.connect() as conn:
        return conn.scalar(
            text("SELECT Saldo FROM Cuentas.Cuenta WHERE IdCuenta=:id"), {"id": cuenta_}
        )


def habilitar(cola, valor):
    with cola.cooperativa.begin() as conn:
        conn.execute(
            text("""
            UPDATE v SET Valor=:valor FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
            WHERE p.Clave='FUNCION_INTERBANCARIA_RECEPCION'
            """),
            {"valor": valor},
        )


def test_de_extremo_a_extremo_recuperacion_y_concurrencia(laboratorio, monkeypatch):
    cola, instante = laboratorio
    monkeypatch.setattr(nucleo, "reloj", lambda _: instante)
    contenido = (
        CSV
        + b"901001,1.00,QA,R-A\r\n901002,2.00,QA,R-B\r\n901003,3.00,QA,R-C\r\n901004,4.00,QA,R-D\r\n901004,4.00,QA,r-d\r\n"
    )
    with pytest.raises(HTTPException) as error:
        presentar(cola, contenido)
    assert error.value.status_code == 404
    habilitar(cola, "true")
    activa = cuenta(cola, "901001", "Activa")
    bloqueada = cuenta(cola, "901002", "Bloqueada")
    cerrada = cuenta(cola, "901003", "Activa")
    anulada = cuenta(cola, "901004", "Anulada")
    clave = uuid4().hex
    id_lote = presentar(cola, contenido, clave)
    assert presentar(cola, contenido, clave) == id_lote
    with pytest.raises(HTTPException) as error:
        presentar(cola, contenido)
    assert error.value.status_code == 409
    assert estados(cola, id_lote) == ["Pendiente"] * 4 + ["Rechazada"]
    with cola.cooperativa.connect() as conn, pytest.raises(HTTPException) as error:
        recepcion.detalle(conn, replace(APRUEBA, agencias=("002",)), "002", id_lote)
    assert error.value.status_code == 404
    assert saldo(cola, activa) == 100
    solicitar_original = cola.solicitar

    def perder_publicacion(*args, **kwargs):
        solicitar_original(*args, **kwargs)
        raise SQLAlchemyError("QA al retornar después del commit en SeguridadDB")

    with monkeypatch.context() as mp:
        mp.setattr(cola, "solicitar", perder_publicacion)
        id_solicitud = publicar(cola, id_lote)
    with cola.cooperativa.begin() as conn:
        conn.execute(
            text("""
            UPDATE Transacciones.InterbancariaTrabajo SET ProximaUtc=SYSUTCDATETIME()
            WHERE IdOrganizacion=:org AND IdObjetivo=:id AND Operacion='TIB-LOTE'
            """),
            {"org": ORG, "id": str(id_lote)},
        )
    assert publicar(cola, id_lote) == id_solicitud
    with pytest.raises(HTTPException) as error:
        cola.aprobar(PREPARA, id_solicitud, None, CTX)
    assert error.value.status_code == 403
    assert causa(error.value)[0] == "APROBADOR_ES_SOLICITANTE"
    with cola.cooperativa.begin() as conn:
        conn.execute(
            text("""
                UPDATE Cuentas.Cuenta SET Estado='Cerrada',Saldo=0,SaldoRetenido=0,FechaCierre=SYSUTCDATETIME()
                WHERE IdCuenta=:id
                """),
            {"id": cerrada},
        )
    registrar = finanzas.registrar
    segundo = Mock(
        side_effect=[None, RuntimeError("fallo sintético en segundo efecto")]
    )

    def interrumpir(*args, **kwargs):
        segundo()
        return registrar(*args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(finanzas, "registrar", interrumpir)
        with pytest.raises((RuntimeError, HTTPException)):
            cola.aprobar(APRUEBA, id_solicitud, None, CTX)
    assert estados(cola, id_lote) == ["Pendiente"] * 4 + ["Rechazada"]
    assert saldo(cola, activa) == 100
    habilitar(cola, "false")
    cola.cooperativa.dispose()
    cola.seguridad.dispose()
    with monkeypatch.context() as mp:
        mp.setattr(
            cola,
            "_terminar",
            Mock(side_effect=SQLAlchemyError("QA después del commit en CooperativaDB")),
        )
        with pytest.raises(HTTPException) as error:
            cola.ejecutar(id_solicitud, ORG, None, CTX)
        assert error.value.status_code == 503
    assert saldo(cola, activa) == 101
    assert cola.conciliar(id_solicitud, ORG, CTX)
    assert cola.ejecutar(id_solicitud, ORG, None, CTX)["estado"] == "Ejecutada"
    assert estados(cola, id_lote) == [
        "Aplicada",
        "Aplicada",
        "EnTransito",
        "EnTransito",
        "Rechazada",
    ]
    assert [saldo(cola, c) for c in (activa, bloqueada, cerrada, anulada)] == [
        101,
        102,
        0,
        0,
    ]
    assert presentar(cola, contenido, clave) == id_lote
    habilitar(cola, "true")
    solo_duplicada = presentar(cola, CSV + b"901002,2.00,QA,R-A\r\n")
    assert estados(cola, solo_duplicada) == ["Rechazada"]

    barrera = Barrier(2)

    def paralelo(i):
        barrera.wait(timeout=30)
        return presentar(cola, CSV + f"901002,1.00,QA{i},R-CONCURRENTE\r\n".encode())

    with ThreadPoolExecutor(2) as ejecutor:
        ids = list(ejecutor.map(paralelo, range(2)))
    assert sorted(estados(cola, id_)[0] for id_ in ids) == ["Pendiente", "Rechazada"]


def test_volumen_maximo_atomico(laboratorio, monkeypatch):
    cola, instante = laboratorio
    monkeypatch.setattr(nucleo, "reloj", lambda _: instante)
    habilitar(cola, "true")
    destino = cuenta(cola, "901010", "Activa")
    lineas = archivo.MAX_LINEAS
    contenido = CSV + b"".join(
        f"901010,1.00,QA,VOL-{i}\r\n".encode() for i in range(lineas)
    )
    inicio = monotonic()
    id_lote = presentar(cola, contenido)
    preparado = monotonic()
    id_solicitud = publicar(cola, id_lote)
    antes_de_aprobar = monotonic()
    cola.aprobar(APRUEBA, id_solicitud, None, CTX)
    aplicacion = monotonic() - antes_de_aprobar
    assert estados(cola, id_lote) == ["Aplicada"] * lineas
    assert saldo(cola, destino) == 100 + lineas
    with cola.cooperativa.connect() as conn:
        cantidad = conn.scalar(
            text("""
            SELECT COUNT(*) FROM Transacciones.InterbancariaEfecto e
            JOIN Transacciones.TransferenciaRecibida r ON e.IdRecibida=r.IdRecibida
            WHERE r.IdLote=:id AND e.Hito='I04'
            """),
            {"id": id_lote},
        )
    assert cantidad == lineas
    print(
        f"E7-15 volumen {lineas}: preparación {preparado - inicio:.2f}s, "
        f"aprobación y aplicación {aplicacion:.2f}s"
    )


def test_verificacion_por_conjunto_revierte_el_credito_inconsistente(
    laboratorio, monkeypatch
):
    cola, instante = laboratorio
    monkeypatch.setattr(nucleo, "reloj", lambda _: instante)
    habilitar(cola, "true")
    destino = cuenta(cola, "901021", "Activa")
    lote = presentar(cola, CSV + b"901021,1.00,QA,FASE6-CAPITAL\r\n")
    solicitud = publicar(cola, lote)
    original = finanzas.registrar

    def asiento_inconsistente(*args, **kwargs):
        tx, _asiento = original(*args, **kwargs)
        return tx, -1

    with monkeypatch.context() as mp:
        mp.setattr(finanzas, "registrar", asiento_inconsistente)
        with pytest.raises(HTTPException) as error:
            cola.aprobar(APRUEBA, solicitud, None, CTX)
        assert error.value.status_code == 503
    assert saldo(cola, destino) == 100
    assert estados(cola, lote) == ["Pendiente"]
    cola.ejecutar(solicitud, ORG, None, CTX)
    assert saldo(cola, destino) == 101
    assert estados(cola, lote) == ["Aplicada"]


def test_precarga_retiene_el_bloqueo_de_configuracion_hasta_el_commit(laboratorio):
    cola, _ = laboratorio
    with cola.cooperativa.begin() as conn:
        with recepcion.proteger_lecturas(conn):
            fila = conn.execute(
                text(
                    "SELECT IdTipoAsiento,Nombre FROM Contabilidad.TiposAsiento WHERE Codigo='QA_TIB_AS'"
                )
            ).one()
            assert fila.Nombre == "QA TIB"
            assert conn.scalar(text("SELECT @@TRANCOUNT")) > 0
        modificar = text(
            "UPDATE Contabilidad.TiposAsiento SET Nombre=:nombre WHERE IdTipoAsiento=:id"
        )
        valores = {"id": fila.IdTipoAsiento, "nombre": "QA modificación de prueba"}
        with cola.cooperativa.connect() as otra:
            otra.exec_driver_sql("SET LOCK_TIMEOUT 200")
            with pytest.raises(SQLAlchemyError, match="1222"):
                otra.execute(modificar, valores)
    with cola.cooperativa.connect() as conn:
        assert conn.execute(modificar, valores).rowcount == 1
        conn.rollback()
