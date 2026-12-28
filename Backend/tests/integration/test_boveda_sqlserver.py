"""BOV real en SQL Server local: migración, persistencia, rollback y concurrencia."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from typing import Any, cast

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.boveda import repository as boveda_repo
from app.modules.boveda import service
from app.modules.boveda.schemas import ArqueoBovedaRequest
from app.modules.boveda.solicitudes import service as solicitudes
from app.modules.boveda.solicitudes.schemas import (
    CierreRequest,
    DespachoRequest,
    RecepcionRequest,
    SolicitudMovimientoRequest,
)
from app.modules.caja import service as caja
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.asientos import reversar
from app.modules.contabilidad.plantillas import (
    Linea,
    Version,
    confirmar_aprobacion,
    crear,
)
from app.modules.contabilidad.reglas import listar_reglas
from app.modules.organizacion import bovedas_agencia
from app.modules.organizacion.schemas import BovedaEstadoUpdate
from tests.integration.boveda_sql_lab import LaboratorioBoveda
from tests.sesion import USUARIO

pytestmark = pytest.mark.skipif(
    os.getenv("BOV_LOCAL_SQL") != "1",
    reason="Laboratorio local BOV deshabilitado (BOV_LOCAL_SQL=1)",
)
OPERADOR = replace(USUARIO, roles=("SUPERVISOR",), id_interno=7)
APROBADOR = replace(OPERADOR, id_interno=9)
RECEPTOR = replace(OPERADOR, id_agencia="002", id_interno=10)


@pytest.fixture
def motor(monkeypatch):
    lab = LaboratorioBoveda()
    # crear() también valida la migración dos veces antes de insertar datos ficticios.
    try:
        engine = lab.crear()
        monkeypatch.setattr(service, "validar_participante_boveda", lambda *args: None)
        monkeypatch.setattr(
            service.contabilidad, "ahora_ecuador", lambda: datetime(2026, 11, 16, 10)
        )
        with engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO Organizacion.Agencia (IdAgencia,Codigo,TipoAgencia,Estado,FechaCreacion,IdCiudad,IdEntidad)
                VALUES ('001','LAB1','Matriz','A',GETDATE(),1,1),('002','LAB2','Sucursal','A',GETDATE(),1,1);
                INSERT INTO Catalogo.Denominacion (TipoPieza,Valor,Descripcion,Estado,FechaRegistro)
                VALUES ('Billete',20,'LAB 20','A',GETDATE()),('Billete',10,'LAB 10','A',GETDATE());
                INSERT INTO Contabilidad.FechaContable (Fecha,NumeroDiaSemana,NombreDiaSemana,EsFeriado,FechaRegistro,HoraCorte)
                VALUES ('20261116',1,'Lunes',0,GETDATE(),'19:00');
                INSERT INTO Contabilidad.PeriodoContable (Anio,Mes,Estado) VALUES (2026,11,'ABIERTO');
                INSERT INTO Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion,EsManual,Estado)
                VALUES ('LAB_BOV','LAB','Datos ficticios',0,'A');
                INSERT INTO Contabilidad.CuentasContables (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable,EsCuentaValuacion)
                VALUES ('11010505','LAB efectivo','DEUDORA',400,1,GETDATE(),1,0),
                       ('11011005','LAB contraparte','DEUDORA',0,1,GETDATE(),1,0),
                       ('110105','LAB superior efectivo','DEUDORA',400,1,GETDATE(),0,0),
                       ('110110','LAB superior contraparte','DEUDORA',0,1,GETDATE(),0,0);
                UPDATE Contabilidad.CuentasContables SET IdCuentaSuperior=IdCuentaContable+2
                WHERE IdCuentaContable IN (1,2);
                INSERT INTO Boveda.Boveda (CodigoBoveda,TipoBoveda,IdAgencia,LimiteMaximo,LimiteMinimo,SaldoActual)
                VALUES ('LAB1','General','001',1000,0,200),('LAB2','General','002',1000,0,200);
                INSERT INTO Boveda.BovedaDenominacion (IdBoveda,IdDenominacion,CantidadActual) VALUES (1,1,10),(2,1,10);
                INSERT INTO Contabilidad.PlantillaBoveda (IdAgencia,TipoMovimiento,Naturaleza,IdCuentaDebito,IdCuentaCredito,IdTipoAsiento)
                SELECT a.IdAgencia,t.tipo,t.naturaleza,
                       CASE WHEN t.naturaleza='I' THEN 1 ELSE 2 END,
                       CASE WHEN t.naturaleza='I' THEN 2 ELSE 1 END,1
                FROM Organizacion.Agencia a
                CROSS JOIN (VALUES ('ProvisionExterna','I'),('EnvioExcedente','E'),('Traslado','E'),('Traslado','I'),('AjusteFaltante','E'),('AjusteSobrante','I')) t(tipo,naturaleza);
            """)
            )
        yield engine
    finally:
        lab.borrar()


def test_ciclo_boveda_conserva_referencias_y_audita(motor):
    migracion = Path(__file__).resolve().parents[2] / "migrations" / "cooperativa"
    subir = (migracion / "202612031110_bovedas_ciclo_vida.up.sql").read_text(
        encoding="utf-8"
    )
    actor = Actor("user_qa", "org_qa", "Operador QA", 7, ("ADMIN",), frozenset(), ())
    contexto = ContextoAuditoria(correlacion="boveda-ciclo-qa")
    with motor.begin() as conn:
        conn.exec_driver_sql("""
            DECLARE @base sysname=DB_NAME();
            EXEC sys.sp_set_session_context N'migration_database', @base;
            EXEC(N'CREATE SCHEMA Caja');
            CREATE TABLE Caja.JornadasCaja (IdJornadaCaja int PRIMARY KEY, Estado varchar(20));
            CREATE TABLE Caja.SolicitudDotacion (IdJornada int, IdBoveda int, Estado varchar(20));
        """)
        conn.exec_driver_sql(subir)
        conn.exec_driver_sql(subir)
        conn.exec_driver_sql("""
            INSERT Boveda.Boveda (CodigoBoveda, TipoBoveda, IdAgencia, IdBovedaSuperior, LimiteMaximo, LimiteMinimo, SaldoActual)
            VALUES ('MAY-002','Mayor','002',1,1000,0,0);
            INSERT Boveda.BovedaDenominacion (IdBoveda,IdDenominacion,CantidadActual) VALUES (3,1,0);
            INSERT Caja.JornadasCaja VALUES (1,'ABIERTA');
            INSERT Caja.SolicitudDotacion VALUES (1,3,'CONFIRMADA');
        """)
    with motor.connect() as conn:
        with pytest.raises(HTTPException) as rechazada:
            bovedas_agencia.cambiar_estado(
                conn, "002", 3, BovedaEstadoUpdate(estado="I"), actor, contexto
            )
        assert (
            cast(dict[str, Any], rechazada.value.detail)["code"]
            == "BOVEDA_CON_OPERACION"
        )
    with motor.begin() as conn:
        conn.exec_driver_sql("UPDATE Caja.JornadasCaja SET Estado='CERRADA'")
    with motor.connect() as conn:
        inactiva = bovedas_agencia.cambiar_estado(
            conn, "002", 3, BovedaEstadoUpdate(estado="I"), actor, contexto
        )
        assert inactiva.estado == "I"
        with pytest.raises(HTTPException) as rechazada:
            bovedas_agencia.cambiar_estado(
                conn, "002", 3, BovedaEstadoUpdate(estado="E"), actor, contexto
            )
        assert cast(dict[str, Any], rechazada.value.detail)["code"] == "AGENCIA_ACTIVA"
    with motor.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE Organizacion.Agencia SET Estado='I' WHERE IdAgencia='002'"
        )
    with motor.connect() as conn:
        for _ in range(2):
            eliminada = bovedas_agencia.cambiar_estado(
                conn, "002", 3, BovedaEstadoUpdate(estado="E"), actor, contexto
            )
            assert eliminada.estado == "E"
        assert [
            fila["id_boveda"] for fila in boveda_repo.listar_bovedas(conn, "002", None)
        ] == [2]
        fila = boveda_repo.obtener_boveda(conn, 3)
        assert fila and fila["estado"] == "E"
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM Boveda.BovedaDenominacion WHERE IdBoveda=3"
            ).scalar_one()
            == 1
        )
        eventos = [
            json.loads(evento)
            for evento in conn.exec_driver_sql(
                "SELECT Contenido FROM Auditoria.EventoPendiente WHERE CodigoEvento='ORG_BOVEDA_EDITADA'"
            ).scalars()
        ]
        assert sorted(evento["cambios"]["despues"]["estado"] for evento in eventos) == [
            "E",
            "I",
        ]
        assert all(evento["correlacion"] == "boveda-ciclo-qa" for evento in eventos)


