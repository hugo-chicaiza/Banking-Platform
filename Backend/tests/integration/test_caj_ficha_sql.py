"""Laboratorio desechable, solo instancia local y autenticación integrada."""

import json
import os
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import URL, create_engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.core.database import entidad
from app.core.security.auth import Usuario
from app.modules.caja import ficha
from app.modules.seguridad import funciones
from scripts import generar_aislamiento as rls

pytestmark = pytest.mark.skipif(
    os.getenv("CAJ_I06_SQL_LOCAL") != "1", reason="SQL Server local optativo"
)


def _motor(base: str):
    return create_engine(
        URL.create(
            "mssql+pyodbc",
            host=".",
            database=base,
            query={
                "driver": "ODBC Driver 18 for SQL Server",
                "TrustServerCertificate": "yes",
            },
        ),
        poolclass=NullPool,
    )


@contextmanager
def _conexion(motor, numero):
    with entidad.en_entidad(entidad.Entidad(numero)), motor.connect() as conn:
        try:
            yield conn
        finally:
            conn.rollback()
            conn.exec_driver_sql("USE master")
            conn.commit()


def _preparar_rls(conn):
    conn.exec_driver_sql(rls._base()["00_base.up.sql"])
    for esquema, tabla in (
        ("Caja", "JornadasCaja"),
        ("Clientes", "Cliente"),
        ("Cuentas", "Cuenta"),
        ("ProductosFinancieros", "Producto"),
        ("Auditoria", "EventoPendiente"),
    ):
        conn.exec_driver_sql(f"""
            ALTER TABLE [{esquema}].[{tabla}] ADD CONSTRAINT DF_{tabla}_IdEntidad
                DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))) FOR IdEntidad;
            EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Propia',
                @level0type=N'SCHEMA', @level0name=N'{esquema}', @level1type=N'TABLE', @level1name=N'{tabla}';
        """)
    for esquema, tabla in (
        ("ProductosFinancieros", "TipoProducto"),
        ("Auditoria", "TipoEvento"),
    ):
        conn.exec_driver_sql(f"""
            EXEC sys.sp_addextendedproperty @name=N'multientidad', @value=N'Común',
                @level0type=N'SCHEMA', @level0name=N'{esquema}', @level1type=N'TABLE', @level1name=N'{tabla}';
        """)
    scripts = rls.politicas(conn.execute(rls.TABLAS_SQL).mappings().all())
    for nombre, sql in sorted(scripts.items()):
        if nombre.endswith(".up.sql") or nombre.startswith("activar_"):
            conn.exec_driver_sql(sql)


