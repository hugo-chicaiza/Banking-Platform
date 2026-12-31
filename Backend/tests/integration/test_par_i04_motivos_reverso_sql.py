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
from app.modules.cuentas import cierre
from app.modules.reportes.caja import fuente_listado_transacciones
from app.modules.transacciones.repository import registrar_motivo_reverso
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


def test_motivos_de_cierre_vigentes_por_entidad(motor_oficial: Engine, monkeypatch):  # noqa: F811
    migracion = (
        Path(__file__).resolve().parents[2]
        / "migrations/cooperativa/202612281710_par_i02_catalogos_propios.up.sql"
    )
    with motor_oficial.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as conn:
        conn.exec_driver_sql(
            "DECLARE @b sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_database',@b"
        )
        conn.exec_driver_sql(migracion.read_text(encoding="utf-8"))

    fecha = date(2026, 12, 31)
    monkeypatch.setattr(propios, "hoy", lambda: fecha)
    administrador = usuario_con_roles("ADMIN")
    peticion = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 0)})
    with en_entidad(Entidad(41)):
        with motor_oficial.connect() as conn:
            catalogo = propios.crear(
                propios.NuevoCatalogoPropio(codigo="motivos-cierre", nombre="Cierre"),
                administrador,
                conn,
                peticion,
            )
        for codigo, inicio in (("VIGENTE", fecha), ("FUTURO", date(2027, 1, 1))):
            with motor_oficial.connect() as conn:
                propios.versionar(
                    catalogo.id_catalogo,
                    propios.NuevoValorPropio(
                        codigo=codigo, nombre=codigo, vigencia_desde=inicio
                    ),
                    administrador,
                    conn,
                    peticion,
                )
        with motor_oficial.connect() as conn:
            assert [m.codigo for m in cierre.motivos_disponibles(conn, fecha)] == [
                "VIGENTE"
            ]
    with en_entidad(Entidad(42)), motor_oficial.connect() as conn:
        assert cierre.motivos_disponibles(conn, fecha) == []


def test_trx01_lee_el_motivo_persistido_en_sql_server(motor_oficial: Engine):  # noqa: F811
    with en_entidad(Entidad(41)), motor_oficial.begin() as conn:
        for esquema in ("Contabilidad", "Canal", "Cuentas", "Transacciones"):
            conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
        conn.exec_driver_sql("""
            CREATE TABLE Contabilidad.FechaContable (IdFechaContable int, Fecha date);
            CREATE TABLE Contabilidad.AsientoContable (
                IdAsientoContable int, IdFechaContable int, IdTransaccion int,
                TotalDebito decimal(18,2), Estado varchar(20));
            CREATE TABLE Contabilidad.MovimientosContables (IdAsientoContable int, IdTransaccion int);
            CREATE TABLE Canal.Canal (IdCanal int, CodigoCanal varchar(10));
            CREATE TABLE Cuentas.Cuenta (IdCuenta int, IdAgencia char(3), NumeroCuenta varchar(30));
            CREATE TABLE Transacciones.Transaccion (
                IdTransaccion int, IdFechaContable int, FechaHoraSistema datetime2, IdAgencia char(3),
                IdCuenta int, IdCanal int, CreadoPor int, TipoTransaccion varchar(30),
                TipoOperacion varchar(12), Estado varchar(12), NumeroComprobante varchar(30),
                CodigoRespuesta char(2), MotivoReverso nvarchar(300), Monto decimal(18,2),
                IdTransaccionRelacionada int);
            CREATE TABLE Transacciones.RechazoVentanillaSinCuenta (
                IdRechazo int, FechaHora datetime2, IdAgencia char(3), IdCajero int, TipoTransaccion varchar(30),
                CuentaSolicitada varchar(30), CodigoRespuesta char(2), Monto decimal(18,2));
            INSERT Contabilidad.FechaContable VALUES (1,'20261228');
            INSERT Canal.Canal VALUES (1,'VENT');
            INSERT Transacciones.Transaccion VALUES
                (1,1,'20261228','001',NULL,1,1,'Deposito','Reverso','Completada','REV-QA','00',NULL,25,NULL);
            INSERT Transacciones.RechazoVentanillaSinCuenta VALUES
                (1,'20261228','001',1,'Deposito',NULL,'51',30);
        """)
        registrar_motivo_reverso(conn, 1, "Corrección de importe")
        corte = date(2026, 12, 28)
        filas = fuente_listado_transacciones(
            conn, {"desde": corte, "hasta": corte}, usuario_con_roles("AUDITOR")
        )
        assert {f["comprobante"]: f["motivoReverso"] for f in filas} == {
            "REV-QA": "Corrección de importe",
            None: None,
        }