def movimiento(tipo="ProvisionExterna", cantidad=2, **extra):
    return SolicitudMovimientoRequest.model_validate(
        {
            "tipoMovimiento": tipo,
            "desglose": [{"idDenominacion": 1, "cantidad": cantidad}],
            **extra,
        }
    )


def saldos_contables(conn):
    return dict(
        conn.execute(
            text("SELECT CodigoCuenta, Saldo FROM Contabilidad.CuentasContables")
        ).all()
    )


def configurar_remesas(motor):
    with motor.begin() as conn:
        conn.exec_driver_sql("""
            INSERT Contabilidad.PlantillaBoveda
                (IdAgencia,TipoMovimiento,Naturaleza,IdCuentaDebito,IdCuentaCredito,IdTipoAsiento)
            SELECT a.IdAgencia, t.tipo, t.naturaleza, t.debito, t.credito, 1
            FROM Organizacion.Agencia a CROSS JOIN (VALUES
                ('DespachoExcedente','E',2,1),('CierreExcedente','I',1,2),
                ('RetornoRemesa','I',1,2),('FaltanteTransito','E',1,2),
                ('SobranteTransito','I',2,1)
            ) t(tipo,naturaleza,debito,credito)
        """)


def test_sql_catalogo_contable_vigencia_alcance_y_origen(motor):
    with motor.begin() as conn:
        migracion = (
            Path(__file__).resolve().parents[2]
            / "migrations/cooperativa/202611251500_asientos_plantilla_uso.up.sql"
        )
        for _ in range(2):
            conn.exec_driver_sql(migracion.read_text(encoding="utf-8"))
        assert (
            conn.scalar(
                text("""
            SELECT COUNT(*) FROM sys.indexes
            WHERE object_id=OBJECT_ID('Contabilidad.AsientoContable')
              AND name='IX_AsientoContable_PlantillaAplicada'
        """)
            )
            == 1
        )
        conn.execute(
            text("""
            ALTER TABLE Contabilidad.ConceptoContable ADD CodigoConcepto varchar(30) NULL;
            INSERT Contabilidad.ConceptoContable (IdConceptoContable) VALUES (1);
            INSERT Contabilidad.PlantillaAsiento
                (CodigoPlantilla, IdConceptoContable, Origen, IdTipoAsiento, Nombre,
                 Estado, Version, VigenciaDesde)
            VALUES ('DOT_CAJA',1,'CAJA',1,'Dotación v1',1,1,'20261101'),
                   ('DOT_CAJA',1,'CAJA',1,'Dotación v2',1,2,'20261116');
        """)
        )
        reglas = listar_reglas(conn, "001", datetime(2026, 11, 16).date())["reglas"]
        versiones = [r for r in reglas if r["versionada"]]
        assert [r["vigente"] for r in versiones] == [True, False]
        assert versiones[0]["Origen"] == "CAJA"
        assert (versiones[0]["desde"], versiones[0]["hacia"]) == ("BOVEDA", "CAJA")
        assert versiones[0]["Usada"] is False
        boveda = [r for r in reglas if not r["versionada"]]
        assert len(boveda) == 6
        assert {r["IdAgencia"] for r in boveda} == {"001"}
        assert all(r["vigente"] is None and r["Version"] is None for r in boveda)
        traslado = next(r for r in boveda if r["idRegla"] == "boveda:001:Traslado:E")
        assert traslado["hacia"] == "EFECTIVO_EN_TRANSITO"


def test_sql_alta_primera_version_solo_como_borrador(motor):
    with motor.begin() as conn:
        conn.execute(
            text("""
            ALTER TABLE Contabilidad.ConceptoContable ADD Estado varchar(10) NULL, CodigoConcepto varchar(50) NULL;
            INSERT Contabilidad.ConceptoContable (IdConceptoContable) VALUES (1);
        """)
        )
        conn.execute(text("UPDATE Contabilidad.ConceptoContable SET Estado='Activo'"))
    with motor.connect() as conn:
        creada = crear(
            conn,
            1,
            Version(
                codigoPlantilla="DEV_ATM",
                idConceptoContable=1,
                nombre="Devolución ATM",
                vigenciaDesde=datetime(2026, 11, 17).date(),
                lineas=[
                    Linea(lado="DEBITO", origen="FIJA", base="PRINCIPAL", cuenta=1),
                    Linea(lado="CREDITO", origen="FIJA", base="PRINCIPAL", cuenta=2),
                ],
            ),
            7,
        )
        fila = conn.execute(
            text("""
            SELECT Version, Estado, Origen, CreadoPor FROM Contabilidad.PlantillaAsiento
            WHERE IdPlantillaAsiento=:id
        """),
            {"id": creada["idPlantillaAsiento"]},
        ).one()
        assert tuple(fila) == (1, False, "ATM", 7)


def test_sql_preparacion_contable_repetible_y_sin_activar(motor):
    with motor.begin() as conn:
        conn.exec_driver_sql(
            "ALTER TABLE Contabilidad.ConceptoContable ADD Estado varchar(10) NULL"
        )
        conn.exec_driver_sql("""
            INSERT Contabilidad.ConceptoContable (IdConceptoContable, Estado) VALUES (1, 'Activo');
            CREATE TABLE Contabilidad.RolCuentaProducto (CodigoRol varchar(30) PRIMARY KEY, Estado char(1));
            INSERT Contabilidad.RolCuentaProducto VALUES ('CAPITAL', 'A');
            INSERT Contabilidad.CuentasContables
                (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable)
            VALUES ('11010510','Ventanilla ficticia','DEUDORA',0,1,GETDATE(),1),
                   ('19902505','Faltante ficticio','DEUDORA',0,1,GETDATE(),1);
        """)
        script = (
            Path(__file__).resolve().parents[2]
            / "scripts/sql/preparar_cobertura_e403.sql"
        ).read_text(encoding="utf-8")
        script = script.replace(
            "@VigenciaDesde date = NULL", "@VigenciaDesde date = '20261117'"
        )
        script = script.replace(
            "@Catalogo nvarchar(max) = N'[]'",
            """@Catalogo nvarchar(max) = N'[{"codigo":"CUENTAS_TRANSFERENCIA_INTERNA","idTipo":1,"idConcepto":1},
                {"codigo":"BOV_001_AJUSTEFALTANTE_E","idTipo":1,"idConcepto":1}]'""",
        )
        with closing(conn.connection.cursor()) as cursor:
            resultados = []
            for _ in range(2):
                cursor.execute(script)
                cursor.fetchall()
                assert cursor.nextset()
                familias = {fila.Codigo: fila for fila in cursor.fetchall()}
                assert cursor.nextset()
                boveda = {
                    (fila.IdAgencia, fila.Tipo, fila.Naturaleza): fila
                    for fila in cursor.fetchall()
                }
                assert not cursor.nextset()
                resultados.append((familias, boveda))
        assert resultados[0] == resultados[1]
        familias, boveda = resultados[0]
        plantilla = json.loads(familias["CUENTAS_TRANSFERENCIA_INTERNA"].BorradorE403)
        assert [l["origen"] for l in plantilla["lineas"]] == [
            "PRODUCTO",
            "CONTRAPRODUCTO",
        ]
        assert familias["CAJA_SOBRANTE"].Estado == "CUENTA_HOJA_REQUERIDA"
        borrador_bov = json.loads(
            boveda["001", "AjusteFaltante", "E"].BorradorVinculoVersionado
        )
        assert borrador_bov["agencia"] == "001"
        assert borrador_bov["lineas"][1] == {
            "lado": "CREDITO",
            "cuenta": 1,
            "origen": "FIJA",
            "base": "DIFERENCIA",
        }
        assert (
            boveda["001", "ProvisionExterna", "I"].Estado
            == "CONTRAPARTIDA_EXTERNA_REQUERIDA"
        )
        assert (
            conn.scalar(text("SELECT COUNT(*) FROM Contabilidad.PlantillaAsiento")) == 0
        )