@pytest.fixture
def laboratorio():
    base = "LabCAJI06_" + uuid4().hex
    with (
        entidad.en_entidad(entidad.Entidad(1)),
        _motor("master")
        .connect()
        .execution_options(isolation_level="AUTOCOMMIT") as admin,
    ):
        admin.exec_driver_sql(f"CREATE DATABASE [{base}]")
        try:
            motor = _motor(base)
            entidad.instalar_contexto(motor)
            with _conexion(motor, 1) as conn:
                for esquema in (
                    "Clientes",
                    "Caja",
                    "Cuentas",
                    "ProductosFinancieros",
                    "Auditoria",
                ):
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql("""
                    CREATE TABLE Caja.JornadasCaja(IdJornadaCaja int NOT NULL, IdEntidad smallint NOT NULL, PRIMARY KEY(IdJornadaCaja,IdEntidad),
                        IdUsuario int, IdAgencia varchar(5), Estado varchar(10));
                    CREATE TABLE Clientes.Cliente(IdCliente int NOT NULL, IdEntidad smallint NOT NULL, PRIMARY KEY(IdCliente,IdEntidad),
                        IdAgenciaRegistro varchar(5), TipoDocumento char(1), Identificacion varchar(20), Nombres varchar(20), Apellidos varchar(20), RazonSocial varchar(20), Estado varchar(15));
                    CREATE TABLE Cuentas.Cuenta(IdCuenta int, IdEntidad smallint NOT NULL, IdCliente int, NumeroCuenta varchar(20),
                        IdProducto int, IdAgencia varchar(5), Saldo decimal(18,2), SaldoRetenido decimal(18,2), Estado varchar(15),
                        FechaApertura datetime, FechaUltimoMovimiento datetime, FechaCierre datetime);
                    CREATE TABLE ProductosFinancieros.Producto(IdProducto int, IdEntidad smallint NOT NULL, TipoCuenta varchar(20),
                        IdTipoProducto int, PermiteOperacionesPresenciales bit);
                    CREATE TABLE ProductosFinancieros.TipoProducto(IdTipoProducto int,Codigo varchar(30));
                    CREATE TABLE Auditoria.EventoPendiente(IdEntidad smallint NOT NULL, IdEvento uniqueidentifier,CodigoEvento varchar(50),Contenido nvarchar(max), FechaCreacionUTC datetime2(7) NOT NULL DEFAULT SYSUTCDATETIME());
                    INSERT Caja.JornadasCaja VALUES(1,1,7,'001','ABIERTA'),(2,2,7,'001','ABIERTA');
                    INSERT Clientes.Cliente VALUES(11,1,'001','C','1234567890','Uno','Prueba',NULL,'Activo'),
                        (22,2,'001','C','1234567890','Dos','Prueba',NULL,'Activo');
                    INSERT ProductosFinancieros.Producto VALUES(5,1,'Ahorro',1,1),(6,2,'Ahorro',1,1);
                    INSERT Cuentas.Cuenta VALUES(10,1,11,'987654321',5,'001',35,5,'Bloqueada',NULL,NULL,NULL),
                        (20,2,22,'111111111',6,'001',60,0,'Activa',NULL,NULL,NULL),
                        (21,2,11,'222222222',6,'001',90,0,'Activa',NULL,NULL,NULL),
                        (30,1,11,'333333333',5,'002',800,0,'Activa',NULL,NULL,NULL);
                    INSERT Clientes.Cliente VALUES(33,1,'002','C','3234567890','Tres','Prueba',NULL,'Activo');
                    DECLARE @db sysname=DB_NAME();
                    EXEC sys.sp_set_session_context N'migration_database',@db;
                """)
                ruta = Path(__file__).resolve().parents[2] / "migrations/cooperativa"
                conn.exec_driver_sql("""
                    CREATE TABLE Auditoria.TipoEvento(CodigoEvento varchar(50) PRIMARY KEY, Modulo varchar(30),
                        Severidad varchar(20), EnTransaccion bit, Estado char(1) DEFAULT 'A');
                """)
                conn.exec_driver_sql(
                    "CREATE VIEW Auditoria.vw_Bitacora AS SELECT CodigoEvento, CodigoEvento AS NombreAccion FROM Auditoria.EventoPendiente"
                )
                _preparar_rls(conn)
                for paso in ("up", "up", "down", "up"):
                    conn.exec_driver_sql(
                        (ruta / f"202612271200_caj_i06_atencion.{paso}.sql").read_text()
                    )
                    conn.exec_driver_sql(
                        (
                            ruta.parent
                            / "seguridad"
                            / f"202612271201_caj_i06_eventos.{paso}.sql"
                        ).read_text()
                    )
                assert (
                    conn.exec_driver_sql(
                        "SELECT COUNT(*) FROM Auditoria.TipoEvento"
                    ).scalar()
                    == 6
                )
                conn.commit()
                yield conn
        finally:
            admin.exec_driver_sql(f"DROP DATABASE [{base}]")


