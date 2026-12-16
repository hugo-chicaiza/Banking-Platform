"""Política institucional E0-09 en copia desechable."""

import os
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException

from app.core.config.settings import get_settings
from app.core.database import db
from app.core.security.auth import ROLES
from app.modules.aprobaciones import router as aprobaciones_router
from app.modules.aprobaciones import tareas
from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio
from app.modules.auth import aprobacion_roles, politica_roles
from app.modules.auth.politica_roles import CLAVE, Configuracion, PoliticaRoles
from app.modules.parametros import general
from tests.copias_sql import conexion_migracion, copia_desechable, ejecutar_lote, motor


@pytest.mark.skipif(os.getenv("E104_SQL_LOCAL") != "1", reason="Copia local")
def test_politica_sensible(monkeypatch):
    ruta = (
        Path(__file__).resolve().parents[2]
        / "migrations/cooperativa/202612171200_e104_politica.up.sql"
    )
    down = ruta.with_name(ruta.name.replace(".up.sql", ".down.sql"))
    copia = contextmanager(copia_desechable)
    with ExitStack() as stack:
        base = stack.enter_context(
            copia("CooperativaDB_E7_Actual_Lab", "CooperativaDB_E104_Lab")
        )
        seg = stack.enter_context(
            copia("SeguridadDB_E7_Actual_Lab", "SeguridadDB_E104_Lab")
        )
        with closing(conexion_migracion(base)) as conn:
            for script in (ruta, ruta, down, ruta):
                ejecutar_lote(conn, script.read_text(encoding="utf-8"))
        catalogo = (
            ruta.parents[1] / "seguridad/202611180800_aprobaciones_catalogo.up.sql"
        )
        with closing(conexion_migracion(seg)) as conn:
            ejecutar_lote(conn, catalogo.read_text(encoding="utf-8"))
        coop = motor(base)
        seguridad = motor(seg)
        monkeypatch.setattr(db, "get_engine", lambda _: coop)
        monkeypatch.setattr(
            politica_roles,
            "get_settings",
            lambda: get_settings().model_copy(
                update={"cooperativa_db_server": "localhost"}
            ),
        )
        hoy = datetime.now(ZoneInfo("America/Guayaquil")).date()
        permiso = "parametros:aprobar"
        politica = PoliticaRoles(
            niveles={rol: 1 for rol in ROLES},
            privilegiados={"CONTADOR"},
            incompatibles=[],
        )
        dato = Configuracion(
            activa=True, permiso=permiso, politica=politica, recuperar_correo=True
        ).model_dump_json()
        monkeypatch.setattr(
            aprobaciones_router,
            "motor",
            lambda base: seguridad if base == "seguridad" else coop,
        )
        codigo_roles, tipo_roles = aprobacion_roles.CODIGO, aprobacion_roles.TIPO
        assert (
            aprobaciones_router.servicio().registro.buscar(codigo_roles, tipo_roles)
            is None
        )
        with (
            coop.begin() as conn,
            pytest.raises(HTTPException, match="APROBACION_REQUERIDA"),
        ):
            general.programar(conn, CLAVE, dato, hoy, actor="user_lab")
        org = "e104-certificacion"
        permisos = frozenset({"parametros:aprobar", "par-editar"})
        solicitante = Actor("user_e104_lab_1", org, None, 7, ("ADMIN",), permisos, ())
        aprobador = Actor("user_e104_lab_2", org, None, 9, ("ADMIN",), permisos, ())
        actores = {a.sujeto: a for a in (solicitante, aprobador)}
        cola = Servicio(
            seguridad, coop, registro_inicial(), lambda sujeto, _: actores[sujeto]
        )
        contexto = ContextoAuditoria()
        solicitud = cola.solicitar(
            solicitante,
            "PAR-EDITAR",
            Objetivo("Parametro", CLAVE, None),
            {"valor": dato, "vigenciaDesde": hoy.isoformat()},
            hoy,
            contexto,
        )
        with pytest.raises(HTTPException, match="APROBADOR_ES_SOLICITANTE"):
            cola.aprobar(solicitante, solicitud, None, contexto)
        with monkeypatch.context() as simular:

            def interrumpir(*args, **kwargs):
                raise RuntimeError("Interrupci?n al confirmar")

            simular.setattr(cola, "_terminar", interrumpir)
            with pytest.raises((RuntimeError, HTTPException)):
                cola.aprobar(aprobador, solicitud, None, contexto)
        assert tareas.recuperar(cola, org).modificados == 1
        assert tareas.recuperar(cola, org).modificados == 0
        with coop.connect() as conn:
            assert general.valor(conn, CLAVE, hoy) == dato
            historial = general.historial(conn, CLAVE, None)
            assert len(historial) == 1
            assert historial[0]["IdSolicitud"] == solicitud
        assert politica_roles.institucional().recuperar_correo is True
        operacion = aprobaciones_router.servicio().registro.obtener(
            codigo_roles, tipo_roles
        )
        assert operacion.permiso_aprobacion == permiso