def test_sql_boveda_no_contabiliza_en_feriado_con_periodo_abierto(motor):
    with motor.begin() as conn:
        id_fecha = conn.scalar(
            text("""
            UPDATE Contabilidad.FechaContable SET EsFeriado=1
            OUTPUT inserted.IdFechaContable WHERE Fecha='20261116'
        """)
        )
        with pytest.raises(HTTPException) as error:
            service.contabilidad.contabilizar_boveda(
                conn,
                agencia="001",
                tipo="ProvisionExterna",
                naturaleza="I",
                monto=Decimal(20),
                fecha_contable=id_fecha,
                actor=9,
                movimiento=1,
                ahora=datetime(2026, 11, 16, 10),
            )
        assert error.value.status_code == 409
        assert isinstance(error.value.detail, dict)
        assert error.value.detail.get("code") == "PERIODO_CONTABLE_NO_ABIERTO"
        assert (
            conn.scalar(text("SELECT COUNT(*) FROM Contabilidad.AsientoContable")) == 0
        )


def test_sql_caja_y_boveda_comparten_auxiliar_y_superiores(motor):
    ahora = datetime(2026, 11, 16, 10)
    with motor.begin() as conn:
        conn.execute(
            text("""
            INSERT Contabilidad.ConceptoContable (IdConceptoContable) VALUES (1);
            INSERT Contabilidad.PlantillaAsiento
                (CodigoPlantilla, IdConceptoContable, Origen, IdTipoAsiento, Nombre, Estado)
            VALUES ('DOT_CAJA', 1, 'CAJA', 1, 'Dotación ficticia', 1);
            INSERT Contabilidad.PlantillaAsientoDetalle
                (IdPlantillaAsiento, Orden, IdCuentaContable, TipoMovimiento, ComponenteImporte)
            SELECT IdPlantillaAsiento, v.Orden, v.Cuenta, v.Lado, 'PRINCIPAL'
            FROM Contabilidad.PlantillaAsiento
            CROSS JOIN (VALUES (1, 2, 'DEBITO'), (2, 1, 'CREDITO')) AS v(Orden, Cuenta, Lado)
            WHERE CodigoPlantilla = 'DOT_CAJA';
        """)
        )

    for intento in range(10):
        with motor.connect() as conn:
            solicitud = solicitudes.crear(
                conn, OPERADOR, 7, 1, movimiento(), "local", None
            )
        barrera = Barrier(2)
        operacion = caja.OperacionContable(
            codigo_plantilla="DOT_CAJA",
            clave_evento=f"DOTACION_CAJA:LAB:{intento}",
            id_agencia="001" if intento % 2 == 0 else "002",
            id_fecha_contable=1,
            id_usuario=7,
            fecha_hora=ahora,
            importes={"PRINCIPAL": Decimal(10)},
        )

        def aprobar_boveda(barrera, id_solicitud):
            with motor.connect() as conn:
                solicitudes.aprobar(conn, APROBADOR, 9, id_solicitud, "local")
                barrera.wait(timeout=10)
                return solicitudes.recibir(
                    conn,
                    replace(OPERADOR, id_interno=10),
                    10,
                    id_solicitud,
                    RecepcionRequest.model_validate(
                        {
                            "desglose": [{"idDenominacion": 1, "cantidad": 2}],
                            "numeroGuia": "LAB-GUIA",
                            "precinto": "LAB-PRECINTO",
                        }
                    ),
                    "local",
                )

        def contabilizar_caja(barrera, operacion):
            with motor.begin() as conn:
                barrera.wait(timeout=10)
                return caja.generar_asiento(conn, operacion)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futura_boveda = pool.submit(
                aprobar_boveda, barrera, solicitud.id_solicitud_movimiento
            )
            futura_caja = pool.submit(contabilizar_caja, barrera, operacion)
            boveda = futura_boveda.result(timeout=30)
            asiento_caja = futura_caja.result(timeout=30)
        assert boveda.id_asiento_confirmacion != asiento_caja

        with motor.connect() as conn:
            assert (
                solicitudes.aprobar(
                    conn, APROBADOR, 9, solicitud.id_solicitud_movimiento, "local"
                )
                == boveda
            )
            with conn.begin():
                assert caja.generar_asiento(conn, operacion) == asiento_caja
                delta = 30 * (intento + 1)
                assert saldos_contables(conn) == {
                    "11010505": 400 + delta,
                    "110105": 400 + delta,
                    "11011005": -delta,
                    "110110": -delta,
                }
                assert conn.execute(
                    text("""
                    SELECT COUNT(*) FROM Contabilidad.AsientoContable
                    WHERE Estado = 'CONTABILIZADO' AND TotalDebito = TotalCredito
                """)
                ).scalar_one() == 2 * (intento + 1)


def test_sql_version_aplicada_y_reverso_unico(motor):
    with motor.begin() as conn:
        conn.exec_driver_sql("""
            INSERT Contabilidad.ConceptoContable (IdConceptoContable) VALUES (1);
            INSERT Contabilidad.PlantillaAsiento
                (CodigoPlantilla, IdConceptoContable, Origen, IdTipoAsiento, Nombre, Estado, VigenciaDesde)
            VALUES ('DOT_CAJA',1,'CAJA',1,'Dotación de ensayo',1,'20261101');
            INSERT Contabilidad.PlantillaAsientoDetalle
                (IdPlantillaAsiento, Orden, IdCuentaContable, TipoMovimiento, ComponenteImporte)
            SELECT IdPlantillaAsiento, v.Orden, v.Cuenta, v.Lado, 'PRINCIPAL'
            FROM Contabilidad.PlantillaAsiento
            CROSS JOIN (VALUES (1, 2, 'DEBITO'), (2, 1, 'CREDITO')) v(Orden, Cuenta, Lado);
        """)
        operacion = caja.OperacionContable(
            codigo_plantilla="DOT_CAJA",
            clave_evento="DOTACION_CAJA:LAB:REVERSO",
            id_agencia="001",
            id_fecha_contable=1,
            id_usuario=7,
            fecha_hora=datetime(2026, 11, 16, 10),
            importes={"PRINCIPAL": Decimal(10)},
        )
        asiento = caja.generar_asiento(conn, operacion)
        assert (
            conn.scalar(
                text("""
            SELECT p.Version FROM Contabilidad.AsientoContable a
            JOIN Contabilidad.PlantillaAsiento p ON p.IdPlantillaAsiento = a.IdPlantillaAsiento
            WHERE a.IdAsientoContable = :id
        """),
                {"id": asiento},
            )
            == 1
        )
        espejo = reversar(conn, asiento, "Reverso de ensayo", actor=9)
        original = contabilidad.movimientos_asiento(conn, asiento)
        reversado = contabilidad.movimientos_asiento(conn, espejo)
        for linea, contra in zip(original, reversado, strict=True):
            assert linea["id_cuenta_contable"] == contra["id_cuenta_contable"]
            assert linea["monto"] == contra["monto"]
            assert linea["tipo_movimiento"] != contra["tipo_movimiento"]
    with motor.begin() as conn:
        with pytest.raises(HTTPException) as error:
            reversar(conn, asiento, "Reintento de ensayo", actor=9)
        assert error.value.status_code == 409
        assert (
            cast(dict[str, Any], error.value.detail)["code"] == "ASIENTO_YA_REVERSADO"
        )
        eventos = (
            conn.execute(
                text("""
                SELECT CONVERT(int, JSON_VALUE(Contenido, '$.idObjetivo'))
                FROM Auditoria.EventoPendiente
                WHERE CodigoEvento = 'CON_ASIENTO_AUTOMATICO'
            """)
            )
            .scalars()
            .all()
        )
        assert sorted(eventos) == sorted([asiento, espejo])


