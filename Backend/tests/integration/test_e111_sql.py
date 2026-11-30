"""Real SQL Server E1-11 checks using a disposable local synthetic database."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import cast
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text

from app.modules.contabilidad.feriados import reconciliar
from app.modules.cuentas.repository import limite_institucional
from app.modules.parametros import feriados, limites
from app.modules.transacciones.repository import (
    monto_diario_operaciones,
    obtener_cuenta,
)
from tests.integration.e201_sql_lab import batches
from tests.sesion import usuario_con_roles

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
        ):
            local.execute(sql)
        archivo = (
            Path(__file__).resolve().parents[2]
            / "migrations/cooperativa/202611301630_parametros_e111.up.sql"
        )
        batches(local, archivo)
        batches(local, archivo.parents[1] / "seguridad" / archivo.name)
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


def alta(ciudad=None, dia=6):
    return feriados.FeriadoEntrada.model_validate(
        {
            "nombre": "Feriado de prueba",
            "fechaDesde": date(2027, 1, dia),
            "fechaHasta": date(2027, 1, dia),
            "idCiudad": ciudad,
            "fechaOriginal": date(2027, 1, 5),
            "motivoTraslado": "Prueba",
            "esExtraordinario": True,
        }
    )


def test_feriado_local_concurrente_y_reversion(engine, monkeypatch):
    class Auditoria:
        id_registro: str

        def confirmar(self, conn, **kwargs):
            conn.execute(
                text("INSERT Contabilidad.EvidenciaAuditoria VALUES (:id)"),
                {"id": self.id_registro},
            )
            if simular_falla:
                raise RuntimeError("auditoria")

    @contextmanager
    def auditar(*args):
        yield Auditoria()

    simular_falla = False
    monkeypatch.setattr(feriados, "auditar", auditar)
    usuario = usuario_con_roles("ADMIN")

    def intentar() -> int | dict[str, str]:
        with engine.connect() as conn:
            try:
                return feriados.guardar(conn, usuario, "", alta(1)).id_feriado
            except HTTPException as exc:
                return cast(dict[str, str], exc.detail)

    with ThreadPoolExecutor(max_workers=2) as executor:
        resultados = list(executor.map(lambda _: intentar(), range(2)))
    id_feriado = next(id_ for id_ in resultados if isinstance(id_, int))
    assert any(
        isinstance(r, dict) and r["code"] == "FERIADO_DUPLICADO" for r in resultados
    )
    with engine.connect() as conn:
        assert not feriados.es_habil(conn, date(2027, 1, 6), 1)
        assert feriados.es_habil(conn, date(2027, 1, 6), 2)
        conn.rollback()
        with pytest.raises(HTTPException, match="CALENDARIO_BLOQUEO_NO_COORDINADO"):
            feriados.guardar(conn, usuario, "", alta(dia=7))
        simular_falla = True
        with pytest.raises(RuntimeError, match="auditoria"):
            feriados.guardar(conn, usuario, "", None, id_feriado)
        assert len(feriados.listar(conn, 2027, False)) == 1
        assert (
            conn.execute(
                text("SELECT COUNT(*) FROM Contabilidad.EvidenciaAuditoria")
            ).scalar_one()
            == 1
        )
        conn.rollback()
        simular_falla = False
        assert feriados.guardar(conn, usuario, "", None, id_feriado).anulado
        assert feriados.es_habil(conn, date(2027, 1, 6), 1)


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


def test_recalculo_sobre_dia_abierto_reutiliza_corte_y_protege_contabilidad(engine):
    feriado = alta(dia=7)

    def bloquear(conn, id_dia):
        conn.execute(
            text("""
            SELECT IdFechaContable FROM Contabilidad.FechaContable WITH (UPDLOCK,HOLDLOCK)
            WHERE IdFechaContable=:id
        """),
            {"id": id_dia},
        ).scalar_one()

    with engine.begin() as conn:
        conn.execute(
            text("""
            INSERT Contabilidad.Feriado (Nombre,FechaDesde,FechaHasta,FestivaNacional,FestivaLocal,EsTrasladado)
            VALUES ('Ficticio','20270107','20270107',1,0,0)
        """)
        )
        reconciliar(conn, None, feriado, bloquear_dia=bloquear)
        assert conn.execute(
            text("""
            SELECT Fecha FROM Contabilidad.FechaContable
            WHERE IdFechaContable=Contabilidad.fn_IdFechaContable('20270107 10:00:00')
        """)
        ).scalar_one() == date(2027, 1, 8)

    with engine.begin() as conn:
        assert feriados.feriados_efectivos(conn, 2027) is None
        conn.execute(
            text(
                "INSERT Contabilidad.CoberturaFeriado (Anio,ConfirmadoPor) VALUES (2027,1)"
            )
        )
        efectivos = feriados.feriados_efectivos(conn, 2027)
        assert efectivos is not None and list(efectivos) == [date(2027, 1, 7)]

    for proteccion in (
        "UPDATE Contabilidad.FechaContable SET EstadoDia='CERRADO' WHERE Fecha='20270107'",
        "UPDATE Contabilidad.PeriodoContable SET Estado='CERRADO'",
        "INSERT Contabilidad.AsientoContable SELECT IdFechaContable FROM Contabilidad.FechaContable WHERE Fecha='20270107'",
    ):
        with engine.connect() as conn:
            conn.execute(text(proteccion))
            conn.execute(text("UPDATE Contabilidad.Feriado SET Anulado=1"))
            with pytest.raises(HTTPException, match="DIA_CONTABLE_PROTEGIDO"):
                reconciliar(conn, feriado, None, bloquear_dia=bloquear)
            conn.rollback()
            assert conn.execute(
                text(
                    "SELECT EsFeriado FROM Contabilidad.FechaContable WHERE Fecha='20270107'"
                )
            ).scalar_one()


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
