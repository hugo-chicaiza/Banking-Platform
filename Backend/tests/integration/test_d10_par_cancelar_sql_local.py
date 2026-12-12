"""PAR-CANCELAR (D10) sobre copias desechables de las bases E7 locales (nunca Azure).

Cubre la ruta DELETE (202 sensible, 204 no sensible), los seis casos de autorización,
la restauración de la cadena de vigencias sin borrar filas, la exclusión con PAR-EDITAR,
el cambio de fecha y de versión entre la solicitud y la ejecución, el rechazo sin
efectos, la recuperación idempotente y la migración de SeguridadDB. Las identidades
son sintéticas, con permisos efectivos explícitos (no dependen de WorkOS).
"""

import json
import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from threading import Barrier
from typing import Any
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database.db import cooperativa
from app.core.security import secciones
from app.main import app
from app.modules.aprobaciones import router as aprobaciones
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio, causa
from app.modules.parametros import general
from app.modules.parametros import mantenimiento as m
from app.modules.parametros import service as parametros_servicio
from app.modules.seguridad.schemas import AccesosEfectivos
from tests.copias_sql import ODBC, conexion_migracion, copia_desechable, ejecutar_lote
from tests.copias_sql import motor as crear_motor
from tests.integration.test_d10_sql_local import (
    A_BAJADA,
    A_SUBIDA,
    ACTORES,
    ADMIN_B,
    ADMIN_CAJERO_002,
    ADMIN_SIN,
    CATALOGO,
    CONTEXTO,
    E710,
    HOY,
    ORG,
    RAIZ,
    SOLICITANTE,
    SUPERVISOR,
    SUPERVISOR_002,
    SUPERVISOR_SIN,
    con_constancia,
    reversion,
)
from tests.sesion import USUARIO, simular_sesion

pytestmark = pytest.mark.skipif(
    os.getenv("E7_D10_SQL_LOCAL") != "1",
    reason="Requiere las bases E7 locales de laboratorio",
)

SEGURIDAD = RAIZ / "migrations" / "seguridad"
SUBIDA = SEGURIDAD / "202612121420_d10_par_cancelar.up.sql"
BAJADA = SEGURIDAD / "202612121420_d10_par_cancelar.down.sql"
AGENCIA = "001"


def _ejecutar(base: str, sql: str) -> None:
    with closing(conexion_migracion(base)) as conn:
        ejecutar_lote(conn, sql)


def _consulta(base: str, sql: str, *params: Any) -> list[tuple]:
    with closing(pyodbc.connect(ODBC + f"DATABASE={base}", autocommit=True)) as c:
        cursor = c.execute(sql, *params)
        return [tuple(r) for r in cursor.fetchall()] if cursor.description else []


@pytest.fixture(scope="module")
def bases() -> Iterator[tuple[str, str]]:
    cooperativa_ = copia_desechable("CooperativaDB_E7_Actual_Lab", "CooperativaDB_D10C")
    seguridad = copia_desechable("SeguridadDB_E7_Actual_Lab", "SeguridadDB_D10C")
    coop = next(cooperativa_)
    seg = next(seguridad)
    try:
        _ejecutar(seg, CATALOGO.read_text(encoding="utf-8"))
        _ejecutar(seg, SUBIDA.read_text(encoding="utf-8"))
        _ejecutar(coop, E710.read_text(encoding="utf-8"))
        _ejecutar(coop, A_SUBIDA.read_text(encoding="utf-8"))
        yield coop, seg
    finally:
        for generador in (cooperativa_, seguridad):
            next(generador, None)


@pytest.fixture(scope="module")
def motores(bases) -> Iterator[tuple[Engine, Engine]]:
    coop, seg = crear_motor(bases[0]), crear_motor(bases[1])
    yield coop, seg
    coop.dispose()
    seg.dispose()


@pytest.fixture(scope="module")
def servicio(motores) -> Servicio:
    coop, seg = motores
    return Servicio(seg, coop, registro_inicial(), lambda sujeto, _org: ACTORES[sujeto])


