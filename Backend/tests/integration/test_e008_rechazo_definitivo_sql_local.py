"""E0-08 sobre copias desechables de las bases E7 locales.

La operacion de prueba usa el catalogo real de TRX-REVERSAR (base cooperativa) con un
manejador propio que deja un efecto en una tabla de la copia, dentro de la misma
transaccion que el comprobante. Asi se cuenta cualquier duplicidad del efecto.
"""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from threading import Event
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.modules.aprobaciones import tareas
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan, Registro
from app.modules.aprobaciones.servicio import RECUPERACION, Servicio, causa
from tests.copias_sql import conexion_migracion, copia_desechable, ejecutar_lote, motor

pytestmark = pytest.mark.skipif(
    os.getenv("E008_SQL_LOCAL") != "1",
    reason="Requiere las bases E7 locales de laboratorio",
)

MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations" / "cooperativa"
SUBIDA = MIGRACIONES / "202612121000_e008_maximo_intentos_recuperacion.up.sql"
BAJADA = MIGRACIONES / "202612121000_e008_maximo_intentos_recuperacion.down.sql"
CODIGO = "TRX-REVERSAR"
TIPO = "QA_E008"
HOY = date(2026, 12, 12)
CONTEXTO = ContextoAuditoria("sesion-qa", "127.0.0.1", "qa-e008", "QA_SQL_LOCAL")


@pytest.fixture(scope="module")
def bases() -> Iterator[tuple[str, str]]:
    cooperativa = copia_desechable(
        "CooperativaDB_E7_Actual_Lab", "CooperativaDB_E008_Lab"
    )
    seguridad = copia_desechable("SeguridadDB_E7_Actual_Lab", "SeguridadDB_E008_Lab")
    coop = next(cooperativa)
    seg = next(seguridad)
    try:
        with conexion_migracion(coop) as conn:
            conn.execute(
                "IF OBJECT_ID('dbo.QA_E008_Efecto','U') IS NULL "
                "CREATE TABLE dbo.QA_E008_Efecto(IdSolicitud bigint NOT NULL)"
            )
        yield coop, seg
    finally:
        for generador in (cooperativa, seguridad):
            next(generador, None)


@dataclass
class Efecto:
    """Manejador de prueba: el efecto se registra antes de cualquier fallo inyectado."""

    fallos: list[BaseException] = field(default_factory=list)
    pausa: Event | None = None
    en_curso: Event = field(default_factory=Event)

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return "v1"

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        return Plan({"n": 1}, {"efecto": 0}, {"efecto": 1}, "v1")

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        conn.execute(
            text("INSERT dbo.QA_E008_Efecto(IdSolicitud) VALUES(:id)"),
            {"id": id_solicitud},
        )
        self.en_curso.set()
        if self.pausa is not None:
            assert self.pausa.wait(20)
        if self.fallos:
            raise self.fallos.pop(0)


