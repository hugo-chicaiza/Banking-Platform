"""Vigencias y evaluación E9-01 sobre una base LocalDB desechable."""

import os
from datetime import date
from pathlib import Path
from typing import cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine

from app.core.migraciones.archivos import lotes
from app.modules.aprobaciones.manejadores import Parametro
from app.modules.aprobaciones.registro import Objetivo
from app.modules.creditos import configuracion as c
from app.modules.creditos import garantes
from app.modules.creditos.repository import tasas_vigentes

pytestmark = pytest.mark.skipif(
    os.getenv("E901_SQL_LOCAL") != "1", reason="Requiere SQL Server LocalDB"
)
DSN = (
    r"DRIVER={ODBC Driver 18 for SQL Server};SERVER=(localdb)\MSSQLLocalDB;"
    "Trusted_Connection=yes;Encrypt=no;DATABASE="
)
MIGRACIONES = Path(__file__).resolve().parents[2] / "migrations"


def test_e905_vincula_con_consentimiento_y_limite(bd):
    with bd.begin() as conn:
        conn.exec_driver_sql("""
            ALTER TABLE Clientes.Cliente ADD Identificacion varchar(13) NULL, IdAgenciaRegistro char(3) NULL,
                FechaConsentimiento datetime2(7) NULL, ConsentimientoDatos bit NULL, Estado varchar(10) NULL;
            ALTER TABLE Credito.CreditoSolicitud ADD IdAgencia char(3) NULL, IdGarante int NULL;
            CREATE TABLE Credito.Garante (
                IdGarante int PRIMARY KEY, IdCliente int NULL, Identificacion varchar(13),
                EsExterno bit NOT NULL
            );
            CREATE TABLE Credito.CreditoGarante (
                IdSolicitud bigint NOT NULL, IdGarante int NOT NULL,
                Estado varchar(10) NOT NULL DEFAULT 'Activo', PRIMARY KEY (IdSolicitud,IdGarante)
            );
        """)
        conn.exec_driver_sql("""
            UPDATE Clientes.Cliente SET Identificacion='0100000001' WHERE IdCliente=1;
            UPDATE Credito.CreditoSolicitud SET IdAgencia='001';
            INSERT Credito.Garante VALUES (5,NULL,'0100000002',1),(6,NULL,'0100000001',1);
        """)
        _migrar(
            conn,
            "cooperativa/202612012100_creditos_garantes.up.sql",
            "seguridad/202612012100_creditos_garantes_eventos.up.sql",
        )
        conn.exec_driver_sql("""
            UPDATE Credito.Garante SET IdAgenciaRegistro='001', FechaNacimiento='19900101';
        """)
        with pytest.raises(HTTPException, match="CONSENTIMIENTO_GARANTE_REQUERIDO"):
            garantes.vincular(conn, 1, 5, "001")
        conn.exec_driver_sql(
            "UPDATE Credito.Garante SET FechaConsentimiento='20200101'"
        )
        with pytest.raises(HTTPException, match="GARANTE_ES_DEUDOR"):
            garantes.vincular(conn, 1, 6, "001")
        garantes.vincular(conn, 1, 5, "001")
        conn.exec_driver_sql("""
            UPDATE Parametros.ParametroValor SET Valor='1'
            WHERE IdParametro=(SELECT IdParametro FROM Parametros.Parametro WHERE Clave='CRE_GARANTE_MAX_CREDITOS');
        """)
        with pytest.raises(HTTPException, match="GARANTE_EXCEDE_LIMITE"):
            garantes.vincular(conn, 2, 5, "001")
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Credito.CreditoGarante"
            ).scalar_one()
            == 1
        )


def _migrar(conn, *archivos):
    conn.exec_driver_sql(
        "DECLARE @base sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_database',@base;"
    )
    for ruta in archivos:
        for lote in lotes((MIGRACIONES / ruta).read_text(encoding="utf-8")):
            conn.exec_driver_sql(lote)


