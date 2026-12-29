"""Prueba manual de SEG-I05 en la instancia privada de LocalDB."""

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock, patch

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.core.database.entidad import Entidad, en_entidad
from app.core.security.auth import Usuario
from app.modules.auth import retiro_certificacion
from app.modules.seguridad import certificacion
from scripts.lab_seguridad_db import crear_base, entidad, migrar, motor

MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/seguridad/202612291210_seg_i05_certificacion.up.sql"
)


def esperar(codigo, accion, *args):
    try:
        accion(*args)
    except HTTPException as exc:
        detalle = cast(object, exc.detail)
        assert isinstance(detalle, dict) and detalle["code"] == codigo, detalle
    else:
        raise AssertionError(codigo)


def test_certificacion_en_localdb(monkeypatch):
    nombre = crear_base("BankSegQaAudit")
    db = motor(nombre)
    with db.begin() as conn:
        for esquema in ("Organizacion", "Seguridad", "Aislamiento", "Auditoria"):
            conn.exec_driver_sql(f"CREATE SCHEMA {esquema} AUTHORIZATION dbo")
        conn.exec_driver_sql("""
            CREATE TABLE Organizacion.Entidad (IdEntidad smallint PRIMARY KEY);
            INSERT Organizacion.Entidad VALUES (1), (2);
            CREATE TABLE Organizacion.Ocupacion (Id int PRIMARY KEY);
            CREATE TABLE Organizacion.Usuarios (
                IdEntidad smallint NOT NULL, UsuarioID int NOT NULL, Nombres nvarchar(60),
                Apellidos nvarchar(60), UltimoAcceso datetime2, RolesWorkOS varchar(300),
                Estado varchar(12), KeyUsuario varchar(60), AgenciaID int,
                PRIMARY KEY (IdEntidad, UsuarioID)
            );
            CREATE TABLE Organizacion.UsuarioAgencia (
                IdEntidad smallint NOT NULL, UsuarioID int NOT NULL,
                IdAgencia char(3) NOT NULL, Activo bit NOT NULL,
                PRIMARY KEY (IdEntidad, UsuarioID, IdAgencia)
            );
            CREATE TABLE Organizacion.Agencia (
                IdEntidad smallint NOT NULL, IdAgencia char(3) NOT NULL, Codigo varchar(30) NOT NULL,
                TipoAgencia varchar(10) NOT NULL, Estado char(1) NOT NULL,
                PRIMARY KEY (IdEntidad, IdAgencia)
            );
            CREATE TABLE Seguridad.ContextoAgenciaSesion (
                IdSesionHash binary(32), IdAgencia char(3), UsuarioID int, ExpiraUTC datetime2
            );
            CREATE TABLE Auditoria.EvidenciaQA (
                IdEntidad smallint, UsuarioID int, Accion varchar(85), Objetivo varchar(40)
            );
            INSERT Organizacion.Usuarios VALUES
                (1, 10, 'Jefa', 'QA', NULL, 'SUPERVISOR', 'Activo', 'user_jefa', 1),
                (1, 11, 'Revisor', 'QA', NULL, 'SUPERVISOR', 'Activo', 'user_sec', 1),
                (1, 20, 'Cajera', 'QA', SYSUTCDATETIME(), 'CAJERO', 'Activo', 'user_caja', 2),
                (1, 21, 'Asesor', 'QA', NULL, 'ASESOR', 'Activo', 'user_asesor', 3),
                (1, 22, 'Auditor', 'QA', NULL, 'AUDITOR', 'Activo', 'user_audit', 2),
                (1, 24, 'Operador', 'Matriz', NULL, 'CONTADOR', 'Activo', 'user_matriz', 1),
                (1, 35, 'Vencida', 'QA', NULL, 'SUPERVISOR', 'Activo', 'user_vencida', 3),
                (1, 36, 'Segunda', 'QA', NULL, 'SUPERVISOR', 'Inactivo', 'user_segunda', 2),
                (1, 99, 'Admin', 'QA', NULL, 'ADMIN', 'Activo', 'user_admin', 1),
                (2, 10, 'Revisor', 'Otra', NULL, 'SUPERVISOR', 'Activo', 'user_otra', 1),
                (2, 20, 'Cajero', 'Otra', NULL, 'CAJERO', 'Activo', 'user_otro', 2);
            ALTER TABLE Organizacion.Usuarios ADD VigenteDesdeUTC datetime2 NULL,
                VigenteHastaUTC datetime2 NULL, BajaPersonalUTC datetime2 NULL,
                SoporteTemporal bit NOT NULL DEFAULT (0), Email varchar(120) NULL,
                IntentosFallidos int NOT NULL DEFAULT (0);
            INSERT Organizacion.Agencia VALUES
                (1, '001', 'MATRIZ', 'Matriz', 'A'), (1, '002', 'NORTE', 'Sucursal', 'A'),
                (1, '003', 'SUR', 'Sucursal', 'A'), (1, '004', 'VALLE', 'Sucursal', 'A'),
                (2, '001', 'MATRIZ-2', 'Matriz', 'A'), (2, '002', 'ORIENTE-2', 'Sucursal', 'A');
            INSERT Organizacion.UsuarioAgencia VALUES
                (1, 11, '001', 1), (1, 11, '002', 1), (1, 11, '003', 1), (1, 11, '004', 0),
                (1, 21, '003', 1), (1, 22, '004', 0);
        """)
        conn.exec_driver_sql("""
            UPDATE Organizacion.Usuarios SET AgenciaID=2 WHERE IdEntidad=1 AND UsuarioID=11;
            UPDATE Organizacion.Usuarios SET VigenteHastaUTC='20260101'
                WHERE IdEntidad=1 AND UsuarioID=35;
        """)
        for fn in ("fn_Filtro", "fn_Bloqueo"):
            conn.exec_driver_sql(f"""
                CREATE FUNCTION Aislamiento.{fn}(@entidad smallint)
                    RETURNS TABLE WITH SCHEMABINDING AS RETURN
                    SELECT 1 AS Permitido
                    WHERE CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))=@entidad;
            """)
        conn.exec_driver_sql("""
            CREATE SECURITY POLICY Aislamiento.Entidad_Seguridad
                ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.Usuarios,
                ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.Agencia,
                ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Organizacion.UsuarioAgencia
                WITH (STATE=ON);
        """)
        conn.exec_driver_sql("""
            CREATE PROCEDURE Auditoria.usp_RegistrarEvento
                @UsuarioID int, @NombreAccion varchar(85), @TablaAfectada varchar(100),
                @IDRegistro varchar(40), @DireccionIP varchar(50), @Descripcion nvarchar(500),
                @Resultado varchar(20), @RolesWorkOS varchar(300), @CodigoEvento varchar(85),
                @IdAgencia char(3), @IdSesion varchar(64), @Canal varchar(10),
                @IdCorrelacion varchar(64), @TipoObjetivo varchar(100),
                @IdObjetivo varchar(40), @Cambios nvarchar(max)
            AS
                INSERT Auditoria.EvidenciaQA VALUES (
                    CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), @UsuarioID, @NombreAccion, @IDRegistro
                );
        """)
        with en_entidad(Entidad(1)):
            esperar("CERTIFICACION_NO_DISPONIBLE", certificacion.listar, conn, 10)
        migrar(conn, nombre, MIGRACION)
        conn.exec_driver_sql("""
            CREATE USER LectorCertificacionQA WITHOUT LOGIN;
            GRANT SELECT ON Seguridad.CampanaCertificacion TO LectorCertificacionQA;
            GRANT SELECT ON Seguridad.AccesoPorCertificar TO LectorCertificacionQA;
            EXECUTE AS USER = 'LectorCertificacionQA';
        """)
        try:
            with en_entidad(Entidad(1)):
                assert certificacion.listar(conn, 10) == []
        finally:
            conn.exec_driver_sql("REVERT")

    @contextmanager
    def sesion(id_entidad=1):
        with en_entidad(Entidad(id_entidad)), db.connect() as conn:
            entidad(conn, id_entidad)
            conn.commit()
            yield conn

    admin = Usuario(
        "user_admin",
        "session_admin",
        None,
        "QA",
        "admin@example.invalid",
        ("ADMIN",),
        (),
    )
    jefa = Usuario(
        "user_jefa",
        "session_jefa",
        None,
        "QA",
        "jefa@example.invalid",
        ("SUPERVISOR",),
        (),
    )
    revisor = Usuario(
        "user_sec",
        "session_sec",
        None,
        "QA",
        "otro@example.invalid",
        ("SUPERVISOR",),
        (),
    )
    campana = certificacion.CampanaEntrada(
        periodo_desde=date(2026, 10, 1),
        periodo_hasta=date(2026, 12, 31),
        vence_utc=datetime.now(UTC) + timedelta(days=7),
        personas=[
            certificacion.PersonaCampana(usuario_id=20, responsable_id=10),
            certificacion.PersonaCampana(usuario_id=21, responsable_id=10),
            certificacion.PersonaCampana(usuario_id=22, responsable_id=11),
        ],
    )
    ip = "127.0.0.1"
    decision = certificacion.ConfirmacionEntrada(
        comentario="Validado con la jefatura QA."
    )

    with sesion() as conn:
        creada = certificacion.crear(conn, campana, admin, 99, ip)
        assert creada.total_accesos == 3
        esperar("CAMPANA_YA_ABIERTA", certificacion.crear, conn, campana, admin, 99, ip)
    id_campana = creada.id_campana
    with sesion() as conn:
        equipo = certificacion.consultar(conn, id_campana, 10)
        por_usuario = {a.usuario_id: a for a in equipo.accesos}
        assert set(por_usuario) == {20, 21}
        assert por_usuario[20].agencias == ["002"]
        assert por_usuario[20].ultimo_acceso is not None
        assert por_usuario[21].agencias == ["003"]
        otro = certificacion.consultar(conn, id_campana, 11)
        assert len(otro.accesos) == 1 and otro.accesos[0].agencias == []
        esperar(
            "CERTIFICACION_NO_ENCONTRADA", certificacion.consultar, conn, id_campana, 20
        )
    acceso = por_usuario[20].id_acceso
    with sesion(2) as conn:
        esperar(
            "CERTIFICACION_NO_ENCONTRADA",
            certificacion.confirmar,
            conn,
            id_campana,
            acceso,
            decision,
            jefa,
            10,
            ip,
        )
        esperar(
            "CERTIFICACION_NO_ENCONTRADA", certificacion.consultar, conn, id_campana, 10
        )
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Seguridad.AccesoPorCertificar"
            ).scalar_one()
            == 0
        )
    with sesion() as conn:
        esperar(
            "CERTIFICACION_NO_ENCONTRADA",
            certificacion.confirmar,
            conn,
            id_campana,
            acceso,
            decision,
            revisor,
            11,
            ip,
        )
        with patch.object(
            certificacion.audit,
            "registrar_en_transaccion",
            side_effect=SQLAlchemyError("QA"),
        ):
            try:
                certificacion.confirmar(
                    conn, id_campana, acceso, decision, jefa, 10, ip
                )
            except SQLAlchemyError:
                pass
            else:
                raise AssertionError("Una confirmación sin evidencia debió revertirse")
        assert certificacion.consultar(conn, id_campana, 10).accesos[0].decision is None

    with sesion() as conn:
        primera = certificacion.confirmar(
            conn, id_campana, acceso, decision, jefa, 10, ip
        )
        assert (
            certificacion.confirmar(conn, id_campana, acceso, decision, jefa, 10, ip)
            == primera
        )
        assert certificacion.consultar(conn, id_campana, 10).cerrada_utc is None
    with sesion() as conn:
        acceso2 = por_usuario[21].id_acceso
        conn.exec_driver_sql(
            "UPDATE Organizacion.Usuarios SET RolesWorkOS='CAJERO' WHERE UsuarioID=21"
        )
        conn.commit()
        esperar(
            "ACCESO_DESACTUALIZADO",
            certificacion.confirmar,
            conn,
            id_campana,
            acceso2,
            decision,
            jefa,
            10,
            ip,
        )
        conn.exec_driver_sql(
            "UPDATE Organizacion.Usuarios SET RolesWorkOS='ASESOR' WHERE UsuarioID=21"
        )
        conn.commit()
        certificacion.confirmar(conn, id_campana, acceso2, decision, jefa, 10, ip)
        certificacion.confirmar(
            conn, id_campana, otro.accesos[0].id_acceso, decision, revisor, 11, ip
        )
        leida = certificacion.consultar(conn, id_campana, 10)
        assert leida.cerrada_utc is not None
        assert all(
            a.decision == "Confirmar" and a.comentario == decision.comentario
            for a in leida.accesos
        )
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Auditoria.EvidenciaQA"
            ).scalar_one()
            == 4
        )

    def sin_responsable(*ids):
        return certificacion.CampanaEntrada(
            periodo_desde=date(2027, 1, 1),
            periodo_hasta=date(2027, 3, 31),
            vence_utc=datetime.now(UTC) + timedelta(days=7),
            personas=[certificacion.PersonaCampana(usuario_id=i) for i in ids],
        )

    con_varios = sin_responsable(20, 21, 11, 24)
    con_sucursal_ambigua = sin_responsable(20).model_copy(
        update={"periodo_desde": date(2027, 4, 1), "periodo_hasta": date(2027, 6, 30)}
    )
    with sesion() as conn:
        esperar(
            "CERTIFICACION_RESPONSABLE_REQUERIDO",
            certificacion.crear,
            conn,
            sin_responsable(10),
            admin,
            99,
            ip,
        )
        esperar(
            "CERTIFICACION_RESPONSABLE_REQUERIDO",
            certificacion.crear,
            conn,
            sin_responsable(22),
            admin,
            99,
            ip,
        )
        auto = certificacion.crear(conn, con_varios, admin, 99, ip)
        assert auto.total_accesos == 4
        assert {
            a.usuario_id
            for a in certificacion.consultar(conn, auto.id_campana, 11).accesos
        } == {20, 21}
        assert {
            a.usuario_id
            for a in certificacion.consultar(conn, auto.id_campana, 10).accesos
        } == {11, 24}
    with sesion(2) as conn:
        esperar(
            "CERTIFICACION_RESPONSABLE_REQUERIDO",
            certificacion.crear,
            conn,
            sin_responsable(20),
            admin,
            10,
            ip,
        )
    with sesion() as conn:
        conn.exec_driver_sql(
            "UPDATE Organizacion.Usuarios SET Estado='Activo' WHERE UsuarioID=36"
        )
        conn.commit()
        esperar(
            "CERTIFICACION_RESPONSABLE_REQUERIDO",
            certificacion.crear,
            conn,
            con_sucursal_ambigua,
            admin,
            99,
            ip,
        )
        manual = con_sucursal_ambigua.model_copy(
            update={
                "personas": [
                    certificacion.PersonaCampana(usuario_id=20, responsable_id=36)
                ]
            }
        )
        creada = certificacion.crear(conn, manual, admin, 99, ip)
        assert len(certificacion.consultar(conn, creada.id_campana, 36).accesos) == 1

    auth = retiro_certificacion.service
    miembro = SimpleNamespace(id="membresia_qa", status="active")
    membresias = {"user_audit": miembro}
    gestion = Mock()
    gestion.delete_organization_membership.side_effect = lambda _id: membresias.pop(
        "user_audit"
    )
    gestion.create_organization_membership.side_effect = lambda **datos: (
        membresias.update({datos["user_id"]: miembro})
    )
    revocar = Mock()
    monkeypatch.setattr(retiro_certificacion, "bloquear", Mock())
    monkeypatch.setattr(
        retiro_certificacion.caja,
        "jornada_abierta_de_usuario",
        Mock(return_value=False),
    )
    monkeypatch.setattr(
        retiro_certificacion.politica_roles, "para_operaciones", lambda: None
    )
    monkeypatch.setattr(auth, "impedir_edicion_durante_recuperacion", Mock())
    monkeypatch.setattr(auth, "get_organizacion_id", lambda: "org_qa")
    monkeypatch.setattr(
        auth, "get_workos", lambda: SimpleNamespace(user_management=gestion)
    )
    monkeypatch.setattr(auth, "_membresia", membresias.get)
    monkeypatch.setattr(auth, "_slugs", lambda _miembro: {"org-auditor"})
    monkeypatch.setattr(auth, "_revocar_sesiones", revocar)
    monkeypatch.setattr(
        auth,
        "_cargar",
        lambda conn, id_usuario, **_: (
            conn.exec_driver_sql(
                "SELECT UsuarioID, KeyUsuario, RolesWorkOS, Estado, AgenciaID FROM Organizacion.Usuarios WHERE UsuarioID=?",
                (id_usuario,),
            )
            .mappings()
            .one()
        ),
    )

    con_retiro = sin_responsable(20, 21, 22).model_copy(
        update={
            "periodo_desde": date(2027, 7, 1),
            "periodo_hasta": date(2027, 9, 30),
            "personas": [
                certificacion.PersonaCampana(usuario_id=i, responsable_id=10)
                for i in (20, 21, 22)
            ],
        }
    )
    with sesion() as conn:
        campana_retiro = certificacion.crear(conn, con_retiro, admin, 99, ip).id_campana
        filas = certificacion.consultar(conn, campana_retiro, 10).accesos
        assert certificacion.listar(conn, 10)[0].total == 3
        objetivo = filas[-1].id_acceso
        assert not certificacion.listar(conn, 99)
    with sesion(2) as conn:
        assert not certificacion.listar(conn, 10)
        conn.rollback()
        esperar(
            "CERTIFICACION_NO_ENCONTRADA",
            certificacion.retirar,
            conn,
            conn,
            campana_retiro,
            objetivo,
            decision,
            jefa,
            10,
            ip,
        )
    with sesion() as conn:
        esperar(
            "CERTIFICACION_NO_ENCONTRADA",
            certificacion.retirar,
            conn,
            conn,
            campana_retiro,
            objetivo,
            decision,
            revisor,
            11,
            ip,
        )
        with patch.object(
            certificacion.audit,
            "registrar_en_transaccion",
            side_effect=SQLAlchemyError("QA"),
        ):
            try:
                certificacion.retirar(
                    conn, conn, campana_retiro, objetivo, decision, jefa, 10, ip
                )
            except SQLAlchemyError:
                pass
            else:
                raise AssertionError("La decisión y el retiro deben revertirse juntos")
        assert "user_audit" in membresias
        assert (
            certificacion.consultar(conn, campana_retiro, 10).accesos[-1].decision
            is None
        )
        assert (
            conn.exec_driver_sql(
                "SELECT RolesWorkOS FROM Organizacion.Usuarios WHERE UsuarioID=22"
            ).scalar_one()
            == "AUDITOR"
        )
    with sesion() as conn:
        for fila in filas[:2]:
            certificacion.confirmar(
                conn, campana_retiro, fila.id_acceso, decision, jefa, 10, ip
            )
        aplicado = certificacion.retirar(
            conn, conn, campana_retiro, objetivo, decision, jefa, 10, ip
        )
        assert (
            certificacion.retirar(
                conn, conn, campana_retiro, objetivo, decision, jefa, 10, ip
            )
            == aplicado
        )
        revocar.assert_called_with("user_audit")
        assert not membresias
        completa = certificacion.listar(conn, 10)[0]
        assert completa.decididos == completa.total == 3
        assert completa.cerrada_utc is not None
        assert conn.exec_driver_sql(
            "SELECT RolesWorkOS, Estado FROM Organizacion.Usuarios WHERE UsuarioID=22"
        ).one() == ("", "Inactivo")
        assert (
            conn.exec_driver_sql(
                "SELECT UsuarioID FROM Auditoria.EvidenciaQA WHERE Accion='SEG_ACCESO_RETIRADO'"
            ).scalar_one()
            == 10
        )