@dataclass
class Entorno:
    cooperativa: Engine
    seguridad: Engine
    org: str
    solicitante: Actor
    aprobador: Actor
    administrador: Actor
    efecto: Efecto
    servicio: Servicio

    def nuevo_servicio(self, **extra: Any) -> Servicio:
        registro = Registro()
        registro.agregar(
            Operacion(
                CODIGO,
                TIPO,
                "cooperativa",
                frozenset({"CAJERO", "SUPERVISOR"}),
                "trx-aprobar-reverso",
                self.efecto,
                aplicar_diferido=True,
                **extra,
            )
        )
        actores = {
            a.sujeto: a for a in (self.solicitante, self.aprobador, self.administrador)
        }
        return Servicio(
            self.seguridad, self.cooperativa, registro, lambda s, _: actores[s]
        )

    def solicitar(self) -> int:
        objetivo = Objetivo(TIPO, uuid4().hex[:12], "001")
        return self.servicio.solicitar(
            self.solicitante, CODIGO, objetivo, {}, HOY, CONTEXTO
        )

    def fila(self, id_: int) -> dict[str, Any]:
        with self.seguridad.connect() as c:
            return dict(
                c.execute(
                    text(
                        "SELECT * FROM Seguridad.SolicitudAprobacion WHERE IdSolicitud=:id"
                    ),
                    {"id": id_},
                )
                .mappings()
                .one()
            )

    def efectos(self, id_: int) -> int:
        with self.cooperativa.connect() as c:
            return c.execute(
                text("SELECT COUNT(*) FROM dbo.QA_E008_Efecto WHERE IdSolicitud=:id"),
                {"id": id_},
            ).scalar_one()

    def comprobantes(self, id_: int) -> int:
        with self.cooperativa.connect() as c:
            return c.execute(
                text(
                    "SELECT COUNT(*) FROM Seguridad.AprobacionAplicada WHERE IdOrganizacion=:org AND IdSolicitud=:id"
                ),
                {"org": self.org, "id": id_},
            ).scalar_one()

    def eventos(self, id_: int) -> list[dict[str, Any]]:
        with self.seguridad.connect() as c:
            return [
                dict(f)
                for f in c.execute(
                    text(
                        "SELECT EstadoAnterior,EstadoNuevo,Sujeto,Comentario FROM Seguridad.SolicitudAprobacionEvento WHERE IdSolicitud=:id ORDER BY IdEvento"
                    ),
                    {"id": id_},
                ).mappings()
            ]

    def auditoria_resuelta(self, id_: int) -> list[str]:
        with self.seguridad.connect() as c:
            return list(
                c.execute(
                    text("""
                        SELECT Contenido FROM Auditoria.EventoPendiente
                        WHERE CodigoEvento='APR_SOLICITUD_RESUELTA'
                          AND JSON_VALUE(Contenido,'$.idSolicitud')=:id
                          AND JSON_VALUE(Contenido,'$.cambios.estado')='Fallida'
                    """),
                    {"id": str(id_)},
                ).scalars()
            )

    def recuperar(self, monkeypatch, servicio: Servicio | None = None) -> Any:
        monkeypatch.setattr(
            "app.modules.tarjetas.aprobacion.reconciliar", lambda *_: (0, 0, 0)
        )
        return tareas.recuperar(servicio or self.servicio, self.org)


@pytest.fixture
def entorno(bases) -> Entorno:
    cooperativa, seguridad = bases
    org = f"org-e008-{uuid4().hex[:8]}"
    solicitante = Actor(
        "qa-e008-cajero", org, None, 801, ("CAJERO",), frozenset(), ("001",)
    )
    aprobador = Actor(
        "qa-e008-supervisor",
        org,
        None,
        802,
        ("SUPERVISOR",),
        frozenset({"trx-aprobar-reverso"}),
        ("001",),
    )
    administrador = Actor(
        "qa-e008-admin",
        org,
        None,
        803,
        ("SUPERVISOR",),
        frozenset({"trx-aprobar-reverso"}),
        ("001",),
    )
    entorno = Entorno(
        motor(cooperativa),
        motor(seguridad),
        org,
        solicitante,
        aprobador,
        administrador,
        Efecto(),
        None,  # type: ignore[arg-type]
    )
    entorno.servicio = entorno.nuevo_servicio()
    return entorno


def _parametro(entorno: Entorno, valor: str) -> None:
    with entorno.cooperativa.begin() as c:
        c.execute(
            text("""
                UPDATE v SET Valor=:valor FROM Parametros.ParametroValor v
                JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
                WHERE p.Clave='APR_MAX_INTENTOS_RECUPERACION'
            """),
            {"valor": valor},
        )


# --------------------------------------------------------------------------- #
# Migracion del parametro
# --------------------------------------------------------------------------- #