@pytest.fixture
def cadena(motores) -> dict[str, Any]:
    """Parámetro sensible propio con V0 vigente y dos valores futuros encadenados."""
    clave = "QA_D10C_" + uuid4().hex[:16].upper()
    with motores[0].begin() as c:
        c.execute(
            text(
                """INSERT Parametros.Parametro(Clave,Modulo,Descripcion,TipoDato,ValorMinimo,
                   ValorMaximo,EsSensible,AdmiteAgencia)
                   VALUES(:clave,'QA_D10','Fixture PAR-CANCELAR','Entero',1,100,1,1)"""
            ),
            {"clave": clave},
        )
        v0 = general.registrar(
            c, clave, "10", HOY - timedelta(days=1), agencia=AGENCIA, actor="user_qa"
        )
        v1 = general.programar(
            c, clave, "20", HOY + timedelta(days=10), agencia=AGENCIA, actor="user_qa"
        )
        v2 = general.programar(
            c, clave, "30", HOY + timedelta(days=20), agencia=AGENCIA, actor="user_qa"
        )
    return {"clave": clave, "v0": v0, "v1": v1, "v2": v2}


def _filas(motores, clave: str) -> list[dict[str, Any]]:
    with motores[0].connect() as c:
        return sorted(
            (
                {
                    k: v[k]
                    for k in (
                        "IdParametroValor",
                        "Valor",
                        "VigenciaDesde",
                        "VigenciaHasta",
                        "Estado",
                        "IdValorAnterior",
                        "VigenciaHastaAnterior",
                        "IdSolicitud",
                    )
                }
                for v in general.historial(c, clave, AGENCIA)
            ),
            key=lambda v: v["IdParametroValor"],
        )


def _fila(filas: list[dict[str, Any]], id_: int) -> dict[str, Any]:
    return next(f for f in filas if f["IdParametroValor"] == id_)


def _valor(motores, clave: str, dias: int) -> Any:
    with motores[0].connect() as c:
        return general.valor(c, clave, HOY + timedelta(days=dias), AGENCIA)


def _solicitar(servicio: Servicio, clave: str, id_valor: int) -> int:
    return servicio.solicitar(
        SOLICITANTE,
        "PAR-CANCELAR",
        Objetivo("Parametro", clave, AGENCIA),
        {"idParametroValor": id_valor},
        HOY,
        CONTEXTO,
    )


def _solicitud(motores, id_: int) -> dict[str, Any]:
    with motores[1].connect() as c:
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


def _eventos(motores, id_: int) -> list[dict[str, Any]]:
    with motores[0].connect() as c:
        filas = c.execute(
            text(
                """SELECT CodigoEvento, Contenido FROM Auditoria.EventoPendiente
                   WHERE CodigoEvento='PAR_VALOR_CANCELADO'"""
            )
        ).all()
    return [
        json.loads(f.Contenido)
        for f in filas
        if json.loads(f.Contenido).get("idSolicitud") == id_
    ]


def _error(funcion, *args) -> tuple[int, str]:
    with pytest.raises(HTTPException) as error:
        funcion(*args)
    return error.value.status_code, causa(error.value)[0]


# --- Cancelación aprobada y cadena de vigencias ----------------------------------------


def test_cancelar_valor_intermedio_restaura_la_cadena_sin_borrar(
    servicio, motores, cadena
):
    clave, v0, v1, v2 = cadena["clave"], cadena["v0"], cadena["v1"], cadena["v2"]
    antes = _filas(motores, clave)
    assert _fila(antes, v0)["VigenciaHasta"] == HOY + timedelta(days=9)

    id_ = _solicitar(servicio, clave, v1)
    assert _filas(motores, clave) == antes, "solicitar no modifica valores"
    assert servicio.aprobar(ADMIN_B, id_, "QA", CONTEXTO)["estado"] == "Ejecutada"

    despues = _filas(motores, clave)
    assert len(despues) == len(antes), "sin eliminación física"
    assert _fila(despues, v1)["Estado"] == "C"
    assert _fila(despues, v0)["VigenciaHasta"] == HOY + timedelta(days=19)
    assert _fila(despues, v2)["IdValorAnterior"] == v0
    assert _fila(despues, v2)["VigenciaHastaAnterior"] is None
    assert _valor(motores, clave, 15) == 10
    assert _valor(motores, clave, 20) == 30
    (evento,) = _eventos(motores, id_)
    assert evento["tablaAfectada"] == "Parametros.Parametro"
    assert evento["idObjetivo"] == clave
    assert evento["cambios"]["solicitante"] == SOLICITANTE.sujeto
    assert evento["cambios"]["aprobador"] == ADMIN_B.sujeto
    assert evento["cambios"]["despues"]["cancelado"]["idParametroValor"] == v1