def proyectar_custodios_para_conciliacion(conn):
    conn.exec_driver_sql("CREATE SCHEMA Caja")
    conn.exec_driver_sql("CREATE SCHEMA ATM")
    conn.exec_driver_sql("""
        CREATE TABLE Caja.JornadasCaja (IdJornadaCaja int, DineroInicial decimal(18,2), Estado varchar(20));
        CREATE TABLE Caja.DotacionesCaja (IdJornadaCaja int, Monto decimal(18,2), Estado varchar(20), TipoDotacion varchar(20));
        CREATE TABLE Caja.MovimientosCaja (IdJornadaCaja int, IdTipoMovimiento int, Monto decimal(18,2));
        CREATE TABLE Caja.TipoMovimientoCaja (IdTipoMovimientoCaja int, Naturaleza char(1));
        CREATE TABLE Caja.DevolucionesCaja (IdJornadaCaja int, Monto decimal(18,2), Estado varchar(20));
        CREATE TABLE ATM.Gaveta (IdDenominacion int, CantidadActual int);
    """)


def test_sql_e201_concilia_dotacion_de_500_por_custodio(motor):
    ahora = datetime(2026, 11, 16, 10)
    with motor.begin() as conn:
        proyectar_custodios_para_conciliacion(conn)
        conn.exec_driver_sql("""
            UPDATE Boveda.Boveda SET SaldoActual=500 WHERE IdBoveda=1;
            UPDATE Boveda.BovedaDenominacion SET CantidadActual=25 WHERE IdBoveda=1;
            INSERT Caja.JornadasCaja VALUES (1,100,'ABIERTA');
            INSERT ATM.Gaveta VALUES (1,1);
            UPDATE Contabilidad.CuentasContables SET Saldo=700 WHERE CodigoCuenta='11010505';
            UPDATE Contabilidad.CuentasContables SET Saldo=820 WHERE CodigoCuenta='110105';
            INSERT Contabilidad.CuentasContables
                (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable,IdCuentaSuperior)
            VALUES ('11010510','Ventanillas','DEUDORA',100,1,GETDATE(),1,3),
                   ('11010515','ATM','DEUDORA',20,1,GETDATE(),1,3);
            INSERT Contabilidad.ConceptoContable VALUES (1);
            INSERT Contabilidad.PlantillaAsiento
                (CodigoPlantilla,IdConceptoContable,Origen,IdTipoAsiento,Nombre,Estado)
            VALUES ('DOT_CAJA',1,'CAJA',1,'Dotación ficticia',1);
            INSERT Contabilidad.PlantillaAsientoDetalle
                (IdPlantillaAsiento,Orden,IdCuentaContable,TipoMovimiento,ComponenteImporte)
            SELECT p.IdPlantillaAsiento, v.Orden, c.IdCuentaContable, v.Lado,'PRINCIPAL'
            FROM Contabilidad.PlantillaAsiento p
            CROSS JOIN (VALUES (1,'11010510','DEBITO'),(2,'11010505','CREDITO')) v(Orden,Codigo,Lado)
            JOIN Contabilidad.CuentasContables c ON c.CodigoCuenta=v.Codigo
            WHERE p.CodigoPlantilla='DOT_CAJA';
        """)
        apertura = contabilidad.crear_asiento_boveda(
            conn,
            {
                "fecha": ahora.date(),
                "ahora": ahora,
                "agencia": "001",
                "tipo_asiento": 1,
                "actor": 7,
                "fecha_contable": 1,
                "concepto": "Apertura de la proyección local",
            },
        )
        for cuenta, lado, monto in (
            (1, "DEBITO", 700),
            (5, "DEBITO", 100),
            (6, "DEBITO", 20),
            (2, "CREDITO", 820),
        ):
            contabilidad.linea_boveda(
                conn, apertura, cuenta, "001", Decimal(monto), lado, ahora
            )
        conn.execute(
            text("EXEC Contabilidad.usp_ContabilizarAsiento @IdAsientoContable=:id"),
            {"id": apertura},
        )
        ruta = (
            Path(__file__).resolve().parents[2]
            / "migrations/20261118_bov04_conciliacion_efectivo.sql"
        )
        conn.exec_driver_sql(ruta.read_text(encoding="utf-8"))
        vista = text("SELECT * FROM Contabilidad.vw_ConciliacionEfectivo")
        assert conn.execute(vista).one() == (820, 700, 100, 20, 820, 0)

        # Proyección de las escrituras físicas de CAJ-07, con mayor y vista reales.
        conn.exec_driver_sql("""
            UPDATE Boveda.Boveda SET SaldoActual=SaldoActual-500 WHERE IdBoveda=1;
            UPDATE Boveda.BovedaDenominacion SET CantidadActual=CantidadActual-25 WHERE IdBoveda=1;
            INSERT Caja.DotacionesCaja VALUES (1,500,'ACTIVA','ADICIONAL');
        """)
        asiento = caja.generar_asiento(
            conn,
            caja.OperacionContable(
                "DOT_CAJA",
                "E201:DOTACION:500",
                "001",
                1,
                7,
                ahora,
                {"PRINCIPAL": Decimal(500)},
            ),
        )
        assert [
            (m["codigo_cuenta"], m["tipo_movimiento"], m["monto"])
            for m in contabilidad.movimientos_asiento(conn, asiento)
        ] == [("11010510", "DEBITO", 500), ("11010505", "CREDITO", 500)]
        assert conn.execute(vista).one() == (820, 200, 600, 20, 820, 0)
        saldos = saldos_contables(conn)
        assert [saldos[c] for c in ("11010505", "11010510", "11010515", "110105")] == [
            200,
            600,
            20,
            820,
        ]