def test_migracion_parametro_sube_baja_y_es_idempotente(bases):
    cooperativa, _ = bases

    def valores(conn):
        return conn.execute("""
            SELECT p.ValorMinimo,p.ValorMaximo,p.EsSensible,v.Valor
            FROM Parametros.Parametro p
            LEFT JOIN Parametros.ParametroValor v ON v.IdParametro=p.IdParametro
            WHERE p.Clave='APR_MAX_INTENTOS_RECUPERACION'
        """).fetchall()

    with conexion_migracion(cooperativa) as conn:
        for _ in range(2):
            ejecutar_lote(conn, SUBIDA.read_text(encoding="utf-8"))
        ((minimo, maximo, sensible, valor),) = valores(conn)
        assert (minimo, maximo, sensible, valor) == (1, 100, True, "10")
        ejecutar_lote(conn, BAJADA.read_text(encoding="utf-8"))
        assert valores(conn) == []
        ejecutar_lote(conn, BAJADA.read_text(encoding="utf-8"))
        ejecutar_lote(conn, SUBIDA.read_text(encoding="utf-8"))
        conn.execute("""
            UPDATE v SET Valor='7' FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
            WHERE p.Clave='APR_MAX_INTENTOS_RECUPERACION'
        """)
        with pytest.raises(Exception, match="57822"):
            ejecutar_lote(conn, BAJADA.read_text(encoding="utf-8"))
        assert valores(conn)[0][3] == "7"
        conn.execute("""
            UPDATE v SET Valor='10' FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
            WHERE p.Clave='APR_MAX_INTENTOS_RECUPERACION'
        """)
        conn.execute("EXEC sys.sp_set_session_context N'migration_database', N'otra'")
        with pytest.raises(Exception, match="57820"):
            ejecutar_lote(conn, SUBIDA.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# Escenarios de ejecucion
# --------------------------------------------------------------------------- #


def test_aprobada_y_aplicada(entorno):
    id_ = entorno.solicitar()
    resultado = entorno.servicio.aprobar(entorno.aprobador, id_, None, CONTEXTO)
    assert resultado["estado"] == "Ejecutada"
    assert entorno.fila(id_)["EnCurso"] is False
    assert (entorno.efectos(id_), entorno.comprobantes(id_)) == (1, 1)


def test_error_temporal_y_recuperacion(entorno, monkeypatch):
    id_ = entorno.solicitar()
    entorno.efecto.fallos.append(problema(503, "SERVICIO_OCUPADO", "Ocupado."))
    with pytest.raises(HTTPException, match=RECUPERACION):
        entorno.servicio.aprobar(entorno.aprobador, id_, None, CONTEXTO)
    fila = entorno.fila(id_)
    assert (fila["Estado"], fila["Intentos"], fila["CodigoError"]) == (
        "Aprobada",
        1,
        "SERVICIO_OCUPADO",
    )
    assert entorno.efectos(id_) == 0
    entorno.recuperar(monkeypatch)
    assert entorno.fila(id_)["Estado"] == "Ejecutada"
    assert (entorno.efectos(id_), entorno.comprobantes(id_)) == (1, 1)


def test_rechazo_definitivo_sin_reintentos_y_con_motivo(entorno, monkeypatch):
    id_ = entorno.solicitar()
    entorno.efecto.fallos.append(
        problema(
            409, "REVERSO_NO_SOPORTADO", "La cuenta ya tiene una liquidación aprobada."
        )
    )
    with pytest.raises(HTTPException) as error:
        entorno.servicio.aprobar(entorno.aprobador, id_, None, CONTEXTO)
    assert causa(error.value)[0] == "REVERSO_NO_SOPORTADO"
    fila = entorno.fila(id_)
    assert (fila["Estado"], fila["EnCurso"], fila["CodigoError"], fila["Intentos"]) == (
        "Fallida",
        False,
        "REVERSO_NO_SOPORTADO",
        0,
    )
    assert entorno.eventos(id_)[-1]["Comentario"] == (
        "La cuenta ya tiene una liquidación aprobada."
    )
    (auditoria,) = entorno.auditoria_resuelta(id_)
    assert '"codigo":"REVERSO_NO_SOPORTADO"' in auditoria
    assert '"motivo":"La cuenta ya tiene una liquidaci' in auditoria
    assert (entorno.efectos(id_), entorno.comprobantes(id_)) == (0, 0)
    entorno.recuperar(monkeypatch)
    assert entorno.fila(id_)["Estado"] == "Fallida" and entorno.efectos(id_) == 0


def test_agotamiento_de_reintentos(entorno, monkeypatch, bases):
    with conexion_migracion(bases[0]) as conn:
        ejecutar_lote(conn, SUBIDA.read_text(encoding="utf-8"))
    _parametro(entorno, "2")
    try:
        id_ = entorno.solicitar()
        entorno.efecto.fallos.extend(
            problema(503, "SERVICIO_OCUPADO", "Ocupado.") for _ in range(10)
        )
        with pytest.raises(HTTPException):
            entorno.servicio.aprobar(entorno.aprobador, id_, None, CONTEXTO)
        for _ in range(4):
            entorno.recuperar(monkeypatch)
        fila = entorno.fila(id_)
        assert (fila["Estado"], fila["Intentos"]) == ("Aprobada", 2)
        assert len(entorno.efecto.fallos) == 8  # solo dos intentos reales
        assert entorno.recuperar(monkeypatch).errores >= 1
        assert entorno.efectos(id_) == 0
    finally:
        _parametro(entorno, "10")


def test_resolucion_administrativa_autorizada_y_sin_permiso(entorno):
    id_ = entorno.solicitar()
    entorno.efecto.fallos.append(problema(503, "SERVICIO_OCUPADO", "Ocupado."))
    with pytest.raises(HTTPException):
        entorno.servicio.aprobar(entorno.aprobador, id_, None, CONTEXTO)
    for actor in (
        entorno.solicitante,
        Actor(
            "qa-e008-sin",
            entorno.org,
            None,
            804,
            ("SUPERVISOR",),
            frozenset(),
            ("001",),
        ),
    ):
        with pytest.raises(HTTPException) as error:
            entorno.servicio.cerrar_fallida(actor, id_, "Motivo", CONTEXTO)
        assert error.value.status_code == 403
    assert entorno.fila(id_)["Estado"] == "Aprobada"
    resultado = entorno.servicio.cerrar_fallida(
        entorno.administrador, id_, "Cliente desistió", CONTEXTO
    )
    assert resultado["estado"] == "Fallida"
    fila = entorno.fila(id_)
    assert (fila["Estado"], fila["EnCurso"], fila["CodigoError"]) == (
        "Fallida",
        False,
        "SERVICIO_OCUPADO",
    )
    assert fila["ResueltoPor"] == entorno.aprobador.sujeto
    evento = entorno.eventos(id_)[-1]
    assert (evento["Sujeto"], evento["Comentario"]) == (
        entorno.administrador.sujeto,
        "Cliente desistió",
    )
    (auditoria,) = entorno.auditoria_resuelta(id_)
    assert '"resolucion":"Administrativa"' in auditoria
    assert "desisti" not in auditoria
    assert entorno.efectos(id_) == 0
    # El objetivo queda libre: se puede volver a solicitar.
    assert entorno.solicitar() > id_


def test_dos_procesos_recuperan_la_misma_solicitud(entorno):
    id_ = entorno.solicitar()
    entorno.efecto.fallos.append(problema(503, "SERVICIO_OCUPADO", "Ocupado."))
    with pytest.raises(HTTPException):
        entorno.servicio.aprobar(entorno.aprobador, id_, None, CONTEXTO)
    entorno.efecto.en_curso.clear()
    entorno.efecto.pausa = Event()
    otro = entorno.nuevo_servicio()

    def ejecutar(servicio):
        try:
            return servicio.ejecutar(id_, entorno.org, None, CONTEXTO)["estado"]
        except HTTPException as error:
            return causa(error)[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        primero = pool.submit(ejecutar, entorno.servicio)
        assert entorno.efecto.en_curso.wait(20)
        segundo = pool.submit(ejecutar, otro)
        entorno.efecto.pausa.set()
        resultados = sorted([primero.result(60), segundo.result(60)])
    entorno.efecto.pausa = None
    assert "Ejecutada" in resultados
    assert set(resultados) <= {"Ejecutada", RECUPERACION}
    assert entorno.fila(id_)["Estado"] == "Ejecutada"
    assert (entorno.efectos(id_), entorno.comprobantes(id_)) == (1, 1)


def test_reinicio_del_backend_durante_la_aplicacion(entorno, monkeypatch):
    id_ = entorno.solicitar()
    entorno.efecto.fallos.append(SystemExit("proceso detenido"))
    with pytest.raises(SystemExit):
        entorno.servicio.aprobar(entorno.aprobador, id_, None, CONTEXTO)
    fila = entorno.fila(id_)
    assert fila["Estado"] == "Aprobada" and entorno.efectos(id_) == 0
    # Un proceso nuevo (otro Servicio) retoma la misma solicitud una sola vez.
    entorno.recuperar(monkeypatch, entorno.nuevo_servicio())
    assert entorno.fila(id_)["Estado"] == "Ejecutada"
    assert (entorno.efectos(id_), entorno.comprobantes(id_)) == (1, 1)


@pytest.mark.parametrize("agotada", [False, True])
def test_fallo_tras_confirmar_destino_antes_de_cerrar(entorno, monkeypatch, agotada):
    id_ = entorno.solicitar()
    original = entorno.servicio._terminar

    def fallar(*args):
        raise SQLAlchemyError("Fallo controlado antes de confirmar SeguridadDB")

    monkeypatch.setattr(entorno.servicio, "_terminar", fallar)
    with pytest.raises(HTTPException, match=RECUPERACION):
        entorno.servicio.aprobar(entorno.aprobador, id_, None, CONTEXTO)
    monkeypatch.setattr(entorno.servicio, "_terminar", original)
    assert entorno.fila(id_)["Estado"] == "Aprobada"
    assert (entorno.efectos(id_), entorno.comprobantes(id_)) == (1, 1)
    if agotada:
        monkeypatch.setattr(tareas, "maximo_intentos", lambda _s: 0)
    # La resolucion administrativa nunca cierra como Fallida algo ya aplicado.
    with entorno.seguridad.begin() as c:
        c.execute(
            text(
                "UPDATE Seguridad.SolicitudAprobacion SET Intentos=1 WHERE IdSolicitud=:id"
            ),
            {"id": id_},
        )
    with pytest.raises(HTTPException, match="APROBACION_APLICADA"):
        entorno.servicio.cerrar_fallida(entorno.administrador, id_, "Motivo", CONTEXTO)
    entorno.recuperar(monkeypatch)
    assert entorno.fila(id_)["Estado"] == "Ejecutada"
    assert (entorno.efectos(id_), entorno.comprobantes(id_)) == (1, 1)


def test_cierre_administrativo_y_aplicacion_concurrentes(entorno):
    id_ = entorno.solicitar()
    entorno.efecto.fallos.append(problema(503, "SERVICIO_OCUPADO", "Ocupado."))
    with pytest.raises(HTTPException):
        entorno.servicio.aprobar(entorno.aprobador, id_, None, CONTEXTO)
    entorno.efecto.en_curso.clear()
    entorno.efecto.pausa = Event()

    def aplicar():
        try:
            return entorno.servicio.ejecutar(id_, entorno.org, None, CONTEXTO)["estado"]
        except HTTPException as error:
            return causa(error)[0]

    def cerrar():
        try:
            return entorno.nuevo_servicio().cerrar_fallida(
                entorno.administrador, id_, "Cierre concurrente", CONTEXTO
            )["estado"]
        except HTTPException as error:
            return causa(error)[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        aplicacion = pool.submit(aplicar)
        assert entorno.efecto.en_curso.wait(20)
        cierre = pool.submit(cerrar)
        entorno.efecto.pausa.set()
        resultados = (aplicacion.result(60), cierre.result(60))
    entorno.efecto.pausa = None
    estado = entorno.fila(id_)["Estado"]
    if estado == "Ejecutada":
        assert (entorno.efectos(id_), entorno.comprobantes(id_)) == (1, 1)
        assert resultados[1] in ("APROBACION_APLICADA", "SOLICITUD_NO_PENDIENTE")
    else:
        assert estado == "Fallida"
        assert (entorno.efectos(id_), entorno.comprobantes(id_)) == (0, 0)


# --------------------------------------------------------------------------- #
# Compatibilidad con solicitudes existentes
# --------------------------------------------------------------------------- #


def test_solicitudes_historicas_y_aprobadas_existentes(entorno, monkeypatch):
    # Una aprobada del codigo anterior: muchos intentos y el codigo generico.
    legado = entorno.solicitar()
    entorno.efecto.fallos.append(problema(503, "SERVICIO_OCUPADO", "Ocupado."))
    with pytest.raises(HTTPException):
        entorno.servicio.aprobar(entorno.aprobador, legado, None, CONTEXTO)
    with entorno.seguridad.begin() as c:
        c.execute(
            text("""
                UPDATE Seguridad.SolicitudAprobacion
                SET Intentos=500,CodigoError='APROBACION_PENDIENTE_RECUPERACION'
                WHERE IdSolicitud=:id
            """),
            {"id": legado},
        )
    # Una aprobada sin fallos previos (aprobada antes del despliegue).
    vigente = entorno.solicitar()
    entorno.efecto.fallos.append(SystemExit("despliegue"))
    with pytest.raises(SystemExit):
        entorno.servicio.aprobar(entorno.aprobador, vigente, None, CONTEXTO)
    ejecutada = entorno.solicitar()
    entorno.servicio.aprobar(entorno.aprobador, ejecutada, None, CONTEXTO)

    entorno.recuperar(monkeypatch)
    assert entorno.fila(legado)["Estado"] == "Aprobada"
    assert entorno.efectos(legado) == 0  # agotada: no se vuelve a aplicar
    assert entorno.fila(vigente)["Estado"] == "Ejecutada"
    assert entorno.efectos(vigente) == 1
    assert entorno.fila(ejecutada)["Estado"] == "Ejecutada"
    assert entorno.efectos(ejecutada) == 1
    entorno.servicio.cerrar_fallida(
        entorno.administrador, legado, "Revisada tras el despliegue", CONTEXTO
    )
    fila = entorno.fila(legado)
    assert (fila["Estado"], fila["CodigoError"]) == (
        "Fallida",
        "APROBACION_PENDIENTE_RECUPERACION",
    )
