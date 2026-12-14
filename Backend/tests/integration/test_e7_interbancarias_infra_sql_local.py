"""Fase 1 sobre copias SQL locales desechables, con operaciones sintéticas."""

import hashlib
import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import date
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Operacion, Plan, Registro
from app.modules.aprobaciones.servicio import Servicio, causa
from app.modules.interbancarias import trabajos
from app.modules.interbancarias.configuracion import SALIDA, verificar_alta
from app.modules.interbancarias.correlacion import Correlacion
from app.modules.interbancarias.modelos import Intencion, TipoTrabajo
from app.modules.interbancarias.recuperacion import Recuperador
from tests.copias_sql import conexion_migracion, copia_desechable, ejecutar_lote, motor

pytestmark = pytest.mark.skipif(
    os.getenv("E7_TIB_SQL_LOCAL") != "1",
    reason="Requiere copias desechables de SQL Server local",
)
BACKEND = Path(__file__).resolve().parents[2]
MIGRACIONES = BACKEND / "migrations"
INFRA = "cooperativa/202612121500_interbancarias_infra"
CORRELACION = "seguridad/202612121510_interbancarias_correlacion"
BANDERAS = "cooperativa/202612121520_interbancarias_banderas"
ORG = "org_qa_e7_tib"
CODIGO = "QA-TIB-INFRA"
AGENCIA = "001"
HOY = date(2026, 12, 12)
AUTOR = Actor(
    "user_tib_autor",
    ORG,
    None,
    910700,
    ("ASESOR",),
    frozenset({"qa-tib-crear"}),
    (AGENCIA,),
)
OTORGA = Actor(
    "user_tib_otra",
    ORG,
    None,
    910701,
    ("SUPERVISOR",),
    frozenset({"qa-tib-aprobar"}),
    (AGENCIA,),
)


class Manejador:
    def preparar(self, conn, objetivo, contenido, hoy):
        return Plan(contenido, {}, {}, "v1")

    def version(self, conn, objetivo):
        return "v1"

    def aplicar(self, conn, objetivo, contenido, solicitante, id_solicitud):
        pass


def _lote(base: str, sql: str) -> None:
    with closing(conexion_migracion(base)) as conn:
        ejecutar_lote(conn, sql)


def _migrar(base: str, script: str, accion: str = "up") -> None:
    _lote(base, (MIGRACIONES / f"{script}.{accion}.sql").read_text(encoding="utf-8"))


@contextmanager
def _bases() -> Iterator[tuple[str, str]]:
    copia = contextmanager(copia_desechable)
    with (
        copia("CooperativaDB_E7_Actual_Lab", "CooperativaDB_TIB") as coop,
        copia("SeguridadDB_E7_Actual_Lab", "SeguridadDB_TIB") as seg,
    ):
        yield coop, seg


@pytest.fixture(scope="module")
def entorno():
    with _bases() as (coop, seg):
        for _ in range(2):
            _migrar(coop, INFRA)
            _migrar(seg, CORRELACION)
            _migrar(coop, BANDERAS)
        _lote(
            seg,
            """
            INSERT Seguridad.TransaccionesInterfaz
                (CodigoTransaccion,NombreTransaccion,Modulo,BaseObjetivo,RolesEjecucion,PermisoAprobacion)
            VALUES ('QA-TIB-INFRA',N'Prueba local','QA','cooperativa',N'["ASESOR"]','qa-tib-aprobar');
        """,
        )
        cooperativa, seguridad = motor(coop), motor(seg)
        registro = Registro()
        registro.agregar(
            Operacion(
                CODIGO,
                "OrdenPrueba",
                "cooperativa",
                frozenset({"ASESOR"}),
                "qa-tib-aprobar",
                Manejador(),
                permiso_ejecucion="qa-tib-crear",
                solicitud_directa=False,
                solicitud_correlacionada=True,
            )
        )
        actores = {AUTOR.sujeto: AUTOR, OTORGA.sujeto: OTORGA}
        try:
            yield (
                Servicio(
                    seguridad,
                    cooperativa,
                    registro,
                    lambda sujeto, org: actores[sujeto],
                ),
                coop,
                seg,
            )
        finally:
            cooperativa.dispose()
            seguridad.dispose()


def _intencion(*, obligacion=False):
    id_ = uuid4()
    return Intencion(
        ORG,
        AGENCIA,
        id_,
        CODIGO,
        "OrdenPrueba",
        id_.hex,
        AUTOR.sujeto,
        HOY,
        {"qa": True},
        obligacion,
    )


