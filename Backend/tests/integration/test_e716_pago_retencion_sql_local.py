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
    frozenset({pago.PERMISO, pago.PERMISO_APROBAR, "cta-retencion"}),
    ("001",),
)
APROBADOR = Actor(
    "fixture-aprobador",
    ORG,
    "Aprobador",
    9,
    ("SUPERVISOR",),
    frozenset({pago.PERMISO_APROBAR, "cta-retencion"}),
    ("001",),
)
CTX = ContextoAuditoria("fixture", "127.0.0.1", "e716", "SQL_LOCAL")


RAIZ = Path(__file__).resolve().parents[2]
MIGRACION = "202612161600_e716_pago_judicial"
PREVIA = "202612082000_contabilidad_tipos_asiento_modulo"
CONFIGURAR = RAIZ / "scripts/sql/e7/configurar_e716_pago_judicial.sql"
CLASES = RAIZ / "scripts/sql/e7/habilitar_e716_clases_documentales.sql"
# Valores sintéticos solo para copias desechables: los reales son decisiones institucionales.
PROCESAMIENTO, PREFIJO = "902016", "QJD"


def _configurar(
    base: str,
    accion: str,
    procesamiento: str = PROCESAMIENTO,
    prefijo: str = PREFIJO,
    *,
    certificada: bool = True,
):
    with closing(conexion_migracion(base)) as c:
        for clave, valor in (
            ("e716_procesamiento", procesamiento),
            ("e716_prefijo", prefijo),
            ("e716_accion", accion),
            (
                "e716_certificacion_operativa",
                "CONFIRMADA" if certificada else "PENDIENTE",
            ),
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
        pasos = [
            ("cooperativa", PREVIA),
            ("seguridad", "202611241400_cuentas_retenciones"),
        ] + [
            (destino, MIGRACION)
            for destino in bases
            for _ in range(2)  # repetible
        ]
        pasos += [
            ("cooperativa", nombre)
            for nombre in ("202612171000_e605_remanente", "202612171100_e716_pagos")
            for _ in range(2)
        ]
        for destino, nombre in pasos:
            ruta = RAIZ / "migrations" / destino / f"{nombre}.up.sql"
            with closing(conexion_migracion(bases[destino])) as c:
                ejecutar_lote(c, ruta.read_text(encoding="utf-8-sig"))
        coop_base = bases["cooperativa"]
        assert _configurar(coop_base, "CONFIGURAR")[1] == 0
        with pytest.raises(pyodbc.Error, match="certificación operativa"):
            _configurar(coop_base, "HABILITAR", certificada=False)
        with pytest.raises(
            pyodbc.Error, match="clases documentales judiciales activas"
        ):
            _configurar(coop_base, "HABILITAR")
        with closing(conexion_migracion(coop_base)) as c:
            for _ in range(2):
                ejecutar_lote(c, CLASES.read_text(encoding="utf-8-sig"))
            assert (
                c.execute("""
                SELECT COUNT(*) FROM Catalogo.ClaseDocumentoCliente
                WHERE Codigo IN ('ORDEN_PAGO_JUDICIAL','LEVANTAMIENTO_JUDICIAL') AND Estado='A'
            """).fetchval()
                == 2
            )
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
def caso(motores, monkeypatch, request):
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
    evidencia = uuid4().hex * 2
    with coop.begin() as c:
        cliente = c.execute(
            text("SELECT IdCliente FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
            {"id": destino},
        ).scalar_one()
        c.execute(
            text("""
            UPDATE Catalogo.ClaseDocumentoCliente SET Estado='A' WHERE Codigo='ORDEN_PAGO_JUDICIAL';
            INSERT Clientes.ClienteArchivo(IdCliente,ClaseDocumento,ClaveAlmacenamiento,NombreOriginal,TipoContenido,TamanoBytes,HashSha256,EstadoAnalisis,SubidoPor)
            VALUES(:cliente,'ORDEN_PAGO_JUDICIAL',:hash,'lab.pdf','application/pdf',100,CONVERT(binary(32),:hash,2),'Limpio',7)
        """),
            {"cliente": cliente, "hash": evidencia},
        )
    if getattr(request, "param", None) == "bloqueada":
        with coop.begin() as c:
            c.execute(
                text("""
        UPDATE Cuentas.Cuenta SET Estado='Bloqueada' WHERE IdCuenta=:id;
        INSERT Cuentas.CuentaEvento(IdCuenta,TipoEvento,EstadoAnterior,EstadoActual,Detalle,RealizadoPor,IdAgencia)
        VALUES(:id,'Bloqueo','Activa','Bloqueada','Orden judicial superior al saldo disponible',7,'001');
        UPDATE Cuentas.Retencion SET MontoSolicitado=120,IdEventoBloqueo=SCOPE_IDENTITY() WHERE IdRetencion=:ret
        """),
                {"id": origen, "ret": retencion},
            )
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
                "idClienteBeneficiario": cliente,
                "monto": "20.00"
                if getattr(request, "param", None) == "20.00"
                else "60.00",
                "evidenciaSha256": evidencia,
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
    assert resultado == {
        "RET-EJECUTAR": "OK",
        "CTA-RETENCION": "OK",
        "CTA-LIBERACION": "OK",
    }


@pytest.mark.parametrize("caso", ["20.00"], indirect=True)
def test_parcial(motores, caso):
    cola, _, id_, _, _, ret = caso
    cola.aprobar(APROBADOR, id_, "", CTX)
    assert _efectos(motores, caso) == ([(80, 40), (120, 0)], "Activa", (1, 1, 2))
    with motores[0].connect() as c:
        assert tuple(
            c.execute(
                text(
                    "SELECT Monto,MontoPagado FROM Cuentas.Retencion WHERE IdRetencion=:id"
                ),
                {"id": ret},
            ).one()
        ) == (60, 20)


def test_evidencia_reemplazada(motores, caso):
    cola, _, id_, *_ = caso
    with motores[0].begin() as c:
        c.exec_driver_sql(
            "UPDATE Clientes.ClienteArchivo SET Reemplazado=1 WHERE ClaseDocumento='ORDEN_PAGO_JUDICIAL'"
        )
    with pytest.raises(HTTPException):
        cola.aprobar(APROBADOR, id_, "", CTX)
    assert _efectos(motores, caso) == ([(100, 60), (100, 0)], "Activa", (0, 0, 0))


@pytest.mark.parametrize("caso", ["bloqueada"], indirect=True)
def test_bloqueo_judicial_conservado(motores, caso):
    cola, _, id_, origen, _, _ret = caso
    cola.aprobar(APROBADOR, id_, "", CTX)
    assert _efectos(motores, caso) == ([(40, 0), (160, 0)], "Activa", (1, 1, 2))
    with motores[0].connect() as c:
        assert (
            c.execute(
                text("SELECT Estado FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
                {"id": origen},
            ).scalar_one()
            == "Bloqueada"
        )


@pytest.mark.parametrize("caso", ["20.00"], indirect=True)
def test_segundo_pago_completa_orden(motores, caso):
    cola, _, id_, origen, destino, ret = caso
    cola.aprobar(APROBADOR, id_, "", CTX)
    evidencia = uuid4().hex * 2
    with motores[0].begin() as c:
        cliente = c.execute(
            text("SELECT IdCliente FROM Cuentas.Cuenta WHERE IdCuenta=:id"),
            {"id": destino},
        ).scalar_one()
        c.execute(
            text("""
        INSERT Clientes.ClienteArchivo(IdCliente,ClaseDocumento,ClaveAlmacenamiento,NombreOriginal,TipoContenido,TamanoBytes,HashSha256,EstadoAnalisis,SubidoPor)
        VALUES(:cliente,'ORDEN_PAGO_JUDICIAL',:hash,'lab2.pdf','application/pdf',100,CONVERT(binary(32),:hash,2),'Limpio',7)
        """),
            {"cliente": cliente, "hash": evidencia},
        )
    solicitud = cola.solicitar(
        CREADOR,
        pago.CODIGO,
        Objetivo("Retencion", f"{origen}:{ret}", "001"),
        {
            "actor": 7,
            "datos": {
                "medio": "Interna",
                "idCuentaDestino": destino,
                "referenciaJudicial": "J-016",
                "idClienteBeneficiario": cliente,
                "monto": "40.00",
                "evidenciaSha256": evidencia,
            },
        },
        AHORA.date(),
        CTX,
    )
    cola.aprobar(APROBADOR, solicitud, "", CTX)
    assert _efectos(motores, caso) == ([(40, 0), (160, 0)], "Ejecutada", (1, 1, 2))
    with motores[0].connect() as c:
        assert tuple(
            c.execute(
                text(
                    "SELECT Monto,MontoPagado FROM Cuentas.Retencion WHERE IdRetencion=:id"
                ),
                {"id": ret},
            ).one()
        ) == (60, 60)


@pytest.mark.parametrize("caso", ["20.00"], indirect=True)
def test_abono_y_levantamiento_documental(motores, caso, monkeypatch):
    from app.modules.cuentas import retenciones as r

    cola, _, id_, origen, _, ret = caso
    coop = motores[0]
    monkeypatch.setattr(r, "ahora_ecuador", lambda: AHORA)
    cola.aprobar(APROBADOR, id_, "", CTX)
    objetivo = Objetivo("Retencion", f"{origen}:{ret}", "001")
    evidencia = uuid4().hex * 2
    with coop.begin() as c:
        fila = next(x for x in r.listar(c, origen, "001") if x.id_retencion == ret)
        assert (
            fila.monto,
            fila.monto_solicitado,
            fila.monto_pagado,
            fila.remanente,
            fila.pendiente_orden,
        ) == (60, 60, 20, 40, 40)
        assert fila.id_asiento is not None
        capital, restringido = r._roles_originales(c, fila.id_asiento, Decimal(60))
        if not c.exec_driver_sql(
            "SELECT 1 FROM Contabilidad.PlantillaAsiento WHERE CodigoPlantilla='CUENTAS_LIBERACION' AND Estado=1"
        ).first():
            _plantilla(c, "CUENTAS_LIBERACION", restringido, capital)
        c.execute(
            text("""
        UPDATE Catalogo.ClaseDocumentoCliente SET Estado='A' WHERE Codigo='LEVANTAMIENTO_JUDICIAL';
        INSERT Clientes.ClienteArchivo(IdCliente,ClaseDocumento,ClaveAlmacenamiento,NombreOriginal,TipoContenido,TamanoBytes,HashSha256,EstadoAnalisis,SubidoPor)
        SELECT IdCliente,'LEVANTAMIENTO_JUDICIAL',:hash,'levantar.pdf','application/pdf',100,CONVERT(binary(32),:hash,2),'Limpio',7
        FROM Cuentas.Cuenta WHERE IdCuenta=:origen
        """),
            {"hash": evidencia, "origen": origen},
        )
    datos = {"actor": 7, "motivo": "Levantamiento del remanente"}
    with pytest.raises(HTTPException, match="LEVANTAMIENTO_REQUERIDO"):
        cola.solicitar(CREADOR, "CTA-LIBERACION", objetivo, datos, AHORA.date(), CTX)
    solicitud = cola.solicitar(
        CREADOR,
        "CTA-LIBERACION",
        objetivo,
        datos | {"evidenciaSha256": evidencia},
        AHORA.date(),
        CTX,
    )
    with pytest.raises(HTTPException) as propia:
        cola.aprobar(CREADOR, solicitud, "", CTX)
    assert propia.value.status_code == 403
    assert _efectos(motores, caso) == ([(80, 40), (120, 0)], "Activa", (1, 1, 2))
    cola.aprobar(APROBADOR, solicitud, "", CTX)
    assert _efectos(motores, caso) == ([(80, 0), (120, 0)], "Liberada", (1, 1, 2))
    with coop.connect() as c:
        final = next(x for x in r.listar(c, origen, "001") if x.id_retencion == ret)
        assert (
            final.monto,
            final.monto_pagado,
            final.remanente,
            final.pendiente_orden,
        ) == (60, 20, 0, 0)
        assert final.id_asiento_liberacion is not None
        assert r._roles_originales(c, final.id_asiento_liberacion, Decimal(40)) == (
            restringido,
            capital,
        )
        assert not c.execute(
            text("SELECT 1 FROM Cuentas.vw_RetenidoDescuadrado WHERE IdCuenta=:id"),
            {"id": origen},
        ).first()
