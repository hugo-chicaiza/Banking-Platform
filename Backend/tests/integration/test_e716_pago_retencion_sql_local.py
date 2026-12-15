"""Prueba E7-16 con E0-08 y AC-01 reales sobre copias desechables de E7 local."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio
from app.modules.contabilidad.asientos import OperacionContable, generar_asiento
from app.modules.cuentas import pago_retencion as pago
from app.modules.cuentas.retenciones import fecha_contable
from tests.copias_sql import conexion_migracion, copia_desechable, ejecutar_lote, motor

pytestmark = pytest.mark.skipif(
    os.getenv("E716_SQL_LOCAL") != "1",
    reason="Requiere copias E7 de laboratorio SQL local",
)
AHORA = datetime(2026, 12, 14, 10)
ORG = "org_lab_e716"
CREADOR = Actor(
    "fixture-creador",
    ORG,
    "Solicitante",
    7,
    ("CUMPLIMIENTO",),
    frozenset({pago.PERMISO, pago.PERMISO_APROBAR}),
    ("001",),
)
APROBADOR = Actor(
    "fixture-aprobador",
    ORG,
    "Aprobador",
    9,
    ("SUPERVISOR",),
    frozenset({pago.PERMISO_APROBAR}),
    ("001",),
)
CTX = ContextoAuditoria("fixture", "127.0.0.1", "e716", "SQL_LOCAL")


RAIZ = Path(__file__).resolve().parents[2]
MIGRACION = "202612161600_e716_pago_judicial"
PREVIA = "202612082000_contabilidad_tipos_asiento_modulo"
CONFIGURAR = RAIZ / "scripts/sql/e7/configurar_e716_pago_judicial.sql"
# Valores sintéticos solo para copias desechables: los reales son decisiones institucionales.
PROCESAMIENTO, PREFIJO = "902016", "QJD"


def _configurar(
    base: str, accion: str, procesamiento: str = PROCESAMIENTO, prefijo: str = PREFIJO
):
    with closing(conexion_migracion(base)) as c:
        for clave, valor in (
            ("e716_procesamiento", procesamiento),
            ("e716_prefijo", prefijo),
            ("e716_accion", accion),
        ):
            c.execute("EXEC sys.sp_set_session_context ?, ?", clave, valor)
        cursor = c.execute(CONFIGURAR.read_text(encoding="utf-8-sig"))
        while cursor.description is None and cursor.nextset():
            pass
        fila = cursor.fetchone()
        assert fila is not None
        return tuple(fila)


def _plantilla_pago(base: str) -> None:
    """Plantilla sintética con los roles que exige HABILITAR (la real la aprueba Contabilidad)."""
    with closing(conexion_migracion(base)) as c:
        ejecutar_lote(
            c,
            """
            DECLARE @id int;
            INSERT Contabilidad.PlantillaAsiento
                (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,
                 VigenciaDesde,CreadoPor,AprobadoPor,FechaAprobacion)
            SELECT 'CUENTAS_RETENCION_PAGO',o.IdConceptoContable,'CUENTAS',t.IdTipoAsiento,
                   'Plantilla sintetica E716',1,1,'20000101',7,9,SYSUTCDATETIME()
            FROM Contabilidad.TiposAsiento t
            JOIN Contabilidad.ConceptoContable o ON o.CodigoConcepto='CUENTAS_RETENCION_PAGO'
            WHERE t.Codigo='CUENTAS_RETENCION_PAGO';
            SET @id=SCOPE_IDENTITY();
            INSERT Contabilidad.PlantillaAsientoDetalle
              (IdPlantillaAsiento,Orden,TipoMovimiento,ComponenteImporte,OrigenCuenta,CodigoRol)
            VALUES (@id,1,'DEBITO','PRINCIPAL','PRODUCTO','RESTRINGIDO'),
                   (@id,2,'CREDITO','PRINCIPAL','CONTRAPRODUCTO','CAPITAL');
            """,
        )


@pytest.fixture(scope="module")
def motores():
    crear_copia = contextmanager(copia_desechable)
    with ExitStack() as pila:
        bases = {
            "cooperativa": pila.enter_context(
                crear_copia("CooperativaDB_E7_Actual_Lab", "CooperativaDB_E716_Lab")
            ),
            "seguridad": pila.enter_context(
                crear_copia("SeguridadDB_E7_Actual_Lab", "SeguridadDB_E716_Lab")
            ),
        }
        # Las copias E7 de laboratorio no traen E2-04, ya aplicada en el ambiente.
        pasos = [("cooperativa", PREVIA)] + [
            (destino, MIGRACION)
            for destino in bases
            for _ in range(2)  # repetible
        ]
        for destino, nombre in pasos:
            ruta = RAIZ / "migrations" / destino / f"{nombre}.up.sql"
            with closing(conexion_migracion(bases[destino])) as c:
                ejecutar_lote(c, ruta.read_text(encoding="utf-8-sig"))
        coop_base = bases["cooperativa"]
        assert _configurar(coop_base, "CONFIGURAR")[1] == 0
        with pytest.raises(pyodbc.Error, match="CUENTAS_RETENCION_PAGO aprobada"):
            _configurar(coop_base, "HABILITAR")
        _plantilla_pago(coop_base)
        assert _configurar(coop_base, "HABILITAR")[1:] == (
            1,
            PROCESAMIENTO,
            pago.PLANTILLA,
            None,
            PREFIJO,
        )
        assert _configurar(coop_base, "HABILITAR")[1] == 1  # idempotente
        coop, seg = motor(coop_base), motor(bases["seguridad"])
        pila.callback(coop.dispose)
        pila.callback(seg.dispose)
        yield coop, seg, coop_base


def _plantilla(c, codigo, origen, destino):
    plantilla = c.execute(
        text("""
        INSERT Contabilidad.PlantillaAsiento
            (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado,Version,VigenciaDesde)
        OUTPUT inserted.IdPlantillaAsiento
        SELECT :codigo, (SELECT MIN(IdConceptoContable) FROM Contabilidad.ConceptoContable),
               'TRANSACCIONES',(SELECT MIN(IdTipoAsiento) FROM Contabilidad.TiposAsiento),
               'Plantilla sintetica E716',1,1,'20000101';
    """),
        {"codigo": codigo},
    ).scalar_one()
    c.execute(
        text("""
        INSERT Contabilidad.PlantillaAsientoDetalle
          (IdPlantillaAsiento,Orden,TipoMovimiento,ComponenteImporte,OrigenCuenta,IdCuentaContable)
        VALUES (:id,1,'DEBITO','PRINCIPAL','FIJA',:origen),
               (:id,2,'CREDITO','PRINCIPAL','FIJA',:destino);
    """),
        {
            "id": plantilla,
            "origen": origen,
            "destino": destino,
        },
    )
    return plantilla


@pytest.fixture
def caso(motores, monkeypatch):
    coop, seg, _ = motores
    monkeypatch.setattr(pago.nucleo, "reloj", lambda _: AHORA)
    actores = {a.sujeto: a for a in (CREADOR, APROBADOR)}

    def servicio():
        return Servicio(
            seg, coop, registro_inicial(), lambda sujeto, _: actores[sujeto]
        )

    with coop.begin() as c:
        c.exec_driver_sql("""
            IF NOT EXISTS (SELECT 1 FROM Catalogo.TipoRetencion WHERE Codigo='OrdenJudicial')
                INSERT Catalogo.TipoRetencion(Codigo,Nombre,Estado) VALUES ('OrdenJudicial','Orden judicial QA','A');
        """)
        cuentas = tuple(
            c.execute(
                text("""
                INSERT Cuentas.Cuenta
                    (NumeroCuenta,IdCliente,IdAgencia,IdProducto,IdSubProducto,Estado,CreadoPor,Saldo,SaldoRetenido)
                OUTPUT inserted.IdCuenta,inserted.IdSubProducto
                SELECT :numero,IdCliente,IdAgencia,IdProducto,IdSubProducto,'Activa',CreadoPor,100,:retenido
                FROM Cuentas.Cuenta WHERE NumeroCuenta='E7LAB-CUENTA';
            """),
                {"numero": f"E716-{uuid4().hex[:12]}", "retenido": retenido},
            ).one()
            for retenido in (60, 0)
        )
        origen, destino = (int(cuenta[0]) for cuenta in cuentas)
        dia, fecha = fecha_contable(c, AHORA)
        capital = pago.cuenta_contable(c, cuentas[1][1], "CAPITAL", fecha)
        restringida = c.execute(
            text("""
            SELECT TOP (1) IdCuentaContable FROM Contabilidad.CuentasContables
            WHERE EsImputable=1 AND Estado=1 AND EsCuentaValuacion=0 AND IdCuentaContable<>:capital
            ORDER BY IdCuentaContable
        """),
            {"capital": capital},
        ).scalar_one()
        codigo_alta = f"QA_RET_{uuid4().hex[:8]}"
        _plantilla(c, codigo_alta, capital, restringida)
        original = generar_asiento(
            c,
            OperacionContable(
                codigo_alta,
                codigo_alta,
                "001",
                dia,
                7,
                AHORA,
                {"PRINCIPAL": Decimal(60)},
            ),
        )
        retencion = c.execute(
            text("""
            INSERT Cuentas.Retencion
               (IdCuenta,IdSubProductoOrigen,TipoRetencion,Monto,MontoSolicitado,
                ClaveEvento,Motivo,DocumentoReferencia,Origen,FechaInicio,Estado,IdAsiento,CreadoPor)
            OUTPUT inserted.IdRetencion
            VALUES (:origen,:sub,'OrdenJudicial',60,60,:clave,'Laboratorio','J-016',
                    'Manual',:fecha,'Activa',:asiento,7)
        """),
            {
                "origen": origen,
                "sub": cuentas[0][1],
                "clave": codigo_alta,
                "fecha": fecha,
                "asiento": original,
            },
        ).scalar_one()
    cola = servicio()
    id_ = cola.solicitar(
        CREADOR,
        pago.CODIGO,
        Objetivo("Retencion", f"{origen}:{retencion}", "001"),
        {
            "actor": 7,
            "datos": {
                "medio": "Interna",
                "idCuentaDestino": destino,
                "referenciaJudicial": "J-016",
            },
        },
        AHORA.date(),
        CTX,
    )
    return cola, servicio, id_, origen, destino, retencion


def _efectos(motores, caso):
    _, _, solicitud, origen, destino, retencion = caso
    with motores[0].connect() as c:
        saldos = c.execute(
            text("""
            SELECT Saldo,SaldoRetenido FROM Cuentas.Cuenta WHERE IdCuenta IN (:origen,:destino)
            ORDER BY IdCuenta
        """),
            {"origen": origen, "destino": destino},
        ).all()
        estado = c.execute(
            text("SELECT Estado FROM Cuentas.Retencion WHERE IdRetencion=:id"),
            {"id": retencion},
        ).scalar_one()
        huellas = c.execute(
            text("""
            SELECT (SELECT COUNT(*) FROM Transacciones.Transaccion WHERE IdSolicitud=:id),
                   (SELECT COUNT(*) FROM Seguridad.AprobacionAplicada WHERE IdSolicitud=:id AND IdOrganizacion=:org),
                   (SELECT COUNT(*) FROM Contabilidad.MovimientosContables
                    WHERE IdTransaccion IN (SELECT IdTransaccion FROM Transacciones.Transaccion WHERE IdSolicitud=:id))
        """),
            {"id": solicitud, "org": ORG},
        ).one()
    return saldos, estado, tuple(huellas)


def test_aprobacion_concurrente_debita_fondos_retenidos_una_sola_vez(motores, caso):
    cola, servicio, id_, *_ = caso
    assert _efectos(motores, caso) == ([(100, 60), (100, 0)], "Activa", (0, 0, 0))
    with pytest.raises(HTTPException) as propia:
        cola.aprobar(CREADOR, id_, "", CTX)
    assert propia.value.status_code == 403
    barrera = Barrier(2)

    def aprobar(_):
        barrera.wait(10)
        try:
            return servicio().aprobar(APROBADOR, id_, "", CTX)["estado"]
        except HTTPException as exc:
            assert exc.status_code == 409
            return "YA_RESUELTA"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert "Ejecutada" in list(pool.map(aprobar, range(2)))
    assert _efectos(motores, caso) == ([(40, 0), (160, 0)], "Ejecutada", (1, 1, 2))


def test_reinicio_despues_del_commit_cooperativa_no_duplica(motores, caso, monkeypatch):
    cola, servicio, id_, *_ = caso

    def sin_respuesta(*_):
        raise SQLAlchemyError("Simulación de caída de SeguridadDB")

    with monkeypatch.context() as cambio:
        cambio.setattr(cola, "_terminar", sin_respuesta)
        with pytest.raises((HTTPException, SQLAlchemyError)):
            cola.aprobar(APROBADOR, id_, "", CTX)
    assert _efectos(motores, caso) == ([(40, 0), (160, 0)], "Ejecutada", (1, 1, 2))
    assert servicio().ejecutar(id_, ORG, APROBADOR, CTX)["estado"] == "Ejecutada"
    assert _efectos(motores, caso) == ([(40, 0), (160, 0)], "Ejecutada", (1, 1, 2))


def test_rechazo_de_ac01_revierte_debito_credito_y_retenido(motores, caso, monkeypatch):
    cola, _, id_, *_ = caso

    def error_contable(*_):
        raise pago.ErrorContable("Plantilla contable rechazada")

    monkeypatch.setattr(pago, "generar_asiento", error_contable)
    with pytest.raises(HTTPException) as rechazo:
        cola.aprobar(APROBADOR, id_, "", CTX)
    assert rechazo.value.status_code == 409
    assert _efectos(motores, caso) == ([(100, 60), (100, 0)], "Activa", (0, 0, 0))


def test_configuracion_rechaza_otro_codigo_o_un_prefijo_ajeno(motores):
    base = motores[2]
    with pytest.raises(pyodbc.Error, match="difiere"):
        _configurar(base, "CONFIGURAR", procesamiento="902017")
    with closing(conexion_migracion(base)) as c:
        ajeno = c.execute("""
            SELECT TOP (1) PrefijoComprobante FROM Transacciones.TipoTransaccionCanal
            WHERE PrefijoComprobante IS NOT NULL AND CodigoTipo<>'Ejecucion_Retencion'
        """).fetchval()
    with pytest.raises(pyodbc.Error, match="prefijo"):
        _configurar(base, "CONFIGURAR", prefijo=ajeno)
    assert _configurar(base, "CONFIGURAR")[1] == 1  # no deshabilita lo habilitado


def test_verificador_seguridad_evalua_cada_operacion_con_su_configuracion(motores):
    sql = (
        RAIZ / "scripts/sql/e7/verificar_e716_pago_judicial_seguridad.sql"
    ).read_text(encoding="utf-8-sig")
    with motores[1].connect() as c:
        cursor = c.connection.cursor()
        cursor.execute(sql)
        while cursor.description is None and cursor.nextset():
            pass
        resultado = {fila[0]: fila[-1] for fila in cursor.fetchall()}
    assert resultado == {"RET-EJECUTAR": "OK", "CTA-LIBERACION": "OK"}
