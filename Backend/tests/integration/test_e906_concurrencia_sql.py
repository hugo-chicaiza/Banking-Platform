"""Locking exercise against a disposable SQL Server in GitHub Actions."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from threading import Event
from time import monotonic, sleep

import pytest
from fastapi import HTTPException
from pymongo import MongoClient
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import OperationalError

from app.core.database import entidad
from app.core.documentos import ServicioDocumentos
from app.core.documentos.almacen import AlmacenMongo
from app.core.pdf import Institucion
from app.modules.creditos import instrumentos_demo_api as instrumentos
from app.modules.creditos import (
    niveles,
    plan_pdf,
    plan_versionado,
    recuperar_planes,
    resolucion,
)
from app.modules.creditos.amortizacion import calcular_plan
from app.modules.creditos.schemas import Simulacion, SistemaAmortizacion

pytestmark = pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") != "true"
    or not os.environ.get("E906_SQL_CI_PORT"),
    reason="Requiere el SQL Server temporal dedicado del workflow E9-06",
)


def test_dos_conexiones_resuelven_la_solicitud_una_sola_vez(monkeypatch):
    motor = create_engine(
        URL.create(
            "mssql+pyodbc",
            username="sa",
            password=os.environ["E906_SQL_CI_PASSWORD"],
            host="127.0.0.1",
            port=int(os.environ["E906_SQL_CI_PORT"]),
            database="tempdb",
            query={
                "driver": "ODBC Driver 18 for SQL Server",
                "TrustServerCertificate": "yes",
            },
        ),
        connect_args={"timeout": 3},
    )
    try:
        fin = monotonic() + 80
        while True:
            try:
                with motor.connect() as conn:
                    assert (
                        conn.execute(text("SELECT DB_NAME()")).scalar_one() == "tempdb"
                    )
                break
            except OperationalError:
                if monotonic() >= fin:
                    raise
                sleep(2)
        with motor.begin() as conn:
            conn.execute(text("CREATE SCHEMA Credito"))
            conn.execute(text("CREATE SCHEMA Clientes"))
            conn.execute(
                text("""
                CREATE TABLE Clientes.Cliente (IdCliente int PRIMARY KEY, Identificacion varchar(30));
                INSERT Clientes.Cliente VALUES (1,'QA-SINTETICO');
                CREATE TABLE Credito.CreditoSolicitud (
                    IdSolicitud bigint PRIMARY KEY, IdCliente int, IdGarante int, CreadoPor int,
                    Estado varchar(20), Monto decimal(18,2), PlazoMeses smallint,
                    IdTipoCredito int, IdProducto int, IdSubProducto int, SistemaAmortizacion varchar(12),
                    DeclaraLicitudFondos bit, CapacidadPago decimal(18,2),
                    TasaNominalAnual decimal(18,2), CuotaReferencial decimal(18,2), TotalIntereses decimal(18,2),
                    TotalSeguros decimal(18,2), TotalImpuestos decimal(18,2), IdAgencia char(3),
                    TipoRevision varchar(20), FechaResolucion datetime2, AprobadoPor int,
                    CONSTRAINT CK_CreditoSolicitud_AprobadoPor
                        CHECK (TipoRevision<>'Manual' OR AprobadoPor IS NOT NULL)
                );
                INSERT Credito.CreditoSolicitud (IdSolicitud,IdCliente,CreadoPor,Estado,Monto,IdAgencia)
                VALUES (1,1,1,'REVISION_MANUAL',100,'002');
                CREATE TABLE Credito.CreditoAprobacion (
                    IdAprobacion bigint IDENTITY PRIMARY KEY, IdSolicitud bigint, UsuarioID int,
                    NivelJerarquia int, Decision varchar(10), Observacion nvarchar(300),
                    UNIQUE(IdSolicitud,UsuarioID)
                );
                CREATE TABLE Credito.CreditoCondicionesAprobacion (
                    IdSolicitud bigint PRIMARY KEY, Monto decimal(18,2), Plazo smallint,
                    NivelRequerido int, VotosRequeridos int, Simulacion nvarchar(max),
                    RequiereConfirmacion bit, ConfirmadoUTC datetime2, ReferenciaAceptacion uniqueidentifier
                );
                CREATE TABLE Credito.CreditoSolicitudHistorialEstado (
                    IdSolicitudHis bigint IDENTITY PRIMARY KEY,
                    IdSolicitud bigint, Observacion nvarchar(300), ModificadoPor int,
                    EstadoAnterior varchar(20), EstadoNuevo varchar(20), CodigoMotivo varchar(40), Valores nvarchar(max)
                );
            """)
            )
            conn.exec_driver_sql(
                "EXEC sys.sp_set_session_context @key=N'migration_database', "
                "@value=N'tempdb'"
            )
            for migracion in (
                "202612291400_par_i06_voto_delegado",
                "202612311010_bpm_i01_voto_motivos",
            ):
                conn.exec_driver_sql(
                    (
                        Path(__file__).resolve().parents[2]
                        / f"migrations/cooperativa/{migracion}.up.sql"
                    ).read_text(encoding="utf-8-sig")
                )
        # The authorization and policy fixtures are tested separately; contention,
        # row locks, status, vote and history below are real SQL Server operations.
        monkeypatch.setattr(resolucion, "_excluir_participantes", lambda *_: None)
        monkeypatch.setattr(niveles, "exigir", lambda *_: niveles.Exigencia(3, 1))
        monkeypatch.setattr(niveles, "por_quien_decide", lambda *_: niveles.Quien(3))
        listo = Event()
        segundo_listo = Event()
        decidir = resolucion.Decision(decision="RECHAZAR", observacion="QA sintetico")
        fecha = date(2026, 12, 1)

        def primera():
            with motor.begin() as conn:
                conn.execute(text("SET LOCK_TIMEOUT 10000"))
                resultado = resolucion.decidir(conn, 1, "002", 2, 3, decidir, fecha)
                listo.set()
                assert segundo_listo.wait(10)
                sleep(1)
                return resultado.estado

        def segunda():
            assert listo.wait(10)
            with motor.begin() as conn:
                conn.execute(text("SET LOCK_TIMEOUT 10000"))
                segundo_listo.set()
                try:
                    resolucion.decidir(conn, 1, "002", 3, 3, decidir, fecha)
                except HTTPException as exc:
                    return exc.status_code
            return 200

        with ThreadPoolExecutor(max_workers=2) as concurrencia:
            primero = concurrencia.submit(primera)
            segundo = concurrencia.submit(segunda)
            assert primero.result(timeout=15) == "RECHAZADA"
            assert segundo.result(timeout=15) == 409
        with motor.connect() as conn:
            assert (
                conn.scalar(text("SELECT AprobadoPor FROM Credito.CreditoSolicitud"))
                == 2
            )
            assert (
                conn.execute(
                    text("SELECT Estado FROM Credito.CreditoSolicitud")
                ).scalar_one()
                == "RECHAZADA"
            )
            assert conn.execute(
                text("SELECT UsuarioID FROM Credito.CreditoAprobacion")
            ).scalars().all() == [2]
            assert conn.execute(
                text("SELECT EstadoNuevo FROM Credito.CreditoSolicitudHistorialEstado")
            ).scalars().all() == ["RECHAZADA"]
        # Documentos y recuperación van por cooperativa (AIS): aquí, la única
        monkeypatch.setattr(entidad, "registro", lambda: [entidad.Entidad(1)])
        with entidad.en_entidad(entidad.Entidad(1)):
            _probar_recuperacion_real(motor, monkeypatch, fecha)
    finally:
        motor.dispose()


def _probar_recuperacion_real(motor: Engine, monkeypatch, fecha: date) -> None:
    with motor.begin() as conn:
        conn.execute(
            text("""
            CREATE TABLE Credito.CreditoPlanDocumento (
                IdSolicitud bigint, VersionPlan smallint, ClaveDocumento varchar(32),
                HashSha256 binary(32), Tamano int, FechaPlan date,
                PRIMARY KEY(IdSolicitud,VersionPlan), UNIQUE(ClaveDocumento)
            );
            CREATE TABLE Credito.CreditoPlanPendiente (
                ClaveDocumento varchar(32) PRIMARY KEY, IdSolicitud bigint,
                CreadoUTC datetime2 DEFAULT SYSUTCDATETIME()
            );
        """)
        )
        conn.exec_driver_sql(
            "EXEC sys.sp_set_session_context @key=N'migration_database', @value=N'tempdb'"
        )
        migraciones = Path(__file__).resolve().parents[2] / "migrations" / "cooperativa"
        for archivo in (
            "202612020920_e907_firmas.up.sql",
            "202612031710_e908_plan_estructurado.up.sql",
            "202612162100_creditos_plan_pdf_estado.up.sql",
        ):
            conn.exec_driver_sql(
                (migraciones / archivo).read_text(encoding="utf-8-sig")
            )
    port = int(os.environ["E906_MONGO_CI_PORT"])
    with MongoClient(
        f"mongodb://127.0.0.1:{port}", serverSelectionTimeoutMS=6000
    ) as mongo:
        coleccion = mongo["e906_sintetico"]["documentos"]
        documentos = ServicioDocumentos(
            AlmacenMongo(coleccion), os.urandom(32), 1024 * 1024, id_entidad=1
        )
        for modulo in (plan_versionado, recuperar_planes):
            monkeypatch.setattr(modulo, "get_engine", lambda _: motor)
            monkeypatch.setattr(modulo, "obtener_servicio", lambda: documentos)
        monkeypatch.setattr(
            plan_versionado, "institucion_actual", lambda _: Institucion(nombre="QA")
        )
        plan = calcular_plan(
            monto=Decimal(100),
            plazo_meses=1,
            tasa_nominal_anual=Decimal(0),
            sistema=SistemaAmortizacion.FRANCES,
            primer_vencimiento=fecha,
            seguros=[],
            impuestos=[],
        )
        simulacion = Simulacion(
            tasa_nominal_anual=Decimal(0),
            cuota_referencial=Decimal(100),
            total_intereses=Decimal(0),
            total_seguros=Decimal(0),
            total_impuestos=Decimal(0),
            costo_total=Decimal(100),
            plan=plan,
        )
        with (
            pytest.raises(RuntimeError, match="rollback sintetico"),
            motor.begin() as conn,
        ):
            assert plan_versionado.guardar_plan(conn, 1, simulacion, fecha) == 1
            raise RuntimeError("rollback sintetico")
        with motor.begin() as conn:
            assert (
                conn.execute(
                    text("SELECT COUNT(*) FROM Credito.CreditoPlanDocumento")
                ).scalar_one()
                == 0
            )
            assert (
                conn.execute(
                    text("SELECT COUNT(*) FROM Credito.CreditoPlanPendiente")
                ).scalar_one()
                == 1
            )
            conn.execute(
                text(
                    "UPDATE Credito.CreditoPlanPendiente SET CreadoUTC=DATEADD(minute,-20,SYSUTCDATETIME())"
                )
            )
        assert coleccion.count_documents({}) == 1
        assert recuperar_planes.recuperar() == 1
        assert recuperar_planes.recuperar() == 0
        assert coleccion.count_documents({}) == 0
        with motor.begin() as conn:
            assert plan_versionado.guardar_plan(conn, 1, simulacion, fecha) == 1
        with motor.connect() as conn:
            fila = conn.execute(
                text(
                    "SELECT ClaveDocumento,HashSha256,PlanEstructurado FROM Credito.CreditoPlanDocumento"
                )
            ).one()
            assert (
                conn.execute(
                    text("SELECT COUNT(*) FROM Credito.CreditoPlanPendiente")
                ).scalar_one()
                == 0
            )
        assert plan_pdf.leer_plan_pdf(
            documentos, fila.ClaveDocumento, bytes(fila.HashSha256)
        ).contenido.startswith(b"%PDF")
        assert Simulacion.model_validate_json(fila.PlanEstructurado) == simulacion
        assert recuperar_planes.recuperar() == 0
        assert coleccion.count_documents({}) == 1
        _probar_instrumentos(motor, monkeypatch, documentos, coleccion, fecha)


def _probar_instrumentos(motor, monkeypatch, documentos, coleccion, fecha):
    # El motor de esta prueba apunta exclusivamente a tempdb en el servicio de CI.
    # Reutilizar el plan persistido y comprobar la coordinación real SQL/Mongo.
    with motor.begin() as conn:
        ddl = (
            Path(__file__).resolve().parents[2]
            / "scripts/sql/e907/demo/01_cooperativa.sql"
        )
        conn.exec_driver_sql(
            ddl.read_text(encoding="utf-8-sig").replace(
                "N'CooperativaDB_E7_Actual_Lab'", "N'tempdb'"
            )
        )
        fila = dict(
            conn.execute(text("SELECT * FROM Credito.CreditoPlanDocumento"))
            .mappings()
            .one()
        )
    fila.update(Estado="APROBADA", SistemaAmortizacion="FRANCES", FechaPlan=fecha)
    monkeypatch.setattr(instrumentos, "get_engine", lambda _: motor)
    monkeypatch.setattr(instrumentos, "obtener_servicio", lambda: documentos)

    for tipo in ("PAGARE", "CONTRATO"):
        parametros = {"id": 1, "version": 1, "tipo": tipo}
        with motor.begin() as conn:
            referencia = instrumentos._generar(conn, parametros, fila, tipo)
        with motor.connect() as conn:
            guardado = instrumentos._buscar(conn, parametros)
            assert guardado is not None
            digest = bytes(guardado["HashSha256"])
            clave = guardado["ClaveDocumento"]
            assert (
                conn.scalar(text("SELECT COUNT(*) FROM Credito.CreditoPlanPendiente"))
                == 0
            )
        pdf = plan_pdf.leer_plan_pdf(documentos, clave, digest).contenido
        assert sha256(pdf).hexdigest() == referencia.sha256
    assert coleccion.count_documents({}) == 3