def test_cancelar_ultimo_valor_devuelve_el_fin_original(servicio, motores, cadena):
    clave, v0, v2 = cadena["clave"], cadena["v0"], cadena["v2"]
    id_ = _solicitar(servicio, clave, v2)
    assert servicio.aprobar(SUPERVISOR, id_, "QA", CONTEXTO)["estado"] == "Ejecutada"
    filas = _filas(motores, clave)
    assert _fila(filas, v2)["Estado"] == "C"
    assert _fila(filas, v0)["VigenciaHasta"] == HOY + timedelta(days=9)
    assert _valor(motores, clave, 30) == 20

    # Luego el intermedio: V0 recupera su fin original (abierto).
    id_ = _solicitar(servicio, clave, cadena["v1"])
    assert servicio.aprobar(ADMIN_B, id_, "QA", CONTEXTO)["estado"] == "Ejecutada"
    filas = _filas(motores, clave)
    assert _fila(filas, v0)["VigenciaHasta"] is None
    assert _valor(motores, clave, 30) == 10
    assert len(filas) == 3


# --- Seis casos de autorización --------------------------------------------------------


@pytest.mark.parametrize(
    ("actor", "esperado"),
    [
        (SOLICITANTE, (403, "APROBADOR_ES_SOLICITANTE")),
        (SUPERVISOR_SIN, (403, "SIN_PERMISO")),
        (ADMIN_SIN, (403, "SIN_PERMISO")),
        (SUPERVISOR_002, (404, "SOLICITUD_NO_ENCONTRADA")),
        (ADMIN_CAJERO_002, (404, "SOLICITUD_NO_ENCONTRADA")),
    ],
    ids=[
        "admin_propia",
        "supervisor_sin_permiso",
        "admin_sin_permiso",
        "supervisor_otra_agencia",
        "admin_cajero_sin_alcance",
    ],
)
def test_aprobador_no_autorizado_no_cancela(servicio, motores, cadena, actor, esperado):
    antes = _filas(motores, cadena["clave"])
    id_ = _solicitar(servicio, cadena["clave"], cadena["v1"])
    try:
        assert _error(servicio.aprobar, actor, id_, "QA", CONTEXTO) == esperado
        assert _solicitud(motores, id_)["Estado"] == "Pendiente"
        assert _filas(motores, cadena["clave"]) == antes
    finally:
        servicio.resolver(SOLICITANTE, id_, "Cancelada", "QA D10", CONTEXTO)


@pytest.mark.parametrize(
    "actor", [ADMIN_B, SUPERVISOR], ids=["otro_admin", "supervisor"]
)
def test_aprobador_autorizado_cancela(servicio, motores, cadena, actor):
    id_ = _solicitar(servicio, cadena["clave"], cadena["v1"])
    assert servicio.aprobar(actor, id_, "QA", CONTEXTO)["estado"] == "Ejecutada"
    assert _fila(_filas(motores, cadena["clave"]), cadena["v1"])["Estado"] == "C"


# --- Validaciones al solicitar ---------------------------------------------------------