@pytest.fixture
def bd():
    nombre = "E901_" + uuid4().hex
    with pyodbc.connect(DSN + "master", autocommit=True, timeout=5) as admin:
        admin.execute(f"CREATE DATABASE [{nombre}]")
        motor = create_engine(
            "mssql+pyodbc://",
            creator=lambda: pyodbc.connect(DSN + nombre, timeout=5),
            hide_parameters=True,
        )
        try:
            with motor.begin() as conn:
                for esquema in (
                    "Credito",
                    "Clientes",
                    "Contabilidad",
                    "Organizacion",
                    "ProductosFinancieros",
                    "Seguridad",
                    "Auditoria",
                ):
                    conn.exec_driver_sql(f"CREATE SCHEMA {esquema}")
                conn.exec_driver_sql("""
                    CREATE TABLE Organizacion.Agencia (IdAgencia char(3) PRIMARY KEY);
                    CREATE TABLE Contabilidad.FechaContable (IdFechaContable int PRIMARY KEY,Fecha date);
                    CREATE TABLE ProductosFinancieros.Producto (IdProducto int PRIMARY KEY,IdTipoCredito int);
                    CREATE TABLE ProductosFinancieros.SubProducto
                        (IdSubProducto int PRIMARY KEY,IdProducto int,EstadoSubProducto varchar(15));
                    CREATE TABLE ProductosFinancieros.ProductoTasaInteres
                        (IdTasaInteres int,IdSubProducto int,IdProducto int,Estado char(1));
                    CREATE TABLE Clientes.Cliente (IdCliente int PRIMARY KEY,FechaNacimiento date);
                    CREATE TABLE Credito.TipoCredito (IdTipoCredito int PRIMARY KEY,CodigoTipoCredito varchar(15),Subsegmento varchar(2));
                    CREATE TABLE Credito.SegmentoCredito (Codigo varchar(2) PRIMARY KEY,Nombre varchar(60));
                    CREATE TABLE Credito.ReporteBuro (IdReporte bigint PRIMARY KEY,Score smallint);
                    CREATE TABLE Credito.TasaInteres (IdTasaInteres int PRIMARY KEY,IdTipoCredito int,TipoTasa varchar(20),
                        Estado char(1),PlazoMaximoMeses smallint,TasaNominalAnual decimal(6,4),
                        MontoMinimo decimal(18,2),MontoMaximo decimal(18,2),VigenciaDesde date,VigenciaHasta date,
                        RecargoMoraSobreTasa decimal(6,4));
                    CREATE TABLE Credito.CreditoSolicitud (IdSolicitud bigint PRIMARY KEY,IdCliente int,IdTipoCredito int,
                        IdProducto int,IdSubProducto int,Monto decimal(18,2),PlazoMeses smallint,TasaNominalAnual decimal(6,4),
                        CuotaReferencial decimal(18,2),CapacidadPago decimal(18,2),FechaSolicitud date,Estado varchar(20),
                        IdReporteBuro bigint,TipoRevision varchar(20),FechaResolucion datetime2,
                        IdFechaContable int,SistemaAmortizacion varchar(10));
                    CREATE TABLE Credito.CreditoSolicitudHistorialEstado (IdSolicitud bigint,
                        Observacion nvarchar(500),ModificadoPor int,FechaHora datetime2);
                    CREATE TABLE Credito.ParametroPolitica (IdParametro int IDENTITY PRIMARY KEY, Clave varchar(50),
                        Valor decimal(18,6),Unidad varchar(15),Descripcion varchar(250),
                        VigenciaDesde date,VigenciaHasta date,Estado varchar(10));
                    CREATE TABLE Seguridad.TransaccionesInterfaz (CodigoTransaccion varchar(30) PRIMARY KEY,
                        NombreTransaccion nvarchar(120),Modulo varchar(30),BaseObjetivo varchar(20),
                        RolesEjecucion nvarchar(400),PermisoAprobacion varchar(40),EsSensible bit,Estado char(1));
                    CREATE TABLE Auditoria.TipoEvento (CodigoEvento varchar(100) PRIMARY KEY,Modulo varchar(30),
                        Severidad varchar(12),EnTransaccion bit);
                    INSERT Clientes.Cliente VALUES (1,'19900101');
                    INSERT Contabilidad.FechaContable VALUES (1,'20261130'),(2,'20261201');
                    INSERT Credito.TipoCredito VALUES (1,'CONSUMO','CO');
                    INSERT Credito.SegmentoCredito VALUES ('CO','Consumo');
                    INSERT ProductosFinancieros.Producto VALUES (1,1);
                    INSERT ProductosFinancieros.SubProducto VALUES (1,1,'Activo');
                    INSERT Credito.TasaInteres VALUES (1,1,'CREDITO','A',60,0.1800,0,NULL,'20260101',NULL,0);
                    INSERT ProductosFinancieros.ProductoTasaInteres VALUES(1,NULL,1,'A');
                    INSERT Credito.ParametroPolitica (Clave,Valor,Unidad,VigenciaDesde,Estado)
                    VALUES ('CUOTA_INGRESO_MAX',40,'Porcentaje','20260101','Activo'),
                           ('TASA_MAXIMA_CONSUMO',20,'Porcentaje','20260101','Activo');
                    INSERT Credito.CreditoSolicitud VALUES
                       (1,1,1,1,1,1000,12,0.1700,300,1000,'20261130','REVISION_MANUAL',NULL,NULL,NULL,1,'FRANCES'),
                       (2,1,1,1,1,1000,12,0.1700,300,1000,'20261130','REVISION_MANUAL',NULL,NULL,NULL,2,'ALEMAN');
                """)
                _migrar(
                    conn,
                    "20261118_evaluar_tasa_vinculada.tsql",
                    "cooperativa/202611172000_parametros_estructura.up.sql",
                    "cooperativa/202611291600_creditos_tasa_por_tramo.up.sql",
                    "cooperativa/202611292000_creditos_configuracion.up.sql",
                    "cooperativa/202611292001_creditos_evaluacion.up.sql",
                    "seguridad/202611292000_creditos_aprobacion.up.sql",
                )
            yield motor
        finally:
            motor.dispose()
            admin.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{nombre}]")


