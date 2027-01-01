"""Ejecutar explícitamente con pytest en SQL Server localhost, sin migraciones."""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool

from app.modules.auth import directorio as d
from app.modules.organizacion.repository import bloquear_corte_asignaciones

_URL = "mssql+pyodbc://@localhost/{}?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes&Trusted_Connection=yes"


@pytest.fixture(scope="module")
def lab():
    nombre = "Directorio1070_" + uuid4().hex
    master = create_engine(
        _URL.format("master"), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    motor = create_engine(_URL.format(nombre), poolclass=NullPool)
    with master.connect() as c:
        c.exec_driver_sql("CREATE DATABASE " + nombre)
    try:
        with motor.begin() as c:
            c.exec_driver_sql("CREATE SCHEMA Seguridad")
            c.exec_driver_sql("CREATE SCHEMA Auditoria")
            c.exec_driver_sql("""
                CREATE TABLE Seguridad.DirectorioPersonal(
                    IdEntidad int, IdSolicitud int, UsuarioID int, AplicadoUTC datetime2,
                    PRIMARY KEY(IdEntidad,IdSolicitud));
                CREATE TABLE Auditoria.vw_Bitacora(
                    TipoObjetivo varchar(100), IdObjetivo varchar(100), CodigoEvento varchar(50),
                    Resultado varchar(20), Cambios nvarchar(max));
                CREATE TABLE Seguridad.SolicitudAprobacion(
                    IdEntidad int, IdSolicitud int, IdOrganizacion varchar(20), HashContenido binary(32),
                    CodigoTransaccion varchar(50), Estado varchar(20), Contenido varchar(max),
                    SolicitadoPor int, ResueltoPor int, IdObjetivo int, IdInternoSolicitante int,
                    IdInternoResolutor int, IdEncargo int);
                CREATE TABLE Seguridad.AprobacionAplicada(
                    IdEntidad int, IdSolicitud int, IdOrganizacion varchar(20), HashContenido binary(32),
                    CodigoTransaccion varchar(50));
            """)
        yield motor
    finally:
        motor.dispose()
        with master.connect() as c:
            c.exec_driver_sql(
                "ALTER DATABASE " + nombre + " SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            c.exec_driver_sql("DROP DATABASE " + nombre)
        master.dispose()


@pytest.mark.parametrize("momento", ["pendiente", "tras_rollback", "antes_del_corte"])
def test_dos_sesiones_directorio(lab, monkeypatch, momento):
    monkeypatch.setattr(d, "get_engine", lambda _: lab)
    monkeypatch.setattr(d, "get_organizacion_id", lambda: "org_1")
    monkeypatch.setattr(d, "id_actual", lambda: 1)
    monkeypatch.setattr(d.acceso_personal, "despachar", lambda: 0)
    escritura, intento = Mock(), Mock()
    monkeypatch.setattr(d.audit, "registrar_en_transaccion", escritura)
    monkeypatch.setattr(d.audit, "registrar", intento)
    with lab.begin() as c:
        c.exec_driver_sql("DELETE FROM Seguridad.DirectorioPersonal")
        c.exec_driver_sql("""
            INSERT Seguridad.DirectorioPersonal(IdEntidad,IdSolicitud,AplicadoUTC)
            VALUES(1,165,NULL),(2,165,SYSUTCDATETIME())
        """)
    rollbacks = []

    def rollback(conn):
        rollbacks.append(conn)

    event.listen(lab, "rollback", rollback)
    try:
        with lab.connect() as otra:
            bloquear_corte_asignaciones(otra)

            def aplicar():
                d._finalizar(otra, 7, 165, "Cambio", d._Autoria(8, 9, "sys"))
                otra.commit()

            listar = d._pendientes
            if momento == "antes_del_corte":

                def carrera():
                    ids = listar()
                    aplicar()
                    return ids

                monkeypatch.setattr(d, "_pendientes", carrera)
            else:

                def esperar(_):
                    # Lectura de cola, transacción de seguridad y conexión de cooperativa.
                    assert len(set(rollbacks)) >= 3
                    if momento == "tras_rollback":
                        aplicar()

                monkeypatch.setattr(d, "sleep", esperar)
            resultado = d.sincronizar("manual")
            if momento == "pendiente":
                assert resultado == d.ConteoDirectorio(
                    procesados=1, pendientesReintento=1
                )
                intento.assert_called_once()
                assert d._pendientes() == [165]
                aplicar()
            else:
                assert resultado == d.ConteoDirectorio(procesados=1, yaAplicados=1)
                intento.assert_not_called()
            if momento == "antes_del_corte":
                monkeypatch.setattr(d, "_pendientes", listar)
            assert d.sincronizar() == d.ConteoDirectorio()
    finally:
        event.remove(lab, "rollback", rollback)
    escritura.assert_called_once()
    assert escritura.call_args.args[1].sujeto == "sys"
    with lab.connect() as c:
        assert (
            c.exec_driver_sql(
                "SELECT COUNT(*) FROM Seguridad.DirectorioPersonal WHERE AplicadoUTC IS NOT NULL"
            ).scalar()
            == 2
        )


def test_corte_y_rechazo_aislados_por_entidad(lab, monkeypatch):
    monkeypatch.setattr(d, "get_engine", lambda _: lab)
    monkeypatch.setattr(d, "id_actual", lambda: 1)
    registro = Mock()
    monkeypatch.setattr(d.audit, "registrar", registro)
    with lab.begin() as c:
        c.exec_driver_sql("""
            INSERT Seguridad.DirectorioPersonal(IdEntidad,IdSolicitud) VALUES(1,166),(2,166);
            INSERT Auditoria.vw_Bitacora VALUES (
                'Seguridad.DirectorioPersonal','166','SEG_DIRECTORIO','Fallido',
                '{"definitivo":true,"entidad":2}')
        """)
    with lab.begin() as primera, lab.begin() as segunda:
        segunda.exec_driver_sql("EXEC sys.sp_set_session_context N'IdEntidad', 2")
        bloquear_corte_asignaciones(primera)
        bloquear_corte_asignaciones(segunda)
        assert 166 in d._pendientes()
        conteo = d.ConteoDirectorio()
        d._reconciliar(166, True, conteo, "manual")
        assert conteo.pendientesReintento == 1
        assert registro.call_args.args[0].cambios["entidad"] == 1
        monkeypatch.setattr(d, "id_actual", lambda: 2)
        assert 166 not in d._pendientes()
        rechazado = d.ConteoDirectorio()
        d._reconciliar(166, True, rechazado, "manual")
        assert rechazado == d.ConteoDirectorio(errores=1)
        assert registro.call_args.args[0].cambios["entidad"] == 2