def test_solicitar_valida_alcance_vigencia_y_sensibilidad(servicio, motores, cadena):
    clave = cadena["clave"]
    objetivo = Objetivo("Parametro", clave, AGENCIA)
    assert _error(
        servicio.solicitar,
        SOLICITANTE,
        "PAR-CANCELAR",
        objetivo,
        {"idParametroValor": cadena["v0"]},
        HOY,
        CONTEXTO,
    ) == (409, "VALOR_YA_VIGENTE")
    # El valor existe pero en otra agencia/alcance: no es visible.
    assert _error(
        servicio.solicitar,
        SOLICITANTE,
        "PAR-CANCELAR",
        Objetivo("Parametro", clave, None),
        {"idParametroValor": cadena["v1"]},
        HOY,
        CONTEXTO,
    ) == (404, "VALOR_NO_ENCONTRADO")
    # ADMIN con rol operativo queda limitado a sus agencias; ADMIN puro es global.
    assert _error(
        servicio.solicitar,
        replace(SOLICITANTE, roles=("ADMIN", "CAJERO"), agencias=("002",)),
        "PAR-CANCELAR",
        objetivo,
        {"idParametroValor": cadena["v1"]},
        HOY,
        CONTEXTO,
    )[0] in (403, 404)
    global_ = servicio.solicitar(
        replace(SOLICITANTE, agencias=("002",)),
        "PAR-CANCELAR",
        objetivo,
        {"idParametroValor": cadena["v1"]},
        HOY,
        CONTEXTO,
    )
    servicio.resolver(SOLICITANTE, global_, "Cancelada", "QA D10", CONTEXTO)
    with motores[0].begin() as c:
        c.execute(
            text("UPDATE Parametros.Parametro SET EsSensible=0 WHERE Clave=:c"),
            {"c": clave},
        )
    assert _error(_solicitar, servicio, clave, cadena["v1"]) == (
        409,
        "APROBACION_NO_REQUERIDA",
    )
    with motores[1].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT COUNT(*) FROM Seguridad.SolicitudAprobacion WHERE IdObjetivo=:c AND Estado<>'Cancelada'"
                ),
                {"c": clave},
            ).scalar_one()
            == 0
        )


# --- Exclusión, concurrencia y versión ------------------------------------------------


def test_no_admite_solicitudes_incompatibles_sobre_el_mismo_valor(
    servicio, motores, cadena
):
    clave = cadena["clave"]
    id_ = _solicitar(servicio, clave, cadena["v1"])
    try:
        assert _error(_solicitar, servicio, clave, cadena["v2"]) == (
            409,
            "SOLICITUD_YA_PENDIENTE",
        )
        assert _error(
            servicio.solicitar,
            SOLICITANTE,
            "PAR-EDITAR",
            Objetivo("Parametro", clave, AGENCIA),
            {"valor": "40", "vigenciaDesde": (HOY + timedelta(days=40)).isoformat()},
            HOY,
            CONTEXTO,
        ) == (409, "SOLICITUD_YA_PENDIENTE")
    finally:
        servicio.resolver(SOLICITANTE, id_, "Cancelada", "QA D10", CONTEXTO)
    editar = servicio.solicitar(
        SOLICITANTE,
        "PAR-EDITAR",
        Objetivo("Parametro", clave, AGENCIA),
        {"valor": "40", "vigenciaDesde": (HOY + timedelta(days=40)).isoformat()},
        HOY,
        CONTEXTO,
    )
    try:
        assert _error(_solicitar, servicio, clave, cadena["v1"]) == (
            409,
            "SOLICITUD_YA_PENDIENTE",
        )
    finally:
        servicio.resolver(SOLICITANTE, editar, "Cancelada", "QA D10", CONTEXTO)


def test_programacion_y_cancelacion_simultaneas_solo_admiten_una(
    servicio, motores, cadena
):
    clave = cadena["clave"]
    barrera = Barrier(2)

    def cancelar() -> int:
        barrera.wait()
        return _solicitar(servicio, clave, cadena["v1"])

    def programar() -> int:
        barrera.wait()
        return servicio.solicitar(
            SOLICITANTE,
            "PAR-EDITAR",
            Objetivo("Parametro", clave, AGENCIA),
            {"valor": "50", "vigenciaDesde": (HOY + timedelta(days=50)).isoformat()},
            HOY,
            CONTEXTO,
        )

    resultados: list[Any] = []
    with ThreadPoolExecutor(2) as pool:
        for futuro in [pool.submit(cancelar), pool.submit(programar)]:
            try:
                resultados.append(futuro.result())
            except HTTPException as error:
                resultados.append(causa(error)[0])
            except SQLAlchemyError as error:  # interbloqueo: el perdedor no crea nada
                resultados.append(type(error).__name__)
    creadas = [r for r in resultados if isinstance(r, int)]
    assert len(creadas) == 1, resultados
    with motores[1].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT COUNT(*) FROM Seguridad.SolicitudAprobacion WHERE IdObjetivo=:c AND EnCurso=1"
                ),
                {"c": clave},
            ).scalar_one()
            == 1
        )
    servicio.resolver(SOLICITANTE, creadas[0], "Cancelada", "QA D10", CONTEXTO)