def _evaluar(conn, solicitud: int) -> str:
    return conn.exec_driver_sql(
        """
        DECLARE @resultado varchar(20);
        EXEC Credito.usp_EvaluarSolicitudCredito @IdSolicitud=?, @EvaluadoPor=1,
            @Aplicar=0, @Resultado=@resultado OUTPUT;
        SELECT @resultado;
        """,
        (solicitud,),
    ).scalar_one()


def test_politica_historica_y_configuracion_aprobada(bd, monkeypatch):
    hoy = date(2026, 11, 30)
    nuevo = date(2026, 12, 1)
    monkeypatch.setattr(c, "fecha_contable", lambda _: hoy)
    with bd.begin() as conn:
        assert _evaluar(conn, 1) == _evaluar(conn, 2) == "APROBADA"
        Parametro().aplicar(
            conn,
            Objetivo("Parametro", "CRE_CUOTA_INGRESO_MAX", None),
            {"valor": "25", "vigenciaDesde": nuevo.isoformat()},
            "user_validado",
            1,
        )
        assert _evaluar(conn, 1) == "APROBADA"
        assert _evaluar(conn, 2) == "RECHAZADA"
        objetivo = Objetivo(c.TIPO_OBJETIVO, "tasas:1", None)
        contenido = {
            "vigenciaDesde": nuevo.isoformat(),
            "motivo": "Configurar tramos aprobados",
            "filas": [
                {"tasaNominalAnual": "0.16", "plazoMaximoMeses": 24},
                {
                    "tasaNominalAnual": "0.18",
                    "plazoMinimoMeses": 25,
                    "plazoMaximoMeses": 60,
                },
            ],
        }
        plan = c.Programador().preparar(conn, objetivo, contenido, hoy)
        assert c.vigente(conn, "tasas", 1, nuevo) is None
        c.Programador().aplicar(conn, objetivo, plan.contenido, "user_validado", 2)
        assert len(tasas_vigentes(conn, 1, nuevo, None, 1)) == 2
        assert len(tasas_vigentes(conn, 1, hoy, None, 1)) == 1
        assert c.versiones(conn, "bandas", 0)[0]["PorConfirmar"] is True
        assert (
            conn.exec_driver_sql(
                "SELECT CodigoEvento FROM Auditoria.TipoEvento WHERE Modulo='creditos'"
            ).scalar_one()
            == "CRE_CONFIGURACION_PROGRAMADA"
        )


def test_reversion_del_evaluador_restaura_la_version_anterior_y_es_repetible(bd):
    consulta = (
        "SELECT OBJECT_DEFINITION(OBJECT_ID('Credito.usp_EvaluarSolicitudCredito'))"
    )
    aplicar = "cooperativa/202611292001_creditos_evaluacion.up.sql"
    revertir = "cooperativa/202611292001_creditos_evaluacion.down.sql"
    with bd.begin() as conn:
        vigente = conn.exec_driver_sql(consulta).scalar_one()
        _migrar(conn, revertir)
        anterior = conn.exec_driver_sql(consulta).scalar_one()
        assert anterior != vigente
        assert _evaluar(conn, 1) == "APROBADA"

        _migrar(conn, revertir)
        assert conn.exec_driver_sql(consulta).scalar_one() == anterior
        _migrar(
            conn,
            "20261118_evaluar_tasa_vinculada.tsql",
            "cooperativa/202611291600_creditos_tasa_por_tramo.up.sql",
        )
        assert conn.exec_driver_sql(consulta).scalar_one() == anterior

        _migrar(conn, aplicar)
        assert conn.exec_driver_sql(consulta).scalar_one() == vigente