def test_sql_conciliacion_compara_definiciones_antes_del_reemplazo(motor):
    ruta = Path(__file__).resolve().parents[2] / "migrations"
    propuesta = (ruta / "20261118_bov04_conciliacion_efectivo.sql").read_text(
        encoding="utf-8"
    )
    vista = "Contabilidad.vw_ConciliacionEfectivo"
    candidata = "Contabilidad.vw_ConciliacionEfectivo_Candidata"
    anterior = propuesta.replace(
        "cc.CodigoCuenta IN ('110105', '11010505', '11010510', '11010515')",
        "cc.CodigoCuenta = '110105'",
    )
    ahora = datetime(2026, 11, 16, 10)
    with motor.begin() as conn:
        proyectar_custodios_para_conciliacion(conn)
        conn.exec_driver_sql("""
            INSERT Caja.JornadasCaja VALUES (1,20,'ABIERTA'), (2,100,'CERRADA');
            INSERT Caja.DotacionesCaja VALUES (1,20,'ACTIVA','INICIAL'),
                (1,7,'ACTIVA','ADICIONAL'), (1,100,'ANULADA','ADICIONAL');
            INSERT Caja.TipoMovimientoCaja VALUES (1,'I'),(2,'E');
            INSERT Caja.MovimientosCaja VALUES (1,1,8),(1,2,2),(2,1,100);
            INSERT Caja.DevolucionesCaja VALUES (1,4,'ACTIVA'),(1,100,'ANULADA');
            INSERT ATM.Gaveta VALUES (1,1);
            INSERT Contabilidad.CuentasContables
                (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable,IdCuentaSuperior)
            VALUES ('11010510','Caja de prueba','DEUDORA',29,1,GETDATE(),1,3),
                   ('11010515','ATM de prueba','DEUDORA',20,1,GETDATE(),1,3);
        """)
        conn.exec_driver_sql(anterior)
        conn.exec_driver_sql(propuesta.replace(vista, candidata, 1))

        def registrar_lineas(lineas, estado="CONTABILIZADO"):
            asiento = contabilidad.crear_asiento_boveda(
                conn,
                {
                    "fecha": ahora.date(),
                    "ahora": ahora,
                    "tipo_asiento": 1,
                    "actor": 7,
                    "agencia": "001",
                    "fecha_contable": 1,
                    "concepto": "LAB",
                },
            )
            for cuenta, lado, monto in lineas:
                contabilidad.linea_boveda(
                    conn, asiento, cuenta, "001", Decimal(monto), lado, ahora
                )
            if estado != "BORRADOR":
                conn.execute(
                    text("""
                    UPDATE Contabilidad.AsientoContable SET Estado = :estado
                    WHERE IdAsientoContable = :asiento
                """),
                    {"estado": estado, "asiento": asiento},
                )

        registrar_lineas([(3, "DEBITO", 449), (2, "CREDITO", 449)])
        assert conn.exec_driver_sql(f"SELECT * FROM {vista}").one() == (
            449,
            400,
            29,
            20,
            449,
            0,
        )
        assert conn.exec_driver_sql(f"SELECT * FROM {candidata}").one() == (
            449,
            400,
            29,
            20,
            449,
            0,
        )

        registrar_lineas(
            [
                (3, "CREDITO", 449),
                (1, "DEBITO", 400),
                (5, "DEBITO", 29),
                (6, "DEBITO", 20),
            ]
        )
        registrar_lineas([(5, "DEBITO", 5), (2, "CREDITO", 5)], "REVERSADO")
        registrar_lineas([(5, "CREDITO", 5), (2, "DEBITO", 5)])
        registrar_lineas([(6, "DEBITO", 100), (2, "CREDITO", 100)], "BORRADOR")
        registrar_lineas([(3, "DEBITO", 3), (2, "CREDITO", 3)])

        assert conn.exec_driver_sql(f"SELECT * FROM {vista}").one() == (
            3,
            400,
            29,
            20,
            449,
            -446,
        )
        esperado = (452, 400, 29, 20, 449, 3)
        assert conn.exec_driver_sql(f"SELECT * FROM {candidata}").one() == esperado
        columnas = text("""
            SELECT name, system_type_id, max_length, precision, scale, is_nullable
            FROM sys.columns WHERE object_id = OBJECT_ID(:vista) ORDER BY column_id
        """)
        contrato = conn.execute(columnas, {"vista": vista}).all()
        assert [c.name for c in contrato] == [
            "Contable",
            "Bovedas",
            "CajasAbiertas",
            "Gavetas",
            "Fisico",
            "Diferencia",
        ]
        assert conn.execute(columnas, {"vista": candidata}).all() == contrato
        saldos = saldos_contables(conn)
        mayor = [
            conn.exec_driver_sql(
                f"SELECT * FROM Contabilidad.{tabla} ORDER BY {clave}"
            ).all()
            for tabla, clave in (
                ("AsientoContable", "IdAsientoContable"),
                ("MovimientosContables", "IdMovimientoContable"),
            )
        ]
        conn.exec_driver_sql(propuesta)
        assert conn.exec_driver_sql(f"SELECT * FROM {vista}").one() == esperado
        assert saldos_contables(conn) == saldos
        assert (
            conn.exec_driver_sql(
                "SELECT * FROM Contabilidad.AsientoContable ORDER BY IdAsientoContable"
            ).all()
            == mayor[0]
        )
        assert (
            conn.exec_driver_sql(
                "SELECT * FROM Contabilidad.MovimientosContables ORDER BY IdMovimientoContable"
            ).all()
            == mayor[1]
        )


def test_sql_historial_arqueos_filtros_paginacion_y_legado(motor):
    from datetime import date

    datos = ArqueoBovedaRequest.model_validate(
        {
            "tipoArqueo": "Programado",
            "desglose": [{"idDenominacion": 1, "cantidad": 10}],
        }
    )
    with motor.connect() as conn:
        for _ in range(3):
            service.registrar_arqueo(conn, OPERADOR, 7, 1, datos, "local")
        pagina = service.listar_arqueos(
            conn,
            OPERADOR,
            1,
            date(2026, 11, 16),
            date(2026, 11, 16),
            None,
            "Programado",
            1,
            2,
        )
        assert pagina.total == 3
        assert [a.id_arqueo_boveda for a in pagina.items] == [3, 2]
        fuera = service.listar_arqueos(conn, OPERADOR, 1, None, None, None, None, 4, 2)
        assert fuera.total == 3 and fuera.items == []
        cerrados = service.listar_arqueos(
            conn, OPERADOR, 1, None, None, "CUADRADO", None, 1, 20
        )
        assert cerrados.total == 3 and cerrados.items[0].id_usuario_arqueador == 7
        assert (
            service.listar_arqueos(
                conn, OPERADOR, 1, date(2026, 11, 17), None, None, None, 1, 20
            ).total
            == 0
        )
        with conn.begin():
            conn.execute(
                text("""
                INSERT Boveda.ArqueoBoveda
                    (IdBoveda,FechaHoraArqueo,TipoArqueo,IdUsuarioArqueador,IdUsuarioTestigo,Estado)
                VALUES (1,'20261116 11:00','Programado',7,9,'REGISTRADO')
            """)
            )
        historicos = service.listar_arqueos(
            conn, OPERADOR, 1, None, None, None, None, 1, 20
        )
        assert historicos.items[0].saldo_teorico is None
        assert historicos.items[0].diferencia is None


def ejecutar_movimiento(conn, usuario, actor, id_boveda, datos, ip, clave=None):
    solicitud = solicitudes.crear(conn, usuario, actor, id_boveda, datos, ip, clave)
    id_solicitud = solicitud.id_solicitud_movimiento
    if solicitud.estado == "PENDIENTE":
        solicitud = solicitudes.aprobar(conn, APROBADOR, 9, id_solicitud, ip)
    documentos = {"numeroGuia": "LAB-GUIA", "precinto": "LAB-PRECINTO"}
    recepcion = RecepcionRequest.model_validate(
        {
            "desglose": datos.model_dump(by_alias=True)["desglose"],
            **documentos,
        }
    )
    if datos.tipo_movimiento != "ProvisionExterna" and solicitud.estado == "APROBADO":
        solicitud = solicitudes.despachar(
            conn,
            APROBADOR,
            9,
            id_solicitud,
            DespachoRequest.model_validate(documentos),
            ip,
        )
    if datos.tipo_movimiento == "ProvisionExterna" and solicitud.estado == "APROBADO":
        receptor = replace(usuario, id_interno=10)
        solicitud = solicitudes.recibir(conn, receptor, 10, id_solicitud, recepcion, ip)
    if datos.tipo_movimiento == "Traslado" and solicitud.estado == "DESPACHADO":
        solicitud = solicitudes.recibir(conn, RECEPTOR, 10, id_solicitud, recepcion, ip)
    if datos.tipo_movimiento == "EnvioExcedente" and solicitud.estado == "DESPACHADO":
        solicitud = solicitudes.cerrar_excedente(
            conn,
            APROBADOR,
            9,
            id_solicitud,
            CierreRequest.model_validate({"comprobanteBanco": "LAB-COMPROBANTE"}),
            ip,
        )
    with conn.begin():
        return service._movimientos(
            conn,
            [
                boveda_repo.obtener_movimiento(conn, i)
                for i in solicitud.ids_movimientos
            ],
        )