def test_cambio_concurrente_de_la_cadena_deja_fallida_sin_efectos(
    servicio, motores, cadena
):
    clave = cadena["clave"]
    id_ = _solicitar(servicio, clave, cadena["v1"])
    # Otro proceso (p. ej., un guion SSMS) programa otro valor después de la solicitud.
    with motores[0].begin() as c:
        general.programar(
            c, clave, "60", HOY + timedelta(days=60), agencia=AGENCIA, actor="user_qa"
        )
    antes = _filas(motores, clave)
    assert _error(servicio.aprobar, ADMIN_B, id_, "QA", CONTEXTO) == (
        409,
        "SOLICITUD_DESACTUALIZADA",
    )
    assert _solicitud(motores, id_)["Estado"] == "Fallida"
    assert _filas(motores, clave) == antes
    assert _eventos(motores, id_) == []


def test_valor_que_entro_en_vigor_falla_de_forma_definitiva(
    servicio, motores, cadena, monkeypatch
):
    clave, v1 = cadena["clave"], cadena["v1"]
    id_ = _solicitar(servicio, clave, v1)
    antes = _filas(motores, clave)
    # Entre la solicitud y la aprobación pasa la fecha de inicio del valor.
    monkeypatch.setattr(parametros_servicio, "hoy", lambda: HOY + timedelta(days=10))
    assert _error(servicio.aprobar, ADMIN_B, id_, "QA", CONTEXTO) == (
        409,
        "VALOR_YA_VIGENTE",
    )
    fila = _solicitud(motores, id_)
    assert (fila["Estado"], fila["EnCurso"]) == ("Fallida", False)
    assert _filas(motores, clave) == antes
    # No se reintenta: ejecutar sobre una Fallida no aplica nada.
    monkeypatch.setattr(parametros_servicio, "hoy", lambda: HOY)
    assert _error(servicio.ejecutar, id_, ORG, None, CONTEXTO) == (
        409,
        "SOLICITUD_NO_PENDIENTE",
    )
    assert _filas(motores, clave) == antes


def test_rechazo_no_modifica_valores(servicio, motores, cadena):
    clave = cadena["clave"]
    antes = _filas(motores, clave)
    id_ = _solicitar(servicio, clave, cadena["v1"])
    servicio.resolver(ADMIN_B, id_, "Rechazada", "QA D10", CONTEXTO)
    assert _solicitud(motores, id_)["Estado"] == "Rechazada"
    assert _filas(motores, clave) == antes
    assert _eventos(motores, id_) == []


def test_recuperacion_idempotente_tras_aplicar(servicio, motores, cadena):
    clave = cadena["clave"]
    id_ = _solicitar(servicio, clave, cadena["v1"])
    assert servicio.aprobar(ADMIN_B, id_, "QA", CONTEXTO)["estado"] == "Ejecutada"
    aplicado = _filas(motores, clave)
    # Simula una caída tras confirmar la base destino y antes de cerrar la solicitud.
    with motores[1].begin() as c:
        c.execute(
            text(
                "UPDATE Seguridad.SolicitudAprobacion SET Estado='Aprobada',EnCurso=1 WHERE IdSolicitud=:id"
            ),
            {"id": id_},
        )
    assert servicio.ejecutar(id_, ORG, None, CONTEXTO)["estado"] == "Ejecutada"
    assert servicio.ejecutar(id_, ORG, None, CONTEXTO)["estado"] == "Ejecutada"
    assert _filas(motores, clave) == aplicado
    assert len(_eventos(motores, id_)) == 1, "sin eventos duplicados"


# --- Ruta DELETE ------------------------------------------------------------------------