def test_esquema_e904_conserva_el_evaluador_y_admite_registrada(bd):
    from fastapi import HTTPException

    from app.modules.creditos.configuracion_schemas import Condiciones
    from app.modules.creditos.registro_solicitud import evaluar
    from app.modules.creditos.schemas import SistemaAmortizacion

    condiciones = Condiciones(
        plazo_minimo_meses=1,
        plazo_maximo_meses=60,
        sistemas_amortizacion=[SistemaAmortizacion.FRANCES],
        dias_gracia_mora=0,
        garante_personal="NO_EXIGIDO",
    )

    consulta = (
        "SELECT OBJECT_DEFINITION(OBJECT_ID('Credito.usp_EvaluarSolicitudCredito'))"
    )
    with bd.begin() as conn:
        conn.exec_driver_sql("CREATE SCHEMA Cuentas")
        conn.exec_driver_sql("CREATE TABLE Cuentas.Cuenta (IdCuenta int PRIMARY KEY)")
        conn.exec_driver_sql("""
            ALTER TABLE Credito.CreditoSolicitud WITH CHECK ADD
                CONSTRAINT CK_CreditoSolicitud_Estado
                CHECK (Estado IN ('APROBADA','RECHAZADA','DESISTIDA','REVISION_MANUAL')),
                CONSTRAINT CK_CreditoSolicitud_Resolucion
                CHECK (Estado IN ('APROBADA','REVISION_MANUAL') OR FechaResolucion IS NOT NULL)
        """)
        definicion = conn.exec_driver_sql(consulta).scalar_one()
        conn.exec_driver_sql("""
            UPDATE Credito.CreditoSolicitud SET Estado='RECHAZADA', FechaResolucion=SYSUTCDATETIME()
            WHERE IdSolicitud<>1;
        """)
        _migrar(conn, "cooperativa/202611301230_creditos_solicitudes.up.sql")
        conn.exec_driver_sql("""
            UPDATE Credito.CreditoSolicitud SET Estado='REGISTRADA', FechaResolucion=NULL
            WHERE IdSolicitud=1;
        """)
        assert conn.exec_driver_sql(consulta).scalar_one() == definicion
        assert _evaluar(conn, 1) == "APROBADA"
        fecha = conn.exec_driver_sql(
            "SELECT FechaSolicitud FROM Credito.CreditoSolicitud WHERE IdSolicitud=1"
        ).scalar_one()
        exige = condiciones.model_copy(update={"garante_personal": "SIEMPRE"})
        with pytest.raises(HTTPException) as error:
            evaluar(conn, 1, 7, fecha, exige)
        detalle = cast(dict[str, object], error.value.detail)
        assert detalle["code"] == "GARANTE_REQUERIDO"
        evaluar(conn, 1, 7, fecha, condiciones)
        fila = conn.exec_driver_sql("""
            SELECT EstadoNuevo, CodigoMotivo, JSON_VALUE(Valores, '$.cuota')
            FROM Credito.CreditoSolicitudHistorialEstado WHERE IdSolicitud=1
        """).one()
        assert fila[0:2] == ("APROBADA", "EVALUACION_APROBADA")
        assert fila[2] is not None
        conn.exec_driver_sql("""
            UPDATE Credito.CreditoSolicitud
            SET Estado='REGISTRADA', FechaResolucion=NULL, CuotaReferencial=450
            WHERE IdSolicitud=1;
        """)
        evaluar(conn, 1, 7, fecha, exige)
        rechazo = conn.exec_driver_sql("""
            SELECT CodigoMotivo, CONVERT(decimal(10,2),JSON_VALUE(Valores, '$.porcentajeCuotaCapacidad'))
            FROM Credito.CreditoSolicitudHistorialEstado WHERE EstadoNuevo='RECHAZADA'
        """).one()
        assert rechazo[0] == "CUOTA_INGRESO_MAX"
        assert rechazo[1] == 45
