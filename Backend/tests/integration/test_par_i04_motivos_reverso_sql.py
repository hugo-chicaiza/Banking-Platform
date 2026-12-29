"""Motivo de reverso propio de la entidad con vigencia y auditoría real."""

import os
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, text
from starlette.requests import Request

from app.core.database.entidad import Entidad, en_entidad
from app.modules.catalogos import motivos_reverso, propios
from tests.integration.test_par_i02_oficiales_sql import motor_oficial  # noqa: F401
from tests.sesion import usuario_con_roles

pytestmark = pytest.mark.skipif(
    os.getenv("PAR_I02_SQL_LOCAL") != "1",
    reason="Requiere SQL Server aislado en 127.0.0.1:11435.",
)


def test_motivos_configurados_vigentes_y_protegidos(motor_oficial: Engine, monkeypatch):  # noqa: F811
    ruta = (
        Path(__file__).resolve().parents[2]
        / "migrations/cooperativa/202612281710_par_i02_catalogos_propios.up.sql"
    )
    with motor_oficial.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as conn:
        base = conn.scalar(text("SELECT DB_NAME()"))
        conn.execute(
            text("EXEC sys.sp_set_session_context N'migration_database',:base"),
            {"base": base},
        )
        conn.exec_driver_sql(ruta.read_text(encoding="utf-8"))

    hoy, manana = date(2026, 12, 28), date(2026, 12, 29)
    monkeypatch.setattr(propios, "hoy", lambda: hoy)
    administrador = usuario_con_roles("ADMIN")
    peticion = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 0)})
    with en_entidad(Entidad(41)):
        with motor_oficial.connect() as conn:
            catalogo = propios.crear(
                propios.NuevoCatalogoPropio(
                    codigo="motivos-reverso", nombre="Motivos de reverso"
                ),
                administrador,
                conn,
                peticion,
            )
        for codigo, nombre, inicio in (
            ("DIGITACION", "Error de digitación", hoy),
            ("DIGITACION", "Corrección de importe", manana),
            ("NUEVO", "Motivo programado", manana),
        ):
            with motor_oficial.connect() as conn:
                propios.versionar(
                    catalogo.id_catalogo,
                    propios.NuevoValorPropio(
                        codigo=codigo, nombre=nombre, vigencia_desde=inicio
                    ),
                    administrador,
                    conn,
                    peticion,
                )
        with motor_oficial.connect() as conn:
            assert [
                (m.codigo, m.nombre) for m in motivos_reverso.vigentes(conn, hoy)
            ] == [
                ("DIGITACION", "Error de digitación"),
            ]
            assert (
                motivos_reverso.nombre_vigente(conn, manana, "DIGITACION")
                == "Corrección de importe"
            )
    with en_entidad(Entidad(42)), motor_oficial.connect() as conn:
        assert motivos_reverso.vigentes(conn, manana) == []
        with pytest.raises(HTTPException, match="MOTIVO_REVERSO_NO_VIGENTE"):
            motivos_reverso.nombre_vigente(conn, manana, "DIGITACION")
    with motor_oficial.connect() as conn:
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Auditoria.EventoPendiente")
            ).scalar_one()
            == 4
        )