@pytest.fixture
def cliente(motores, servicio, monkeypatch) -> Iterator[tuple[TestClient, list]]:
    actor = [SOLICITANTE]
    monkeypatch.setattr(m, "hoy", lambda: HOY)
    monkeypatch.setattr(
        secciones,
        "efectivos",
        lambda usuario: AccesosEfectivos(
            version="fixture", habilitadas=["/parametros"]
        ),
    )
    simular_sesion(
        app,
        replace(
            USUARIO,
            id_usuario=SOLICITANTE.sujeto,
            roles=("ADMIN",),
            id_organizacion=ORG,
            id_agencia=AGENCIA,
        ),
    )
    app.dependency_overrides[aprobaciones.actual] = lambda: actor[0]
    app.dependency_overrides[aprobaciones.servicio] = lambda: servicio

    def conexion():
        with motores[0].connect() as c:
            yield c

    app.dependency_overrides[cooperativa] = conexion
    try:
        with TestClient(app) as client:
            yield client, actor
    finally:
        app.dependency_overrides.clear()


def test_delete_sensible_responde_202_y_no_sensible_204(cliente, motores, cadena):
    client, _ = cliente
    clave = cadena["clave"]
    antes = _filas(motores, clave)
    r = client.delete(
        f"/api/v1/parametros/{clave}/valores/{cadena['v1']}",
        params={"idAgencia": AGENCIA},
    )
    assert r.status_code == 202, r.text
    assert r.json()["requiereAprobacion"] is True and r.json()["idSolicitud"] > 0
    assert _filas(motores, clave) == antes
    fila = _solicitud(motores, r.json()["idSolicitud"])
    assert (fila["CodigoTransaccion"], fila["IdObjetivo"], fila["IdAgencia"]) == (
        "PAR-CANCELAR",
        clave,
        AGENCIA,
    )
    # Una segunda petición no crea otra solicitud incompatible.
    r2 = client.delete(
        f"/api/v1/parametros/{clave}/valores/{cadena['v2']}",
        params={"idAgencia": AGENCIA},
    )
    assert r2.status_code == 409 and r2.json()["code"] == "SOLICITUD_YA_PENDIENTE"

    with motores[0].begin() as c:
        c.execute(
            text("UPDATE Parametros.Parametro SET EsSensible=0 WHERE Clave=:c"),
            {"c": clave},
        )
    r3 = client.delete(
        f"/api/v1/parametros/{clave}/valores/{cadena['v2']}",
        params={"idAgencia": AGENCIA},
    )
    assert r3.status_code == 204, r3.text
    assert _fila(_filas(motores, clave), cadena["v2"])["Estado"] == "C"


def test_delete_sensible_de_un_valor_vigente_no_crea_solicitud(
    cliente, motores, cadena
):
    client, _ = cliente
    r = client.delete(
        f"/api/v1/parametros/{cadena['clave']}/valores/{cadena['v0']}",
        params={"idAgencia": AGENCIA},
    )
    assert r.status_code == 409 and r.json()["code"] == "VALOR_YA_VIGENTE"
    with motores[1].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT COUNT(*) FROM Seguridad.SolicitudAprobacion WHERE IdObjetivo=:c"
                ),
                {"c": cadena["clave"]},
            ).scalar_one()
            == 0
        )


# --- Migración de SeguridadDB ----------------------------------------------------------