def _encolar(servicio, intencion, tipo: TipoTrabajo = "Publicar"):
    with servicio.cooperativa.begin() as conn:
        return trabajos.encolar(conn, intencion, tipo)


def _ver(servicio, intencion, tipo):
    with servicio.cooperativa.connect() as conn:
        return (
            conn.execute(
                text("""
            SELECT Estado, Resultado, IdSolicitud, Intentos, CodigoError, Obligacion
            FROM Transacciones.InterbancariaTrabajo WHERE Correlacion=:id AND Tipo=:tipo
        """),
                {"id": str(intencion.correlacion), "tipo": tipo},
            )
            .mappings()
            .one_or_none()
        )


def _vence(servicio, intencion):
    with servicio.cooperativa.begin() as conn:
        conn.execute(
            text("""
            UPDATE Transacciones.InterbancariaTrabajo SET ProximaUtc=DATEADD(second,-1,SYSUTCDATETIME()),
                VenceUtc=CASE WHEN Estado='EnCurso' THEN DATEADD(second,-1,SYSUTCDATETIME()) ELSE NULL END
            WHERE Correlacion=:id
        """),
            {"id": str(intencion.correlacion)},
        )


def _decision(servicio, intencion):
    with servicio.seguridad.begin() as conn:
        return Correlacion(intencion).decision(conn)


def _procesar(servicio, **opts):
    worker = Recuperador(servicio, **opts)
    for _ in range(12):
        if not worker.procesar_uno(ORG):
            return
    pytest.fail("La recuperación no se estabilizó.")


def test_migraciones_reversibles_solo_en_esquema_vacio():
    with _bases() as (coop, seg):
        with closing(conexion_migracion(coop)) as conn:
            conn.execute(
                "EXEC sys.sp_set_session_context N'migration_database', N'base_incorrecta'"
            )
            with pytest.raises(pyodbc.Error, match="58210"):
                ejecutar_lote(
                    conn, (MIGRACIONES / f"{INFRA}.up.sql").read_text(encoding="utf-8")
                )
        _migrar(coop, INFRA)
        _migrar(seg, CORRELACION)
        _migrar(coop, BANDERAS)
        with pytest.raises(pyodbc.Error, match="58213"):
            _migrar(coop, BANDERAS, "down")
        _migrar(seg, CORRELACION, "down")
        _migrar(coop, INFRA, "down")
        with closing(conexion_migracion(coop)) as conn:
            conn.execute(
                "EXEC sys.sp_set_session_context N'tib_retiro_banderas', N'VERIFICADO'"
            )
            ejecutar_lote(
                conn, (MIGRACIONES / f"{BANDERAS}.down.sql").read_text(encoding="utf-8")
            )
        with closing(conexion_migracion(coop)) as conn:
            assert (
                conn.execute(
                    "SELECT OBJECT_ID('Transacciones.InterbancariaTrabajo')"
                ).fetchval()
                is None
            )
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM Parametros.Parametro WHERE Clave LIKE 'FUNCION_INTERBANCARIA_%'"
                ).fetchval()
                == 0
            )


def test_banderas_apagadas_y_verificadores_sql(entorno):
    servicio, coop, seg = entorno
    with servicio.cooperativa.begin() as conn:
        with pytest.raises(HTTPException) as error:
            verificar_alta(conn, ORG, AGENCIA, HOY, SALIDA)
        assert causa(error.value)[0] == "FUNCION_NO_DISPONIBLE"
        conn.execute(
            text("""
            UPDATE v SET Valor='true' FROM Parametros.ParametroValor v
              JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
            WHERE p.Clave=:clave
        """),
            {"clave": SALIDA},
        )
        with pytest.raises(HTTPException) as error:
            verificar_alta(conn, ORG, AGENCIA, HOY, SALIDA)
        assert causa(error.value)[0] == "CONFIGURACION_INTERBANCARIA_INCOMPLETA"
        conn.rollback()
    for base, sufijo in ((coop, "cooperativa"), (seg, "seguridad")):
        _lote(
            base,
            (
                BACKEND / "scripts/sql/verificacion" / f"e7_interbancarias_{sufijo}.sql"
            ).read_text(encoding="utf-8"),
        )