def test_sql_provision_traslado_paginacion_y_reintento(motor):
    configurar_remesas(motor)
    with motor.connect() as conn:
        listado = service.listar_bovedas(conn, OPERADOR, None, None)
        assert len(listado) == 1 and listado[0].total_desglose == 200
        primera = ejecutar_movimiento(
            conn, OPERADOR, 7, 1, movimiento(), "local", "prov-1"
        )
        assert primera[0].saldo_posterior == 240
        assert (
            ejecutar_movimiento(conn, OPERADOR, 7, 1, movimiento(), "local", "prov-1")
            == primera
        )
        asiento_previo = primera[0].id_asiento_contable
        consultar_historico = text("""
            SELECT a.NumeroAsiento, a.Estado, a.TotalDebito, a.TotalCredito,
                   m.IdMovimientoContable, m.IdCuentaContable, m.TipoMovimiento, m.Monto
            FROM Contabilidad.AsientoContable AS a
            JOIN Contabilidad.MovimientosContables AS m
              ON m.IdAsientoContable = a.IdAsientoContable
            WHERE a.IdAsientoContable = :asiento
            ORDER BY m.IdMovimientoContable
        """)
        with conn.begin():
            historico = conn.execute(
                consultar_historico, {"asiento": asiento_previo}
            ).all()
            assert len(historico) == 2
        par = ejecutar_movimiento(
            conn, OPERADOR, 7, 1, movimiento("Traslado", idBovedaContraparte=2), "local"
        )
        assert len(par) == 2
        assert par[0].id_movimiento_relacionado == par[1].id_movimiento
        assert service.obtener_boveda(conn, OPERADOR, 1).saldo_actual == 200
        pagina = service.listar_movimientos(
            conn, OPERADOR, 1, None, None, None, 1, 10, "idMovimiento,asc"
        )
        assert pagina.total == 2 and len(pagina.items[0].desglose) == 1
        assert saldos_contables(conn) == {
            "11010505": 440,
            "110105": 440,
            "11011005": -40,
            "110110": -40,
        }
        assert (
            conn.execute(consultar_historico, {"asiento": asiento_previo}).all()
            == historico
        )
        assert (
            conn.execute(
                text(
                    "SELECT COUNT(*) FROM Contabilidad.AsientoContable WHERE Estado='CONTABILIZADO' AND TotalDebito=TotalCredito"
                )
            ).scalar_one()
            == 3
        )


def test_sql_fallo_contable_revierte_ambas_bovedas(motor):
    configurar_remesas(motor)
    with motor.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM Contabilidad.PlantillaBoveda WHERE IdAgencia='002' AND TipoMovimiento='Traslado'"
            )
        )
    with motor.connect() as conn:
        with pytest.raises(HTTPException) as error:
            ejecutar_movimiento(
                conn,
                OPERADOR,
                7,
                1,
                movimiento("Traslado", idBovedaContraparte=2),
                "local",
            )
        detalle = cast(dict[str, Any], error.value.detail)
        assert isinstance(detalle, dict)
        assert detalle["code"] == "PLANTILLA_BOVEDA_NO_CONFIGURADA"
        assert saldos_contables(conn) == {
            "11010505": 400,
            "110105": 400,
            "11011005": 0,
            "110110": 0,
        }
        assert (
            conn.execute(
                text("SELECT SUM(SaldoActual) FROM Boveda.Boveda")
            ).scalar_one()
            == 400
        )
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Boveda.MovimientoBoveda")
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Contabilidad.AsientoContable")
            ).scalar_one()
            == 0
        )


def test_sql_arqueo_mixto_cierra_al_registrar(motor):
    datos = ArqueoBovedaRequest.model_validate(
        {
            "tipoArqueo": "Sorpresivo",
            "desglose": [
                {"idDenominacion": 1, "cantidad": 9},
                {"idDenominacion": 2, "cantidad": 2},
            ],
        }
    )
    with motor.connect() as conn:
        cerrado = service.registrar_arqueo(conn, OPERADOR, 7, 1, datos, "local")
        assert cerrado.estado == "CUADRADO" and cerrado.diferencia == 0
        assert len(cerrado.ids_movimientos_ajuste) == 2
        assert service.obtener_boveda(conn, OPERADOR, 1).saldo_actual == 200
        with pytest.raises(HTTPException) as error:
            service.aprobar_arqueo(
                conn, APROBADOR, 9, cerrado.id_arqueo_boveda, "local"
            )
        detalle = cast(dict[str, Any], error.value.detail)
        assert isinstance(detalle, dict)
        assert detalle["code"] == "ARQUEO_NO_REGISTRADO"


def test_sql_clave_concurrente_no_duplica_movimientos(motor):
    barrera = Barrier(2)

    def provisionar():
        with motor.connect() as conn:
            barrera.wait(timeout=10)
            return solicitudes.crear(
                conn, OPERADOR, 7, 1, movimiento(), "local", "misma-clave"
            ).id_solicitud_movimiento

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: provisionar(), range(2)))
    assert ids[0] == ids[1]
    with motor.connect() as conn:
        ejecutar_movimiento(conn, OPERADOR, 7, 1, movimiento(), "local", "misma-clave")
        assert service.obtener_boveda(conn, OPERADOR, 1).saldo_actual == 240
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Contabilidad.AsientoContable")
            ).scalar_one()
            == 1
        )


def test_sql_movimiento_posterior_impide_aprobar_conteo_historico(motor):
    with motor.begin() as conn:
        conn.exec_driver_sql("""
            INSERT Boveda.ArqueoBoveda
                (IdBoveda,FechaHoraArqueo,TipoArqueo,IdUsuarioArqueador,IdUsuarioTestigo,
                 Estado,SaldoTeorico,SaldoFisico,IdMovimientoCorte)
            VALUES (1,'20261116 09:50','Programado',7,9,'REGISTRADO',200,180,0);
            INSERT Boveda.ArqueoBovedaDenominacion
                (IdArqueoBoveda,IdDenominacion,Cantidad,CantidadEsperada,ValorUnitario)
            VALUES (1,1,9,10,20);
        """)
    with motor.connect() as conn:
        ejecutar_movimiento(conn, OPERADOR, 7, 1, movimiento(), "local")
        with pytest.raises(HTTPException) as error:
            service.aprobar_arqueo(conn, APROBADOR, 9, 1, "local")
        detalle = cast(dict[str, Any], error.value.detail)
        assert isinstance(detalle, dict)
        assert detalle["code"] == "ARQUEO_DESACTUALIZADO"
        assert (
            conn.execute(text("SELECT Estado FROM Boveda.ArqueoBoveda")).scalar_one()
            == "REGISTRADO"
        )


def test_sql_dos_egresos_concurrentes_no_sobregiran(motor):
    configurar_remesas(motor)
    barrera = Barrier(2)

    def egresar():
        with motor.connect() as conn:
            barrera.wait(timeout=10)
            try:
                ejecutar_movimiento(
                    conn,
                    OPERADOR,
                    7,
                    1,
                    movimiento("EnvioExcedente", cantidad=8),
                    "local",
                )
                return "ok"
            except HTTPException as error:
                detalle = cast(dict[str, Any], error.detail)
                assert isinstance(detalle, dict)
                return detalle["code"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados = list(pool.map(lambda _: egresar(), range(2)))
    assert resultados.count("ok") == 1
    assert set(resultados) - {"ok"} <= {
        "AGENCIA_CON_SOLICITUD_ACTIVA",
        "BOVEDA_SIN_EFECTIVO",
    }
    with motor.connect() as conn:
        assert service.obtener_boveda(conn, OPERADOR, 1).saldo_actual == 40
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Boveda.MovimientoBoveda")
            ).scalar_one()
            == 1
        )


def test_sql_solicitud_pendiente_y_rechazo_no_mueven_efectivo(motor):
    with motor.connect() as conn:
        solicitud = solicitudes.crear(conn, OPERADOR, 7, 1, movimiento(), "local", None)
        assert solicitud.estado == "PENDIENTE"
        assert service.obtener_boveda(conn, OPERADOR, 1).saldo_actual == 200
        resuelta = solicitudes.resolver_sin_ejecucion(
            conn,
            APROBADOR,
            9,
            solicitud.id_solicitud_movimiento,
            "RECHAZADA",
            "No procede",
            "local",
        )
        assert resuelta.estado == "RECHAZADA"
        assert resuelta.id_usuario_resolucion == 9
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Boveda.MovimientoBoveda")
            ).scalar_one()
            == 0
        )