def test_migracion_seguridad_idempotente_y_reversible_solo_sin_uso():
    generador = copia_desechable("SeguridadDB_E7_Actual_Lab", "SeguridadDB_D10M")
    seg = next(generador)
    try:
        _ejecutar(seg, CATALOGO.read_text(encoding="utf-8"))
        subida = SUBIDA.read_text(encoding="utf-8")
        bajada = BAJADA.read_text(encoding="utf-8")

        def fila() -> list[tuple]:
            return _consulta(
                seg,
                """SELECT CodigoTransaccion, Modulo, BaseObjetivo, RolesEjecucion,
                          PermisoAprobacion, EsSensible, Estado
                   FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion='PAR-CANCELAR'""",
            )

        # Sin confirmar la base destino no hace nada.
        with (
            closing(pyodbc.connect(ODBC + f"DATABASE={seg}", autocommit=True)) as c,
            pytest.raises(pyodbc.Error, match="57240"),
        ):
            ejecutar_lote(c, subida)
        assert fila() == []

        _ejecutar(seg, subida)
        _ejecutar(seg, subida)
        esperado = [
            (
                "PAR-CANCELAR",
                "Parametros",
                "cooperativa",
                '["ADMIN"]',
                "parametros:aprobar",
                True,
                "A",
            )
        ]
        assert fila() == esperado

        _consulta(
            seg,
            "UPDATE Seguridad.TransaccionesInterfaz SET RolesEjecucion=N'[\"SUPERVISOR\"]' WHERE CodigoTransaccion='PAR-CANCELAR'",
        )
        with pytest.raises(pyodbc.Error, match="57241"):
            _ejecutar(seg, subida)
        _consulta(
            seg,
            "UPDATE Seguridad.TransaccionesInterfaz SET RolesEjecucion=N'[\"ADMIN\"]' WHERE CodigoTransaccion='PAR-CANCELAR'",
        )

        _ejecutar(seg, bajada)
        assert fila() == []
        _ejecutar(seg, subida)
        assert fila() == esperado

        # Con cualquier solicitud (aquí, ya rechazada) la reversión se detiene.
        _consulta(
            seg,
            """INSERT Seguridad.SolicitudAprobacion
               (IdOrganizacion,CodigoTransaccion,TipoObjetivo,IdObjetivo,IdAgencia,Contenido,
                HashContenido,Antes,Despues,VersionObjetivo,SolicitadoPor,NombreSolicitante,
                IdInternoSolicitante,Estado,EnCurso,ResueltoPor,FechaResolucion)
               VALUES ('org_qa','PAR-CANCELAR','Parametro','QA','001','{}',0x00,'{}','{}',
                       'v','user_qa','QA',1,'Rechazada',0,'user_qa_b',SYSUTCDATETIME())""",
        )
        # La verificación previa a revertir (solo lectura) lo muestra.
        verificacion = (
            RAIZ / "scripts" / "sql" / "verificacion" / "d10_solicitudes_en_curso.sql"
        ).read_text(encoding="utf-8")

        def verificar() -> list[list[tuple]]:
            with closing(
                pyodbc.connect(ODBC + f"DATABASE={seg}", autocommit=True)
            ) as c:
                cursor, resultados = c.execute(verificacion), []
                while True:
                    resultados.append([tuple(f) for f in cursor.fetchall()])
                    if not cursor.nextset():
                        return resultados

        en_curso, cancelar, operaciones, eventos, conservacion = verificar()
        assert (en_curso, cancelar) == ([], [(1,)])
        assert [(f[0], f[-1]) for f in operaciones] == [
            ("PAR-CANCELAR", "LISTO"),
            ("PAR-EDITAR", "LISTO"),
        ]
        assert [(f[0], f[-1]) for f in eventos] == [
            ("PAR_VALOR_CANCELADO", "LISTO"),
            ("PAR_VALOR_REGISTRADO", "LISTO"),
        ]
        # Un congelamiento olvidado se ve; la conservación no cambia al congelar.
        reversion(seg, "CONGELAR")
        try:
            congelado = verificar()
            assert [f[-1] for f in congelado[2]] == ["CONGELADA", "CONGELADA"]
            assert congelado[4] == conservacion
        finally:
            reversion(seg, "DESCONGELAR")
        solicitudes = _consulta(
            seg, "SELECT COUNT(*) FROM Seguridad.SolicitudAprobacion"
        )
        assert verificar()[4] == conservacion
        with pytest.raises(pyodbc.Error, match="57242"):
            _ejecutar(seg, bajada)
        assert fila() == esperado
        assert (
            _consulta(seg, "SELECT COUNT(*) FROM Seguridad.SolicitudAprobacion")
            == solicitudes
        )
    finally:
        next(generador, None)


# --- Concurrencia entre la sensibilidad (D1) y las solicitudes --------------------------


def _sensibilidad(coop: str, clave: str) -> bool:
    return bool(
        _consulta(
            coop, "SELECT EsSensible FROM Parametros.Parametro WHERE Clave=?", clave
        )[0][0]
    )