def test_enlace_se_revierte_si_no_confirma_seguridad(entorno, monkeypatch):
    servicio, _, _ = entorno
    intencion = _intencion()
    original = Correlacion.vincular

    def perder_antes_de_commit(self, conn, solicitud):
        original(self, conn, solicitud)
        raise SQLAlchemyError("fallo simulado antes del commit")

    monkeypatch.setattr(Correlacion, "vincular", perder_antes_de_commit)
    with pytest.raises(SQLAlchemyError):
        servicio.solicitar(
            AUTOR,
            CODIGO,
            intencion.objetivo,
            intencion.contenido,
            HOY,
            ContextoAuditoria(),
            correlacion=Correlacion(intencion),
        )
    assert _decision(servicio, intencion) is None
    with servicio.seguridad.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT COUNT(*) FROM Seguridad.SolicitudAprobacion WHERE IdObjetivo=:id"
                ),
                {"id": intencion.id_objetivo},
            )
            == 0
        )


def test_reinicio_y_respuesta_perdida_tras_commit(entorno, monkeypatch):
    servicio, _, _ = entorno
    intencion = _intencion()
    trabajo = _encolar(servicio, intencion)
    assert _encolar(servicio, intencion) == trabajo
    with pytest.raises(HTTPException) as error:
        _encolar(servicio, replace(intencion, contenido={"distinto": True}))
    assert causa(error.value)[0] == "CORRELACION_INCOMPATIBLE"
    original = servicio.solicitar

    def perder_respuesta(*args, **kwargs):
        original(*args, **kwargs)
        raise SQLAlchemyError("conexión perdida después del commit")

    with monkeypatch.context() as m:
        m.setattr(servicio, "solicitar", perder_respuesta)
        assert Recuperador(servicio).procesar_uno(ORG)
    decision = _decision(servicio, intencion)
    assert decision is not None and decision.id_solicitud is not None
    assert _ver(servicio, intencion, "Publicar")["Intentos"] == 1
    _vence(servicio, intencion)
    _procesar(servicio)
    assert _ver(servicio, intencion, "Publicar")["IdSolicitud"] == decision.id_solicitud
    with pytest.raises(HTTPException) as error:
        servicio.aprobar(AUTOR, decision.id_solicitud, None, ContextoAuditoria())
    assert causa(error.value)[0] == "APROBADOR_ES_SOLICITANTE"
    servicio.aprobar(OTORGA, decision.id_solicitud, None, ContextoAuditoria())
    _vence(servicio, intencion)
    _procesar(servicio)
    assert _ver(servicio, intencion, "Observar")["Resultado"] == "Ejecutada"


def test_trabajadores_concurrentes_y_token_caducado(entorno):
    servicio, _, _ = entorno
    intencion = _intencion()
    _encolar(servicio, intencion)
    barrera = Barrier(2)

    def tomar():
        barrera.wait()
        with servicio.cooperativa.begin() as conn:
            return trabajos.tomar(conn, ORG, 60)

    with ThreadPoolExecutor(2) as pool:
        tomados = [x for x in pool.map(lambda _: tomar(), range(2)) if x is not None]
    assert len(tomados) == 1
    _vence(servicio, intencion)
    with servicio.cooperativa.begin() as conn:
        nueva = trabajos.tomar(conn, ORG, 60)
        assert nueva is not None and nueva.id == tomados[0].id
        assert not trabajos.resolver(conn, tomados[0], estado="Hecho")
        assert trabajos.resolver(conn, nueva, estado="Pendiente")
    _procesar(servicio)


def test_cancelacion_concurrente_con_publicacion_reintegro_unico(entorno):
    servicio, _, _ = entorno
    intencion = _intencion(obligacion=True)
    _encolar(servicio, intencion)
    _encolar(servicio, intencion, "Cancelar")
    barrera = Barrier(2)

    def competir():
        barrera.wait()
        return Recuperador(servicio).procesar_uno(ORG)

    def efecto_sintetico(conn, trabajo, decision):
        conn.execute(
            text("""
            INSERT Transacciones.InterbancariaEvento (IdOrganizacion,IdAgencia,TipoObjetivo,IdObjetivo,Evento,Actor,Correlacion)
            VALUES (:org,'001','TRABAJO',:id,'QA_REINTEGRO','sistema',:corr)
        """),
            {"id": trabajo.id, "org": ORG, "corr": str(intencion.correlacion)},
        )

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: competir(), range(2)))
    _vence(servicio, intencion)
    _procesar(servicio, reintegrar=efecto_sintetico)
    decision = _decision(servicio, intencion)
    assert decision is not None and decision.estado == "Cancelada"
    assert _ver(servicio, intencion, "Reintegrar")["Estado"] == "Hecho"
    _procesar(servicio, reintegrar=efecto_sintetico)
    with servicio.cooperativa.connect() as conn:
        assert (
            conn.scalar(
                text("""
            SELECT COUNT(*) FROM Transacciones.InterbancariaEvento WHERE Correlacion=:corr AND Evento='QA_REINTEGRO'
        """),
                {"corr": str(intencion.correlacion)},
            )
            == 1
        )