def test_ficha_aislada_y_auditada(laboratorio, monkeypatch, eventos_auditados):
    conn = laboratorio
    monkeypatch.setattr(funciones, "activa", lambda: False)
    autorizacion = SimpleNamespace(funciones={"cuentas.verNumero"})
    monkeypatch.setattr(funciones, "efectivos", lambda _: autorizacion)
    usuario = Usuario(
        "operador",
        "sesion",
        None,
        "",
        "",
        ("CAJERO", "SUPERVISOR"),
        ("cuentas-ver-numero",),
        "001",
        7,
    )
    args = (conn, usuario, 7, "127.0.0.1")
    dato = ficha.BuscarSocio(cedula="1234567890")
    resultado = ficha.consultar(*args, dato)
    # REQ asvs 14.2.6
    # REQ asvs 15.3.1
    # REQ cruce K-DAT-06
    # REQ cruce K-DES-09
    respuesta = resultado.model_dump(by_alias=True)
    assert set(respuesta) == {
        "idAtencion",
        "nombre",
        "identificacion",
        "cuentas",
        "alertas",
        "fotoPng",
        "firmaPng",
    }
    assert set(respuesta["cuentas"][0]) == {
        "numeroCuenta",
        "tipoCuenta",
        "estado",
        "saldo",
        "saldoRetenido",
        "saldoDisponible",
        "alertas",
    }
    assert resultado.foto_png == ficha._ejemplo(False, 11)
    assert resultado.firma_png == ficha._ejemplo(True, 11)
    assert resultado.nombre == "Uno Prueba" and resultado.identificacion == "******7890"
    # la cuenta de la otra agencia también se ve; la de la otra cooperativa, no
    assert sorted(c.saldo for c in resultado.cuentas) == [35, 800]
    propia = next(c for c in resultado.cuentas if c.saldo == 35)
    assert propia.saldo_disponible == 30 and propia.numero_cuenta == "*****4321"
    with conn.begin():
        # REQ asvs 16.3.2
        # REQ cruce K-REG-05
        eventos = conn.exec_driver_sql(
            "SELECT CodigoEvento,Contenido,FechaCreacionUTC FROM Auditoria.EventoPendiente"
        ).all()
        assert {e[0] for e in eventos} == {"CAJ_FICHA", "CAJ_FOTO", "CAJ_FIRMA"}
        assert len(eventos) == 3
        for _, contenido, fecha in eventos:
            assert fecha is not None
            evento = json.loads(contenido)
            assert evento["sujeto"] == "operador" and evento["idObjetivo"] == "11"
            assert all(
                v not in contenido
                for v in (
                    "1234567890",
                    "987654321",
                    resultado.nombre,
                    resultado.foto_png,
                    resultado.firma_png,
                )
            )
    cierre = ficha.Atencion(id_atencion=resultado.id_atencion)
    with pytest.raises(HTTPException, match="404"):
        ficha.finalizar(conn, replace(usuario, id_sesion="otra"), 7, "", cierre)
    revelar = ficha.RevelarFicha(
        id_atencion=cierre.id_atencion,
        campo="numeroCuenta",
        indice=0,
        id_desafio="prueba",
        comprobante="prueba",
        codigo="123456",
    )
    solicitud = ficha.CampoFicha(
        id_atencion=cierre.id_atencion, campo="numeroCuenta", indice=0
    )
    with pytest.raises(HTTPException, match="403"):
        ficha.identificador(conn, replace(usuario, permisos=()), 7, "", solicitud)
    autorizacion.funciones.clear()
    with pytest.raises(HTTPException, match="403"):
        ficha.identificador(*args, solicitud)
    autorizacion.funciones.add("cuentas.verNumero")
    monkeypatch.setattr(
        ficha.mfa,
        "pedir_desafio",
        lambda *_: ficha.mfa.Desafio("reto", "firma", "fecha"),
    )
    reto = ficha.identificador(*args, solicitud)
    assert isinstance(reto, ficha.DesafioRevelacion) and reto.id_desafio == "reto"
    with pytest.raises(HTTPException, match="403"):
        ficha.identificador(conn, replace(usuario, roles=("CAJERO",)), 7, "", solicitud)
    monkeypatch.setattr(ficha.mfa, "verificar", lambda *_: False)
    with pytest.raises(HTTPException, match="422"):
        ficha.identificador(*args, revelar)
    monkeypatch.setattr(ficha.mfa, "verificar", lambda *_: True)
    assert ficha.identificador(*args, revelar) == ficha.ValorFicha(valor="987654321")
    assert any(
        e.accion == "CAJ_DESAFIO"
        and e.resultado == "Fallido"
        and e.sujeto == "operador"
        for e in eventos_auditados
    )
    assert any(
        e.accion == "CAJ_REVELAR" and e.resultado == "Fallido" and e.id_registro == "11"
        for e in eventos_auditados
    )
    with conn.begin():
        datos = conn.exec_driver_sql(
            "SELECT Contenido FROM Auditoria.EventoPendiente WHERE CodigoEvento='CAJ_REVELAR'"
        ).scalar_one()
        assert json.loads(datos)["idObjetivo"] == "11"
        assert "idCuenta=10" in datos
        assert "987654321" not in datos and "1234567890" not in datos
    with _conexion(conn.engine, 2) as otra:
        args_b = (otra, usuario, 7, "127.0.0.1")
        with otra.begin():
            assert (
                otra.exec_driver_sql("SELECT COUNT(*) FROM Caja.AtencionSocio").scalar()
                == 0
            )
            assert (
                otra.exec_driver_sql(
                    "UPDATE Caja.AtencionSocio SET FinUtc=SYSUTCDATETIME()"
                ).rowcount
                == 0
            )
        with pytest.raises(DBAPIError, match="33504"), otra.begin():
            otra.exec_driver_sql(
                "INSERT Caja.AtencionSocio(IdEntidad, IdAtencion, IdJornadaCaja, IdCliente, Sesion) VALUES (1, NEWID(), 1, 11, 0x01)"
            )
        assert ficha.consultar(*args_b, dato).nombre == "Dos Prueba"
        with pytest.raises(HTTPException, match="404"):
            ficha.consultar(*args_b, ficha.BuscarSocio(numero_cuenta="987654321"))
        with pytest.raises(HTTPException, match="404"):
            ficha.finalizar(*args_b, cierre)
        with pytest.raises(HTTPException, match="404"):
            ficha.identificador(*args_b, revelar)
    fin = ficha.finalizar(*args, cierre)
    with conn.begin():
        inicio, final = conn.exec_driver_sql(
            "SELECT InicioUtc,FinUtc FROM Caja.AtencionSocio WHERE IdEntidad=1"
        ).one()
    assert fin.duracion_ms == round((final - inicio).total_seconds() * 1000) > 0
    assert ficha.finalizar(*args, cierre) == fin
    with pytest.raises(HTTPException, match="404"):
        ficha.identificador(*args, revelar)

    segunda = ficha.consultar(*args, ficha.BuscarSocio(numero_cuenta="987654321"))
    assert segunda.nombre == resultado.nombre
    with conn.begin():
        conn.exec_driver_sql(
            "ALTER TABLE Auditoria.EventoPendiente WITH NOCHECK ADD CONSTRAINT CK_SinFirma CHECK (CodigoEvento <> 'CAJ_FIRMA')"
        )
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        ficha.consultar(*args, dato)
    with conn.begin():
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Caja.AtencionSocio WHERE IdEntidad=1"
            ).scalar()
            == 2
        )