def test_sql_aprobaciones_simultaneas_de_distintos_usuarios(motor):
    with motor.connect() as conn:
        solicitud = solicitudes.crear(conn, OPERADOR, 7, 1, movimiento(), "local", None)
    barrera = Barrier(2)

    def aprobar(actor):
        with motor.connect() as conn:
            barrera.wait(timeout=10)
            try:
                resultado = solicitudes.aprobar(
                    conn,
                    replace(APROBADOR, id_interno=actor),
                    actor,
                    solicitud.id_solicitud_movimiento,
                    "local",
                )
                assert (
                    resultado.id_solicitud_movimiento
                    == solicitud.id_solicitud_movimiento
                )
                return "ok"
            except HTTPException as error:
                return cast(dict[str, Any], error.detail)["code"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados = list(pool.map(aprobar, [9, 10]))
    assert sorted(resultados) == ["ESTADO_SOLICITUD_INVALIDO", "ok"]
    with motor.connect() as conn:
        assert service.obtener_boveda(conn, OPERADOR, 1).saldo_actual == 200
        assert saldos_contables(conn) == {
            "11010505": 400,
            "110105": 400,
            "11011005": 0,
            "110110": 0,
        }
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Boveda.MovimientoBoveda")
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize(
    "tabla,asignacion",
    [
        ("SolicitudMovimientoBoveda", "Monto=999"),
        ("SolicitudMovimientoBovedaDenominacion", "Cantidad=99"),
    ],
)
def test_sql_solicitudes_no_se_editan(motor, tabla, asignacion):
    with motor.connect() as conn:
        solicitud = solicitudes.crear(conn, OPERADOR, 7, 1, movimiento(), "local", None)
    with pytest.raises(DBAPIError), motor.begin() as conn:
        conn.execute(
            text(
                f"UPDATE Boveda.{tabla} SET {asignacion} WHERE IdSolicitudMovimiento=:id"
            ),
            {"id": solicitud.id_solicitud_movimiento},
        )
    with motor.connect() as conn:
        assert (
            solicitudes.obtener(conn, OPERADOR, solicitud.id_solicitud_movimiento).monto
            == 40
        )


def test_sql_traslado_con_trigger_contable_se_ejecuta_una_sola_vez(motor):
    configurar_remesas(motor)
    with motor.begin() as conn:
        conn.execute(
            text("""
            CREATE TRIGGER Contabilidad.trg_AsientoContable_PeriodoLab
            ON Contabilidad.AsientoContable AFTER INSERT AS
            BEGIN
                SET NOCOUNT ON;
                IF EXISTS (
                    SELECT 1 FROM inserted i
                    JOIN Contabilidad.PeriodoContable p
                      ON p.Anio=YEAR(i.FechaAsiento) AND p.Mes=MONTH(i.FechaAsiento)
                    WHERE p.Estado='CERRADO'
                )
                    THROW 56007, N'El periodo del asiento esta cerrado.', 1;
            END;
            """)
        )

    with motor.connect() as conn:
        solicitud = solicitudes.crear(
            conn,
            OPERADOR,
            7,
            1,
            movimiento("Traslado", idBovedaContraparte=2),
            "local",
            None,
        )
        primera = solicitudes.aprobar(
            conn, APROBADOR, 9, solicitud.id_solicitud_movimiento, "local"
        )
        repetida = solicitudes.aprobar(
            conn, APROBADOR, 9, solicitud.id_solicitud_movimiento, "local"
        )
        assert primera == repetida
        assert primera.estado == "APROBADO" and primera.ids_movimientos == []
        assert service.obtener_boveda(conn, OPERADOR, 1).saldo_actual == 200
        despachada = solicitudes.despachar(
            conn,
            APROBADOR,
            9,
            solicitud.id_solicitud_movimiento,
            DespachoRequest(),
            "local",
        )
        assert (
            despachada.estado == "DESPACHADO" and len(despachada.ids_movimientos) == 1
        )
        assert service.obtener_boveda(conn, OPERADOR, 1).saldo_actual == 160
        assert service.obtener_boveda(conn, RECEPTOR, 2).saldo_actual == 200
        recibida = solicitudes.recibir(
            conn,
            RECEPTOR,
            10,
            solicitud.id_solicitud_movimiento,
            RecepcionRequest.model_validate(
                {"desglose": [{"idDenominacion": 1, "cantidad": 2}]}
            ),
            "local",
        )
        assert recibida.estado == "RECIBIDO" and len(recibida.ids_movimientos) == 2
        assert recibida.id_asiento_despacho != recibida.id_asiento_confirmacion
        assert service.obtener_boveda(conn, RECEPTOR, 2).saldo_actual == 240
        assert saldos_contables(conn)["11011005"] == 0
        assert (
            conn.execute(
                text("""
            SELECT COUNT(*) FROM Contabilidad.AsientoContable
            WHERE Estado='CONTABILIZADO' AND TotalDebito=40 AND TotalCredito=40
        """)
            ).scalar_one()
            == 2
        )
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Boveda.MovimientoBoveda")
            ).scalar_one()
            == 2
        )


@pytest.mark.parametrize("devolver", [False, True])
def test_sql_reserva_ambas_agencias_y_liquida_diferencia(motor, devolver):
    configurar_remesas(motor)
    with motor.connect() as conn:
        solicitud = solicitudes.crear(
            conn,
            OPERADOR,
            7,
            1,
            movimiento("Traslado", 6, idBovedaContraparte=2),
            "local",
            None,
        )
        sid = solicitud.id_solicitud_movimiento
        with pytest.raises(HTTPException) as error:
            solicitudes.crear(conn, RECEPTOR, 10, 2, movimiento(), "local", None)
        assert (
            cast(dict[str, Any], error.value.detail)["code"]
            == "AGENCIA_CON_SOLICITUD_ACTIVA"
        )
        aprobada = solicitudes.aprobar(conn, APROBADOR, 9, sid, "local")
        assert aprobada.estado == "APROBADO"
    with pytest.raises(DBAPIError, match="59021"), motor.begin() as conn:
        conn.exec_driver_sql("""
            UPDATE Boveda.BovedaDenominacion SET CantidadActual=5
            WHERE IdBoveda=1 AND IdDenominacion=1;
        """)
    with pytest.raises(DBAPIError, match="59022"), motor.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE Boveda.Boveda SET SaldoActual=900 WHERE IdBoveda=2"
        )
    with motor.connect() as conn:
        solicitudes.despachar(conn, APROBADOR, 9, sid, DespachoRequest(), "local")
        with conn.begin():
            assert saldos_contables(conn)["11011005"] == 120
        recepcion = RecepcionRequest.model_validate(
            {
                "desglose": [{"idDenominacion": 1, "cantidad": 5}],
                "actaNovedad": "LAB-ACTA",
            }
        )
        receptor = replace(OPERADOR, id_interno=10) if devolver else RECEPTOR
        resuelta = solicitudes.recibir(
            conn, receptor, 10, sid, recepcion, "local", devolver=devolver
        )
        assert resuelta.estado == ("DEVUELTO" if devolver else "RECIBIDO")
        assert resuelta.monto_confirmado == 100 and resuelta.diferencia == -20
        assert resuelta.id_asiento_novedad is not None
        assert service.obtener_boveda(conn, OPERADOR, 1).saldo_actual == (
            180 if devolver else 80
        )
        assert service.obtener_boveda(conn, RECEPTOR, 2).saldo_actual == (
            200 if devolver else 300
        )
        with conn.begin():
            assert saldos_contables(conn)["11011005"] == 0
            assert (
                conn.scalar(text("SELECT COUNT(*) FROM Boveda.CupoSolicitudMovimiento"))
                == 0
            )