def test_reintegro_bloqueado_permanece_para_revision(entorno):
    servicio, coop, seg = entorno
    intencion = _intencion(obligacion=True)
    _encolar(servicio, intencion)
    _procesar(servicio)
    decision = _decision(servicio, intencion)
    assert decision is not None and decision.id_solicitud is not None
    servicio.resolver(
        OTORGA, decision.id_solicitud, "Rechazada", "QA", ContextoAuditoria()
    )
    _vence(servicio, intencion)
    _procesar(servicio)
    reintegro = _ver(servicio, intencion, "Reintegrar")
    assert (reintegro["Estado"], reintegro["Obligacion"], reintegro["CodigoError"]) == (
        "Revision",
        True,
        "REINTEGRO_NO_CONFIGURADO",
    )
    trabajo = _encolar(servicio, intencion, "Reintegrar")
    with servicio.cooperativa.begin() as conn:
        assert not trabajos.reactivar(conn, trabajo, ORG, "002", "sistema", "QA")
        assert trabajos.reactivar(conn, trabajo, ORG, AGENCIA, "sistema", "QA")
        assert (
            conn.scalar(
                text("""
            SELECT COUNT(*) FROM Transacciones.InterbancariaEvento WHERE IdObjetivo=:id AND Evento='REACTIVADO'
        """),
                {"id": trabajo},
            )
            == 1
        )
    _procesar(servicio)
    with pytest.raises(pyodbc.Error, match="58213"):
        _migrar(coop, INFRA, "down")
    with pytest.raises(pyodbc.Error, match="58213"):
        _migrar(seg, CORRELACION, "down")


def test_permiso_y_alcance_en_publicacion(entorno):
    servicio, _, _ = entorno
    intencion = _intencion()
    for actor in (
        replace(AUTOR, permisos=frozenset()),
        replace(AUTOR, agencias=("002",)),
    ):
        with pytest.raises(HTTPException):
            servicio.solicitar(
                actor,
                CODIGO,
                intencion.objetivo,
                intencion.contenido,
                HOY,
                ContextoAuditoria(),
                correlacion=Correlacion(intencion),
            )
    assert _decision(servicio, intencion) is None


def test_archivo_hash_y_unicidad_de_referencia(entorno):
    servicio, _, _ = entorno
    with servicio.cooperativa.begin() as conn:
        lote = conn.execute(
            text("""
            INSERT Transacciones.LoteInterbancario
                (IdOrganizacion,IdAgencia,Sentido,Estado,Clave,FechaCorte,IdFechaContable,
                 VersionFormato,Cantidad,MontoTotal,Archivo,CreadoPor)
            OUTPUT inserted.IdLote,inserted.HashArchivo
            SELECT TOP (1) :org,'001','E','Validado',:clave,SYSUTCDATETIME(),IdFechaContable,
                'qa',2,20,0x616263,'qa'
            FROM Contabilidad.FechaContable
        """),
            {"org": ORG, "clave": uuid4().hex},
        ).one()
        assert bytes(lote.HashArchivo) == hashlib.sha256(b"abc").digest()
        conn.execute(
            text("""
            INSERT Transacciones.TransferenciaRecibida
                (IdLote,IdOrganizacion,IdAgencia,NumeroLinea,RedReferencia,Referencia,CuentaDestino,
                 Ordenante,Monto,Estado,ReservaReferencia)
            SELECT :lote,:org,'001',n,'QA',:ref,'00001','QA',10,'Pendiente',0
            FROM (VALUES (1),(2)) v(n)
        """),
            {"lote": lote.IdLote, "org": ORG, "ref": uuid4().hex},
        )
        conn.execute(
            text("""
            UPDATE Transacciones.TransferenciaRecibida SET Estado='EnTransito',ReservaReferencia=1
            WHERE IdLote=:id AND NumeroLinea=1
        """),
            {"id": lote.IdLote},
        )
    with pytest.raises(IntegrityError), servicio.cooperativa.begin() as conn:
        conn.execute(
            text("""
            UPDATE Transacciones.TransferenciaRecibida SET Estado='EnTransito',ReservaReferencia=1
            WHERE IdLote=:id AND NumeroLinea=2
        """),
            {"id": lote.IdLote},
        )
    with pytest.raises(IntegrityError), servicio.cooperativa.begin() as conn:
        conn.execute(
            text("""
            UPDATE Transacciones.TransferenciaRecibida SET SentidoLote='S'
            WHERE IdLote=:id AND NumeroLinea=2
        """),
            {"id": lote.IdLote},
        )