def test_alcance_agencia_jornada_y_permiso(laboratorio, monkeypatch):
    # REQ asvs 8.2.3
    # REQ cruce K-ACC-47
    from unittest.mock import Mock

    conn = laboratorio
    usuario = Usuario("operador", "sesion", None, "", "", ("CAJERO",), (), "001", 7)
    args = (conn, usuario, 7, "127.0.0.1")
    dato = ficha.BuscarSocio(cedula="1234567890")
    monkeypatch.setattr(funciones, "activa", lambda: True)
    permisos = {"clientes.consultar", "cuentas.consultar", "cuentas.verSaldo"}
    monkeypatch.setattr(funciones, "efectivos", lambda _: Mock(funciones=permisos))
    for permiso in list(permisos):
        permisos.remove(permiso)
        with pytest.raises(HTTPException, match="403"):
            ficha.consultar(*args, dato)
        permisos.add(permiso)
    for otro in (
        replace(usuario, roles=("SUPERVISOR",)),
        replace(usuario, id_agencias=("002",)),
    ):
        with pytest.raises(HTTPException, match="403"):
            ficha.consultar(conn, otro, 7, "", dato)
    for de_otra_agencia in (
        ficha.BuscarSocio(cedula="3234567890"),
        ficha.BuscarSocio(numero_cuenta="333333333"),
    ):
        assert ficha.consultar(*args, de_otra_agencia).nombre
    with pytest.raises(HTTPException, match="404"):  # cuenta de otra cooperativa
        ficha.consultar(*args, ficha.BuscarSocio(numero_cuenta="222222222"))
    vista = ficha.consultar(*args, dato)
    assert sorted(c.saldo for c in vista.cuentas) == [35, 800]
    cierre = ficha.Atencion(id_atencion=vista.id_atencion)
    pedido = ficha.RevelarFicha(
        id_atencion=vista.id_atencion,
        campo="identificacion",
        indice=None,
        id_desafio="prueba",
        comprobante="prueba",
        codigo="123456",
    )
    verificador = Mock(return_value=True)
    monkeypatch.setattr(ficha.mfa, "verificar", verificador)
    with pytest.raises(HTTPException, match="403"):
        ficha.identificador(*args, pedido)
    permisos.add("clientes.verSensible")
    otra = replace(usuario, id_agencia="002")
    with pytest.raises(HTTPException, match="409"):
        ficha.consultar(conn, otra, 7, "", dato)
    with conn.begin():
        conn.exec_driver_sql(
            "UPDATE Caja.JornadasCaja SET Estado='CERRADA' WHERE IdJornadaCaja=1"
        )
        conn.exec_driver_sql("INSERT Caja.JornadasCaja VALUES(3,1,7,'002','ABIERTA')")
    assert len(ficha.consultar(conn, otra, 7, "", dato).cuentas) == 2
    for operador in (otra, usuario):
        if operador == usuario:
            with conn.begin():
                conn.exec_driver_sql(
                    "UPDATE Caja.JornadasCaja SET Estado='CERRADA' WHERE IdJornadaCaja=3"
                )
                conn.exec_driver_sql(
                    "INSERT Caja.JornadasCaja VALUES(4,1,7,'001','ABIERTA')"
                )
        with pytest.raises(HTTPException, match="404"):
            ficha.finalizar(conn, operador, 7, "", cierre)
        with pytest.raises(HTTPException, match="404"):
            ficha.identificador(conn, operador, 7, "", pedido)
    verificador.assert_not_called()
    with conn.begin():
        assert (
            conn.exec_driver_sql(
                "SELECT FinUtc FROM Caja.AtencionSocio WHERE IdJornadaCaja=1"
            ).scalar_one()
            is None
        )
        ruta = Path(__file__).resolve().parents[2] / "migrations/seguridad"
        for paso, estado in (("down", "I"), ("up", "A")):
            conn.exec_driver_sql(
                (ruta / f"202612271201_caj_i06_eventos.{paso}.sql").read_text()
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT Estado FROM Auditoria.TipoEvento WHERE CodigoEvento='CAJ_FICHA'"
                ).scalar_one()
                == estado
            )