@pytest.mark.parametrize("ambas", [False, True])
def test_sql_traslado_migracion_sin_mezclar_rutas(motor, ambas):
    configurar_remesas(motor)
    with motor.begin() as conn:
        conn.exec_driver_sql("""
            UPDATE Contabilidad.CuentasContables SET CodigoCuenta='19080505', IdCuentaSuperior=NULL
            WHERE IdCuentaContable=2;
            INSERT Contabilidad.ConceptoContable (IdConceptoContable) VALUES (1);
            INSERT Contabilidad.PlantillaAsiento
                (CodigoPlantilla, IdConceptoContable, Origen, IdTipoAsiento, Nombre, Estado, VigenciaDesde)
            VALUES ('BOV_001_TRASLADO_E',1,'BOVEDA',1,'Salida',1,'20261101');
        """)
        if ambas:
            conn.exec_driver_sql("""
                INSERT Contabilidad.PlantillaAsiento
                    (CodigoPlantilla, IdConceptoContable, Origen, IdTipoAsiento, Nombre, Estado, VigenciaDesde)
                VALUES ('BOV_002_TRASLADO_I',1,'BOVEDA',1,'Ingreso',1,'20261101');
            """)
        conn.exec_driver_sql("""
            INSERT Contabilidad.PlantillaAsientoDetalle
                (IdPlantillaAsiento, Orden, IdCuentaContable, TipoMovimiento, ComponenteImporte)
            SELECT p.IdPlantillaAsiento, v.Orden,
                   CASE WHEN RIGHT(p.CodigoPlantilla,1)=v.Efectivo THEN 1 ELSE 2 END,
                   v.Lado, 'PRINCIPAL'
            FROM Contabilidad.PlantillaAsiento p CROSS JOIN
                (VALUES (1,'DEBITO','I'),(2,'CREDITO','E')) v(Orden,Lado,Efectivo);
        """)
    with motor.connect() as conn:
        movimientos = ejecutar_movimiento(
            conn, OPERADOR, 7, 1, movimiento("Traslado", idBovedaContraparte=2), "local"
        )
        assert len(movimientos) == 2
        assert (
            conn.scalar(text("SELECT COUNT(*) FROM Contabilidad.AsientoContable")) == 2
        )
        assert conn.scalar(
            text("""
            SELECT COUNT(*) FROM Contabilidad.AsientoContable WHERE IdPlantillaAsiento IS NOT NULL
        """)
        ) == (2 if ambas else 0)
        assert saldos_contables(conn)["19080505"] == 0


def test_sql_rep_tdb_exige_ingreso_valido(motor):
    migracion = (
        Path(__file__).resolve().parents[2]
        / "migrations/cooperativa/202611251501_rep_tdb_cuenta_ingreso.up.sql"
    )
    with motor.begin() as conn:
        conn.exec_driver_sql("CREATE SCHEMA Transacciones")
        conn.exec_driver_sql("""
            CREATE TABLE Transacciones.CategoriaServicio (Codigo varchar(20) PRIMARY KEY, IdCuentaContable int NULL);
            CREATE TABLE Transacciones.Comisiones (CodigoComision varchar(20) PRIMARY KEY, Categoria varchar(20), Estado char(1));
            INSERT Transacciones.CategoriaServicio VALUES ('BASICO',NULL);
            INSERT Transacciones.Comisiones VALUES ('REP-TDB','BASICO','I');
        """)
        for _ in range(2):
            conn.exec_driver_sql(migracion.read_text(encoding="utf-8"))
    with pytest.raises(DBAPIError, match="57872"), motor.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE Transacciones.Comisiones SET Estado='A' WHERE CodigoComision='REP-TDB'"
        )
    with motor.begin() as conn:
        assert conn.scalar(text("SELECT Estado FROM Transacciones.Comisiones")) == "I"


def test_sql_registrar_catalogos_reutiliza_tipo_y_es_repetible(motor):
    archivo = (
        Path(__file__).resolve().parents[2] / "scripts/sql/registrar_catalogos_e403.sql"
    )
    with motor.begin() as conn:
        conn.exec_driver_sql(
            "CREATE SEQUENCE Contabilidad.ConceptosLab AS int START WITH 1"
        )
        conn.exec_driver_sql("""
            ALTER TABLE Contabilidad.ConceptoContable
                ADD CodigoConcepto varchar(30), ConceptoDetalle varchar(100), Estado varchar(10);
            ALTER TABLE Contabilidad.ConceptoContable
                ADD DEFAULT (NEXT VALUE FOR Contabilidad.ConceptosLab) FOR IdConceptoContable;
        """)
    salidas = []
    for _ in range(2):
        with motor.connect() as conn:
            salida = conn.exec_driver_sql(
                archivo.read_text(encoding="utf-8")
            ).scalar_one()
            conn.commit()
            salidas.append({fila["codigo"]: fila for fila in json.loads(salida)})
    assert salidas[0] == salidas[1]
    assert salidas[0]["BOV_001_TRASLADO_E"]["idTipo"] == 1
    assert "CAJA_FALTANTE" in salidas[0]
    with motor.connect() as conn:
        assert (
            conn.scalar(text("SELECT COUNT(*) FROM Contabilidad.PlantillaAsiento")) == 0
        )


@pytest.mark.parametrize(
    "codigo, debe, haber",
    [
        ("BOV_001_TRASLADO_E", 2, 1),
        ("BOV_001_FALTANTETRANSITO_E", 5, 2),
        ("BOV_001_SOBRANTETRANSITO_I", 2, 6),
    ],
)
def test_sql_borrador_boveda_exige_otro_aprobador(motor, codigo, debe, haber):
    with motor.begin() as conn:
        conn.exec_driver_sql(
            "ALTER TABLE Contabilidad.ConceptoContable ADD Estado varchar(10) NULL, CodigoConcepto varchar(50) NULL"
        )
        conn.exec_driver_sql("""
            INSERT Contabilidad.ConceptoContable (IdConceptoContable, Estado) VALUES (1, 'Activo');
            UPDATE Contabilidad.CuentasContables SET CodigoCuenta='19080505', IdCuentaSuperior=NULL
            WHERE IdCuentaContable=2;
            INSERT Contabilidad.CuentasContables
                (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable,EsCuentaValuacion)
            VALUES ('19902505','Faltantes','DEUDORA',0,1,GETDATE(),1,0),
                   ('299005','Sobrantes','ACREEDORA',0,1,GETDATE(),1,0);
        """)
    with motor.connect() as conn:
        datos = Version(
            codigoPlantilla=codigo,
            nombre="Salida",
            idConceptoContable=1,
            vigenciaDesde=datetime(2026, 11, 17).date(),
            soloPrimeraVersion=True,
            lineas=[
                Linea(lado="DEBITO", base="PRINCIPAL", origen="FIJA", cuenta=debe),
                Linea(lado="CREDITO", base="PRINCIPAL", origen="FIJA", cuenta=haber),
            ],
        )
        id_version = crear(conn, 1, datos, 7)["idPlantillaAsiento"]
        with pytest.raises(HTTPException) as repetida:
            crear(conn, 1, datos, 7)
        assert (
            cast(dict[str, Any], repetida.value.detail)["code"] == "FAMILIA_EXISTENTE"
        )
    with motor.begin() as conn:
        with pytest.raises(HTTPException) as error:
            confirmar_aprobacion(conn, id_version, 7, datetime(2026, 11, 16).date())
        assert (
            cast(dict[str, Any], error.value.detail)["code"]
            == "AUTOAPROBACION_PROHIBIDA"
        )
        confirmar_aprobacion(conn, id_version, 9, datetime(2026, 11, 16).date())
        assert contabilidad.obtener_plantilla(conn, codigo, datos.vigenciaDesde)


def test_sql_fallo_al_vincular_revierte_toda_recepcion(motor, monkeypatch):
    from app.modules.boveda.solicitudes import repository as repo

    with motor.connect() as conn:
        solicitud = solicitudes.crear(conn, OPERADOR, 7, 1, movimiento(), "local", None)
        solicitudes.aprobar(
            conn, APROBADOR, 9, solicitud.id_solicitud_movimiento, "local"
        )

        def fallar(*args):
            raise RuntimeError("fallo de persistencia simulado")

        monkeypatch.setattr(repo, "vincular", fallar)
        with pytest.raises(RuntimeError):
            solicitudes.recibir(
                conn,
                replace(OPERADOR, id_interno=10),
                10,
                solicitud.id_solicitud_movimiento,
                RecepcionRequest.model_validate(
                    {
                        "desglose": [{"idDenominacion": 1, "cantidad": 2}],
                        "numeroGuia": "LAB-GUIA",
                        "precinto": "LAB-PRECINTO",
                    }
                ),
                "local",
            )
        assert (
            solicitudes.obtener(
                conn, OPERADOR, solicitud.id_solicitud_movimiento
            ).estado
            == "APROBADO"
        )
        assert service.obtener_boveda(conn, OPERADOR, 1).saldo_actual == 200
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Contabilidad.AsientoContable")
            ).scalar_one()
            == 0
        )