def test_reversion_cooperativa_y_agotamiento_de_reintentos(entorno, monkeypatch):
    servicio, _, _ = entorno
    intencion = _intencion(obligacion=True)
    with (
        pytest.raises(RuntimeError, match="fallo sintético"),
        servicio.cooperativa.begin() as conn,
    ):
        trabajos.encolar(conn, intencion, "Publicar")
        raise RuntimeError("fallo sintético")
    assert _ver(servicio, intencion, "Publicar") is None
    _encolar(servicio, intencion)

    def sin_seguridad(correlacion):
        raise SQLAlchemyError("SeguridadDB temporalmente inaccesible")

    with monkeypatch.context() as m:
        worker = Recuperador(servicio, max_intentos=1)
        m.setattr(worker, "_decision", sin_seguridad)
        assert worker.procesar_uno(ORG)
    trabajo = _ver(servicio, intencion, "Publicar")
    assert (trabajo["Estado"], trabajo["Intentos"], trabajo["Obligacion"]) == (
        "Revision",
        1,
        True,
    )
    assert _decision(servicio, intencion) is None
    id_ = _encolar(servicio, intencion)
    with servicio.cooperativa.begin() as conn:
        assert trabajos.reactivar(conn, id_, ORG, AGENCIA, "sistema", "QA")
    _procesar(servicio)
    assert _ver(servicio, intencion, "Publicar")["Estado"] == "Hecho"


def test_aprobacion_y_cancelacion_compiten_sin_reintegro_incorrecto(entorno):
    servicio, _, _ = entorno
    intencion = _intencion(obligacion=True)
    _encolar(servicio, intencion)
    _procesar(servicio)
    decision = _decision(servicio, intencion)
    assert decision is not None and decision.id_solicitud is not None
    solicitud = decision.id_solicitud
    _encolar(servicio, intencion, "Cancelar")
    barrera = Barrier(2)

    def aprobar():
        barrera.wait()
        try:
            servicio.aprobar(OTORGA, solicitud, None, ContextoAuditoria())
        except HTTPException as error:
            assert error.status_code == 409

    def cancelar():
        barrera.wait()
        Recuperador(servicio).procesar_uno(ORG)

    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(aprobar), pool.submit(cancelar)
        a.result()
        b.result()
    _vence(servicio, intencion)
    _procesar(servicio)
    decision = _decision(servicio, intencion)
    assert decision is not None and decision.estado in {"Ejecutada", "Cancelada"}
    reintegro = _ver(servicio, intencion, "Reintegrar")
    assert (reintegro is not None) == (decision.estado == "Cancelada")


def test_cierre_contable_difiere_reintegro_y_revierte_efecto_parcial(entorno):
    servicio, _, _ = entorno
    intencion = _intencion(obligacion=True)
    _encolar(servicio, intencion, "Cancelar")
    intentos = 0

    def reintegrar(conn, trabajo, decision):
        nonlocal intentos
        conn.execute(
            text("""
            INSERT Transacciones.InterbancariaEvento (IdOrganizacion,IdAgencia,TipoObjetivo,IdObjetivo,Evento,Actor,Correlacion)
            VALUES (:org,'001','TRABAJO',:id,'QA_CIERRE_REINTEGRO','sistema',:corr)
        """),
            {"id": trabajo.id, "org": ORG, "corr": str(intencion.correlacion)},
        )
        intentos += 1
        if intentos == 1:
            raise HTTPException(409, {"code": "DIA_CERRADO"})

    def cantidad_eventos():
        with servicio.cooperativa.connect() as conn:
            return conn.scalar(
                text("""
                SELECT COUNT(*) FROM Transacciones.InterbancariaEvento
                WHERE Correlacion=:corr AND Evento='QA_CIERRE_REINTEGRO'
            """),
                {"corr": str(intencion.correlacion)},
            )

    _procesar(servicio, reintegrar=reintegrar)
    trabajo = _ver(servicio, intencion, "Reintegrar")
    assert (trabajo["Estado"], trabajo["CodigoError"], trabajo["Obligacion"]) == (
        "Pendiente",
        "DIA_CERRADO",
        True,
    )
    assert cantidad_eventos() == 0
    _vence(servicio, intencion)
    _procesar(servicio, reintegrar=reintegrar)
    assert _ver(servicio, intencion, "Reintegrar")["Estado"] == "Hecho"
    assert cantidad_eventos() == 1
