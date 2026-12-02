"""Real SQL Server E1-11 checks using a disposable local synthetic database."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text

from app.modules.cuentas.repository import limite_institucional
from app.modules.parametros import limites
from app.modules.transacciones.repository import (
    monto_diario_operaciones,
    obtener_cuenta,
)
from tests.integration.e201_sql_lab import batches

pytestmark = pytest.mark.skipif(
    os.environ.get("E111_SQL_LOCAL") != "1", reason="E1-11 SQL lab disabled"
)
_ODBC = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
)


@pytest.fixture
def engine():
    db = f"CooperativaDB_E111_Lab_{uuid4().hex[:10]}"
    with pyodbc.connect(_ODBC + "DATABASE=master;", autocommit=True) as master:
        master.execute(f"CREATE DATABASE [{db}]")
    with pyodbc.connect(_ODBC + f"DATABASE={db};", autocommit=True) as local:
        for sql in (
            "CREATE SCHEMA Contabilidad",
            "CREATE SCHEMA Cuentas",
            "CREATE TABLE Cuentas.Cuenta (IdCuenta int PRIMARY KEY, IdAgencia char(3), Saldo decimal(18,2), SaldoRetenido decimal(18,2), Estado varchar(20))",
            "INSERT Cuentas.Cuenta VALUES (1,'001',1000,0,'Activa')",
            "CREATE SCHEMA Parametros",
            "CREATE SCHEMA Canal",
            "CREATE SCHEMA Transacciones",
            """CREATE TABLE Transacciones.Transaccion (
                IdCuenta int, IdCanal int, TipoTransaccion varchar(30), Estado varchar(20),
                TipoOperacion varchar(15), FechaHoraSistema datetime2, Monto decimal(18,2))""",
            "CREATE SCHEMA Organizacion",
            "CREATE SCHEMA Catalogo",
            "CREATE SCHEMA Auditoria",
            "CREATE TABLE Auditoria.TipoEvento (CodigoEvento varchar(60) PRIMARY KEY, Modulo varchar(30), Severidad varchar(20), EnTransaccion bit)",
            "CREATE TABLE Transacciones.TipoTransaccion (CodigoTipo varchar(30) PRIMARY KEY)",
            "INSERT Transacciones.TipoTransaccion VALUES ('Retiro')",
            "CREATE TABLE Canal.Canal (IdCanal int PRIMARY KEY)",
            "INSERT Canal.Canal VALUES (1)",
            "CREATE TABLE Organizacion.Agencia (IdAgencia char(3) PRIMARY KEY, Estado char(1))",
            "INSERT Organizacion.Agencia VALUES ('001','A')",
            "CREATE TABLE Catalogo.Ciudad (IdCiudad int PRIMARY KEY)",
            "INSERT Catalogo.Ciudad VALUES (1),(2)",
            """CREATE TABLE Contabilidad.Feriado (
                IdFeriado int IDENTITY PRIMARY KEY, Nombre varchar(100), FechaDesde date, FechaHasta date,
                FechaOriginal date, MotivoTraslado varchar(120), IdCiudad int REFERENCES Catalogo.Ciudad,
                FestivaNacional bit, FestivaLocal bit, EsTrasladado bit, FechaRegistro datetime2, RegistradoPor int)""",
            """CREATE TABLE Contabilidad.FechaContable (
                IdFechaContable int IDENTITY PRIMARY KEY, Fecha date UNIQUE, EstadoDia varchar(10) DEFAULT 'ABIERTO',
                IdFeriado int NULL, EsFeriado bit DEFAULT 0, HoraCorte time(0) DEFAULT '19:00',
                EsDiaContable AS CONVERT(bit, CASE WHEN EsFeriado=0 THEN 1 ELSE 0 END))""",
            "CREATE TABLE Contabilidad.PeriodoContable (Anio int, Mes int, Estado varchar(10), PRIMARY KEY(Anio,Mes))",
            "INSERT Contabilidad.PeriodoContable VALUES (2027,1,'ABIERTO')",
            "CREATE TABLE Contabilidad.AsientoContable (IdFechaContable int)",
            "CREATE FUNCTION Contabilidad.fn_IdFechaContable(@FechaHora datetime2) RETURNS int AS BEGIN RETURN NULL; END",
            "INSERT Contabilidad.FechaContable (Fecha) VALUES ('20270108')",
            "INSERT Contabilidad.FechaContable (Fecha) VALUES ('20270107')",
            "CREATE TABLE Contabilidad.EvidenciaAuditoria (IdRegistro int NOT NULL)",
            "DECLARE @db sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_database', @db;",
            # Autorización explícita de laboratorio local (el nombre no es CooperativaDB).
            "DECLARE @db sysname=DB_NAME(); EXEC sys.sp_set_session_context N'migration_lab_database', @db;",
        ):
            local.execute(sql)
        migraciones = Path(__file__).resolve().parents[2] / "migrations"
        # Límites separados de feriados (los feriados vigentes son los de develop, #619).
        archivo = migraciones / "cooperativa/202612030900_e111_limites_operacion.up.sql"
        batches(local, archivo)
        batches(local, migraciones / "seguridad/202612030900_e111_limite_evento.up.sql")
        batches(
            local, archivo.parents[2] / "scripts/sql/ac02/001_corte_precision.up.sql"
        )
    eng = create_engine(
        "mssql+pyodbc://", creator=lambda: pyodbc.connect(_ODBC + f"DATABASE={db};")
    )
    try:
        yield eng
    finally:
        eng.dispose()


def test_limite_solo_se_persiste_al_aplicar_y_rechaza_solapamiento(engine):
    propuesta = limites.Propuesta.model_validate(
        {
            "datos": {
                "codigoTipoTransaccion": "Retiro",
                "idCanal": 1,
                "vigenciaDesde": "2090-01-01",
                "montoMaximoOperacion": "100",
            }
        }
    )
    datos = propuesta.model_dump(mode="json")
    objetivo = limites.objetivo_de(propuesta)
    manejador = limites.ManejadorLimite()
    with engine.begin() as conn:
        plan = manejador.preparar(conn, objetivo, datos, date(2026, 11, 30))
        assert limites.listar(conn, None) == []
        manejador.aplicar(conn, objetivo, plan.contenido, "solicitante", 1)
        assert len(limites.listar(conn, None)) == 1
        with pytest.raises(HTTPException, match="VIGENCIA_SOLAPADA"):
            manejador.preparar(conn, objetivo, datos, date(2026, 11, 30))


def test_limites_concurrentes_y_precedencia_por_agencia(engine):
    manejador = limites.ManejadorLimite()

    def publicar(agencia, monto):
        propuesta = limites.Propuesta.model_validate(
            {
                "datos": {
                    "codigoTipoTransaccion": "Retiro",
                    "idCanal": 1,
                    "idAgencia": agencia,
                    "vigenciaDesde": "2090-01-01",
                    "montoMaximoOperacion": monto,
                }
            }
        )
        try:
            with engine.begin() as conn:
                manejador.aplicar(
                    conn,
                    limites.objetivo_de(propuesta),
                    propuesta.model_dump(mode="json"),
                    "actor",
                    1,
                )
            return "registrado"
        except HTTPException as exc:
            return cast(dict[str, str], exc.detail)["code"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        resultados = list(executor.map(lambda _: publicar("001", "50"), range(2)))
    assert sorted(resultados) == ["VIGENCIA_SOLAPADA", "registrado"]
    assert publicar(None, "100") == "registrado"
    with engine.connect() as conn:
        fila = limite_institucional(
            conn, 1, date(2090, 1, 1), tipo="Retiro", grupo=None, agencia="001"
        )
        assert fila is not None and fila["MontoMaximoOperacion"] == 50


def test_acumulado_diario_serializa_consumo_con_bloqueo_de_cuenta(engine):
    fecha = date(2027, 1, 7)

    def retirar():
        with engine.begin() as conn:
            assert obtener_cuenta(conn, 1) is not None
            consumido = monto_diario_operaciones(conn, 1, 1, "Retiro", fecha)
            if consumido + 60 > 100:
                return False
            conn.execute(
                text("""
                INSERT Transacciones.Transaccion
                VALUES (1,1,'Retiro','Completada','Normal','20270107',60)
            """)
            )
            return True

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(lambda _: retirar(), range(2))) == [False, True]


def test_edicion_vigente_programa_sustitucion_sin_reescribir_historico(
    engine, monkeypatch
):
    from app.modules.parametros import service

    hoy = date(2027, 1, 1)
    monkeypatch.setattr(service, "hoy", lambda: hoy)
    datos = limites.LimiteEntrada(
        codigo_tipo_transaccion="Retiro",
        id_canal=1,
        vigencia_desde=hoy,
        monto_maximo_operacion=Decimal(100),
    )
    propuesta = limites.Propuesta(datos=datos)
    manejador = limites.ManejadorLimite()
    with engine.begin() as conn:
        objetivo = limites.objetivo_de(propuesta)
        manejador.aplicar(conn, objetivo, propuesta.model_dump(mode="json"), "actor", 1)
        original = limites.listar(conn, None)[0]
        futuro = limites.LimiteParche(
            vigencia_desde=date(2027, 2, 1), monto_maximo_operacion=Decimal(50)
        )
        cambio = limites.proponer_parche(conn, original.id_limite_operacion, futuro)
        plan = manejador.preparar(conn, objetivo, cambio.model_dump(mode="json"), hoy)
        manejador.aplicar(conn, objetivo, plan.contenido, "actor", 2)
        anterior, nuevo = limites.listar(conn, None)
        assert anterior.vigencia_hasta == date(2027, 1, 31)
        assert anterior.monto_maximo_operacion == 100
        assert nuevo.monto_maximo_operacion == 50


_MIG = Path(__file__).resolve().parents[2] / "migrations"
_UP = _MIG / "cooperativa/202612030900_e111_limites_operacion.up.sql"
_DOWN = _MIG / "cooperativa/202612030900_e111_limites_operacion.down.sql"
_SEG = _MIG / "seguridad/202612030900_e111_limite_evento.up.sql"
_SEG_DOWN = _MIG / "seguridad/202612030900_e111_limite_evento.down.sql"


def _rechazo(conn, ruta: Path) -> str:
    with pytest.raises(pyodbc.Error) as error:
        batches(conn, ruta)
    return str(error.value)


def _local(db: str, *, destino: str | None, laboratorio: str | None):
    conn = pyodbc.connect(_ODBC + f"DATABASE={db};", autocommit=True)
    for clave, valor in (
        ("migration_database", destino),
        ("migration_lab_database", laboratorio),
    ):
        if valor is not None:
            conn.execute("EXEC sys.sp_set_session_context ?, ?", clave, valor)
    return conn


def test_migraciones_validan_destino_transaccion_previa_y_atomicidad(engine):
    with engine.connect() as c:
        db = c.exec_driver_sql("SELECT DB_NAME()").scalar()

    # Transacción previa: se rechaza y queda intacta (ni revertida ni confirmada).
    with _local(db, destino=db, laboratorio=db) as conn:
        conn.execute("BEGIN TRANSACTION; INSERT Canal.Canal VALUES (99);")
        for ruta in (_UP, _DOWN, _SEG, _SEG_DOWN):
            assert "57719" in _rechazo(conn, ruta)
        assert conn.execute("SELECT @@TRANCOUNT").fetchval() == 1
        assert (
            conn.execute("SELECT COUNT(*) FROM Canal.Canal WHERE IdCanal=99").fetchval()
            == 1
        )
        conn.execute("ROLLBACK")

    # El ejecutor E0-01 (pyodbc sin autocommit) siempre tiene una transacción abierta.
    with pyodbc.connect(_ODBC + f"DATABASE={db};", autocommit=False) as conn:
        conn.execute("EXEC sys.sp_set_session_context N'migration_database', ?", db)
        conn.execute("EXEC sys.sp_set_session_context N'migration_lab_database', ?", db)
        assert "57719" in _rechazo(conn, _UP)
        conn.rollback()

    # Destino: sin confirmar, laboratorio sin autorización o con otra base autorizada.
    with _local(db, destino=None, laboratorio=db) as conn:
        assert "57712" in _rechazo(conn, _UP)
    for laboratorio in (None, "CooperativaDB_Otra_Lab"):
        with _local(db, destino=db, laboratorio=laboratorio) as conn:
            for ruta in (_UP, _DOWN, _SEG, _SEG_DOWN):
                assert "57718" in _rechazo(conn, ruta)

    # Atomicidad: si falla un índice, tampoco queda la tabla.
    with _local(db, destino=db, laboratorio=db) as conn:
        batches(conn, _DOWN)
        conn.execute(
            "CREATE TRIGGER trg_falla_indice ON DATABASE FOR CREATE_INDEX AS "
            "THROW 50000, 'indice bloqueado por la prueba', 1;"
        )
        assert "indice bloqueado" in _rechazo(conn, _UP)
        assert conn.execute("SELECT @@TRANCOUNT").fetchval() == 0
        assert (
            conn.execute("SELECT OBJECT_ID(N'Parametros.LimiteOperacion')").fetchval()
            is None
        )
        conn.execute("DROP TRIGGER trg_falla_indice ON DATABASE")
        batches(conn, _UP)
        batches(conn, _UP)  # idempotente
        objetos = {
            fila[0]
            for fila in conn.execute(
                "SELECT name FROM sys.objects WHERE parent_object_id=OBJECT_ID(N'Parametros.LimiteOperacion') "
                "AND type='C' UNION ALL SELECT name FROM sys.indexes "
                "WHERE object_id=OBJECT_ID(N'Parametros.LimiteOperacion') AND name IS NOT NULL"
            ).fetchall()
        }
        assert {
            "CK_LimiteOperacion_AlgunMonto",
            "CK_LimiteOperacion_Grupo",
            "UX_LimiteOperacion_Alcance",
            "IX_LimiteOperacion_Vigente",
        } <= objetos


def test_reversiones_conservan_garantias_y_evidencia(engine):
    """Las dos DOWN tienen estructuras distintas pero las mismas garantías que las UP."""
    with engine.connect() as c:
        db = c.exec_driver_sql("SELECT DB_NAME()").scalar()
    with _local(db, destino=db, laboratorio=db) as conn:
        for tabla in ("Auditoria", "EventoPendiente", "AuditoriaArchivo"):
            conn.execute(f"CREATE TABLE Auditoria.{tabla} (CodigoEvento varchar(60))")

    # Destino sin confirmar: cada reversión con su propio código.
    with _local(db, destino=None, laboratorio=db) as conn:
        assert "57713" in _rechazo(conn, _DOWN)
        assert "57717" in _rechazo(conn, _SEG_DOWN)
    with _local(db, destino="OtraBase_Lab", laboratorio=db) as conn:
        assert "57713" in _rechazo(conn, _DOWN)
        assert "57717" in _rechazo(conn, _SEG_DOWN)

    with _local(db, destino=db, laboratorio=db) as conn:
        evento = "SELECT COUNT(*) FROM Auditoria.TipoEvento WHERE CodigoEvento='PAR_LIMITE_REGISTRADO'"
        tabla = "SELECT OBJECT_ID(N'Parametros.LimiteOperacion')"
        # Con evidencia: la tabla con límites y el tipo de evento usado se conservan.
        conn.execute(
            "INSERT Parametros.LimiteOperacion (CodigoTipoTransaccion,IdCanal,"
            "MontoMaximoOperacion,VigenciaDesde) VALUES ('Retiro',1,100,'20260101')"
        )
        conn.execute("INSERT Auditoria.Auditoria VALUES ('PAR_LIMITE_REGISTRADO')")
        assert "57714" in _rechazo(conn, _DOWN)
        batches(conn, _SEG_DOWN)
        assert conn.execute(tabla).fetchval() is not None
        assert conn.execute(evento).fetchval() == 1
        assert conn.execute("SELECT @@TRANCOUNT").fetchval() == 0

        # Sin evidencia: se revierten, y repetirlas no falla ni cambia nada.
        conn.execute("DELETE Parametros.LimiteOperacion; DELETE Auditoria.Auditoria;")
        for _ in range(2):
            batches(conn, _DOWN)
            batches(conn, _SEG_DOWN)
            assert conn.execute(tabla).fetchval() is None
            assert conn.execute(evento).fetchval() == 0

        # Reproducibilidad: UP después de DOWN deja de nuevo la estructura completa.
        batches(conn, _UP)
        batches(conn, _SEG)
        assert conn.execute(tabla).fetchval() is not None
        assert conn.execute(evento).fetchval() == 1


def test_limite_institucional_con_varios_grupos(engine):
    """Precedencia agencia > grupo > global; empate por VigenciaDesde y luego IdLimiteOperacion,
    sin importar el orden de los grupos del usuario (misma consulta que el autorizador E7)."""
    with engine.begin() as conn:
        for grupo, agencia, maximo, desde in (
            (72, "001", 58, "20260201"),  # Id menor, pero vigencia más reciente
            (None, None, 90, "20260101"),
            (71, None, 80, "20260101"),
            (
                72,
                None,
                85,
                "20260101",
            ),  # mismo alcance y desde que 71: gana el Id mayor
            (None, "001", 70, "20260101"),
            (71, "001", 60, "20260101"),
        ):
            conn.execute(
                text(
                    "INSERT Parametros.LimiteOperacion (CodigoTipoTransaccion,IdCanal,GrupoID,"
                    "IdAgencia,MontoMaximoOperacion,VigenciaDesde) VALUES ('Retiro',1,:g,:a,:m,:d)"
                ),
                {"g": grupo, "a": agencia, "m": maximo, "d": desde},
            )
    casos = {
        ((71, 72), ""): 85,
        ((72, 71), ""): 85,
        ((71,), ""): 80,
        ((71, 72), "001"): 58,
        ((72, 71), "001"): 58,
        ((71,), "001"): 60,
        ((73,), "001"): 70,
        ((), ""): 90,
    }
    with engine.connect() as conn:
        for (grupos, agencia), esperado in casos.items():
            fila = limite_institucional(
                conn,
                1,
                date(2026, 3, 1),
                tipo="Retiro",
                grupo=grupos or None,
                agencia=agencia,
            )
            assert fila is not None
            assert Decimal(fila["MontoMaximoOperacion"]) == esperado, (grupos, agencia)