def test_revertir_d1_exige_congelar_y_resolver_las_solicitudes(
    bases, servicio, motores
):
    """Precondición obligatoria: PAR-EDITAR y PAR-CANCELAR congeladas en SeguridadDB y sin
    solicitudes en curso sobre las banderas, acreditado con la constancia."""
    coop, seg = bases
    clave = "FUNCION_CAJA_APORTE"
    objetivo = Objetivo("Parametro", clave, AGENCIA)
    contenido = {
        "valor": "true",
        "vigenciaDesde": (HOY + timedelta(days=5)).isoformat(),
    }
    id_ = servicio.solicitar(
        SOLICITANTE, "PAR-EDITAR", objetivo, contenido, HOY, CONTEXTO
    )
    with pytest.raises(pyodbc.Error, match="57243"):
        _ejecutar(coop, A_BAJADA.read_text(encoding="utf-8"))
    with pytest.raises(pyodbc.Error, match="Congele primero"):
        reversion(seg, "CONSTANCIA")

    reversion(seg, "CONGELAR")
    try:
        # Congelado: nadie crea ni aprueba cambios de parámetros.
        for codigo, cuerpo in (
            ("PAR-EDITAR", contenido),
            ("PAR-CANCELAR", {"idParametroValor": 1}),
        ):
            assert _error(
                servicio.solicitar, SOLICITANTE, codigo, objetivo, cuerpo, HOY, CONTEXTO
            ) == (503, "OPERACION_NO_CONFIGURADA")
        assert _error(servicio.aprobar, ADMIN_B, id_, "QA", CONTEXTO) == (
            503,
            "OPERACION_NO_CONFIGURADA",
        )
        assert _solicitud(motores, id_)["Estado"] == "Pendiente"
        # Con una solicitud en curso no hay constancia; resolverla sí se puede.
        with pytest.raises(pyodbc.Error, match="Hay solicitudes en curso"):
            reversion(seg, "CONSTANCIA")
        servicio.resolver(SOLICITANTE, id_, "Cancelada", "QA D10", CONTEXTO)
        constancia = reversion(seg, "CONSTANCIA")
        assert constancia is not None
        _ejecutar(coop, con_constancia(A_BAJADA, constancia))
        assert not _sensibilidad(coop, clave)
    finally:
        reversion(seg, "DESCONGELAR")
        _ejecutar(coop, A_SUBIDA.read_text(encoding="utf-8"))
    assert _sensibilidad(coop, clave)
    # Descongelado, la cola vuelve a admitir solicitudes.
    nuevo = servicio.solicitar(
        SOLICITANTE, "PAR-EDITAR", objetivo, contenido, HOY, CONTEXTO
    )
    servicio.resolver(SOLICITANTE, nuevo, "Cancelada", "QA D10", CONTEXTO)


def test_constancia_falsificada_no_aplica_una_solicitud_desactualizada(
    bases, servicio, motores
):
    """Límite documentado: el down solo comprueba la forma y la antigüedad de la constancia.
    Si alguien la falsifica, la versión del objetivo sigue impidiendo aplicar lo pendiente.
    Es una defensa, no el mecanismo de reversión."""
    coop, _ = bases
    clave = "FUNCION_CAJA_APORTE"
    objetivo = Objetivo("Parametro", clave, AGENCIA)
    with motores[0].connect() as c:
        antes = general.historial(c, clave, AGENCIA)
    id_ = servicio.solicitar(
        SOLICITANTE,
        "PAR-EDITAR",
        objetivo,
        {"valor": "true", "vigenciaDesde": (HOY + timedelta(days=5)).isoformat()},
        HOY,
        CONTEXTO,
    )
    falsa = _consulta(
        coop,
        "SELECT N'D10|' + CONVERT(char(19), SYSUTCDATETIME(), 126) + N'|0'",
    )[0][0]
    try:
        _ejecutar(coop, con_constancia(A_BAJADA, falsa))
        assert _error(servicio.aprobar, ADMIN_B, id_, "QA", CONTEXTO) == (
            409,
            "SOLICITUD_DESACTUALIZADA",
        )
        assert _solicitud(motores, id_)["Estado"] == "Fallida"
        with motores[0].connect() as c:
            assert general.historial(c, clave, AGENCIA) == antes
    finally:
        _ejecutar(coop, A_SUBIDA.read_text(encoding="utf-8"))
    # Con la sensibilidad restaurada, la cola vuelve a admitir la solicitud.
    nuevo = servicio.solicitar(
        SOLICITANTE,
        "PAR-EDITAR",
        objetivo,
        {"valor": "true", "vigenciaDesde": (HOY + timedelta(days=5)).isoformat()},
        HOY,
        CONTEXTO,
    )
    servicio.resolver(SOLICITANTE, nuevo, "Cancelada", "QA D10", CONTEXTO)
