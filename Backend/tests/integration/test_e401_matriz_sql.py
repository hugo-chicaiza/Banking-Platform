"""Matriz E4-01 con datos ficticios y SQL Server desechable."""

import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from typing import cast
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from app.core.migraciones.archivos import lotes
from app.modules.contabilidad import asientos, cierre_diario, repository, service
from app.modules.contabilidad.asientos import (
    OperacionContable,
    generar_asiento,
    reversar_asientos_transaccion,
)
from tests.integration.e401_catalogo_lab import (
    Familia,
    Linea,
    _familias,
    _probar_asiento,
    _version,
)
from tests.sesion import USUARIO

BACKEND = Path(__file__).resolve().parents[2]
MIGRACIONES = BACKEND / "migrations"
FK = "202612031240_e401_referencias_contables"
VIGENTE = date(2026, 11, 27)
SIGUIENTE = date(2026, 11, 30)
MODELO = OperacionContable("", "", "001", 2, 1, datetime(2026, 11, 27, 12), {})
FAMILIAS = _familias()
pytestmark = pytest.mark.skipif(
    os.getenv("E401_SQL_PRUEBAS") != "1",
    reason="Requiere SQL Server desechable (E401_SQL_PRUEBAS=1)",
)


def _ejecutar(conn, ruta: Path) -> None:
    for lote in lotes(ruta.read_text(encoding="utf-8-sig")):
        conn.exec_driver_sql(lote)


@pytest.fixture(scope="module")
def motor():
    password = os.getenv("E401_SQL_PASSWORD")
    servidor = URL.create(
        "mssql+pyodbc",
        username="sa" if password else None,
        password=password,
        host="127.0.0.1" if password else "localhost",
        port=int(os.getenv("E401_SQL_PORT", "1433")) if password else None,
        database="master",
        query={
            "driver": "ODBC Driver 18 for SQL Server",
            "TrustServerCertificate": "yes",
        },
    )
    admin = create_engine(
        servidor, isolation_level="AUTOCOMMIT", connect_args={"timeout": 3}
    )
    nombre = "E401_TEST_" + uuid4().hex
    engine = create_engine(servidor.set(database=nombre))
    creada = False
    try:
        fin = monotonic() + 75
        while True:
            try:
                with admin.connect() as conn:
                    assert conn.scalar(
                        text("SELECT CONVERT(int, SERVERPROPERTY('EngineEdition'))")
                    ) in (2, 3, 4)
                    conn.exec_driver_sql(f"CREATE DATABASE [{nombre}]")
                    creada = True
                    # Como Azure SQL: las lecturas usan versiones de fila
                    conn.exec_driver_sql(
                        f"ALTER DATABASE [{nombre}] SET READ_COMMITTED_SNAPSHOT ON"
                    )
                break
            except OperationalError:
                if monotonic() >= fin or creada:
                    raise
                sleep(2)
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            _ejecutar(conn, Path(__file__).with_name("boveda_schema.sql"))
            _ejecutar(conn, BACKEND / "tests/sql/e401_matriz_base.sql")
            for ruta in (
                "20261111_ac01_01_plantillas_asiento.sql",
                "20261111_ac01_02_periodo_asiento.sql",
                "20261117_e401_versiones.sql",
                "cooperativa/202611180802_aprobaciones_entrega.up.sql",
                f"cooperativa/{FK}.up.sql",
                "cooperativa/202612031670_e401_totales_sin_aviso_null.up.sql",
            ):
                _ejecutar(conn, MIGRACIONES / ruta)
            correccion = os.getenv("E401_SQL_MIGRACION_628")
            if correccion:
                if not re.fullmatch(r"\d{12}_[a-z0-9_]+\.up\.sql", correccion):
                    raise ValueError(
                        "Indique el archivo .up.sql de CooperativaDB para #628."
                    )
                conn.exec_driver_sql(
                    "EXEC sys.sp_set_session_context @key=N'migration_database', @value=?",
                    (nombre,),
                )
                _ejecutar(conn, MIGRACIONES / "cooperativa" / correccion)
                conn.exec_driver_sql(
                    "EXEC sys.sp_set_session_context @key=N'migration_database', @value=NULL"
                )
        with engine.begin() as conn:
            for tipo in sorted({familia.tipo for familia in FAMILIAS}):
                conn.execute(
                    text(
                        "INSERT Contabilidad.TiposAsiento (Codigo,Nombre,Descripcion,EsManual,Estado) VALUES (:tipo,:tipo,:tipo,0,'A')"
                    ),
                    {"tipo": tipo},
                )
            for concepto in sorted({familia.concepto for familia in FAMILIAS}):
                conn.execute(
                    text(
                        "INSERT Contabilidad.ConceptoContable (CodigoConcepto,ConceptoDetalle,Estado) VALUES (:codigo,:codigo,'Activo')"
                    ),
                    {"codigo": concepto},
                )
            for i, codigo in enumerate(
                sorted({l.cuenta for f in FAMILIAS for l in f.lineas}), 1
            ):
                # Cada hoja y su grupo ficticio tienen la misma naturaleza.
                # Las jerarquías de naturaleza mixta son la regresión pendiente de #628.
                naturaleza = "DEUDORA" if codigo[0] in "1467" else "ACREEDORA"
                conn.execute(
                    text("""
                        INSERT Contabilidad.CuentasContables
                            (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable,EsCuentaValuacion)
                        VALUES (:grupo,:grupo,:naturaleza,0,1,SYSDATETIME(),0,0);
                        INSERT Contabilidad.CuentasContables
                            (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable,EsCuentaValuacion,IdCuentaSuperior)
                        VALUES (:codigo,:codigo,:naturaleza,0,1,SYSDATETIME(),1,0,SCOPE_IDENTITY());
                    """),
                    {
                        "codigo": codigo,
                        "grupo": f"{codigo[0]}{i:02}",
                        "naturaleza": naturaleza,
                    },
                )
        yield engine
    finally:
        engine.dispose()
        if creada:
            with admin.connect() as conn:
                conn.exec_driver_sql(
                    f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
                )
                conn.exec_driver_sql(f"DROP DATABASE [{nombre}]")
        admin.dispose()


@pytest.mark.parametrize("familia", FAMILIAS, ids=lambda f: f.codigo)
def test_familia_sql(motor, familia):
    with motor.begin() as conn:
        version = _version(conn, familia, 1, VIGENTE)
    _probar_asiento(motor, familia, version, VIGENTE, 2, MODELO)


@pytest.mark.skipif(
    os.getenv("E401_SQL_REGRESION_628") != "1",
    reason="Activar al integrar la corrección de #628",
)
@pytest.mark.parametrize(
    ("caso", "naturaleza_grupo", "naturaleza_debe", "naturaleza_haber"),
    [
        ("VALUACION", "DEUDORA", "DEUDORA", "ACREEDORA"),
        ("PATRIMONIO", "ACREEDORA", "DEUDORA", "ACREEDORA"),
        ("HOMOGENEA", "DEUDORA", "DEUDORA", "DEUDORA"),
    ],
)
def test_regresion_628_mayoriza_por_naturaleza_de_cada_ancestro(
    motor, monkeypatch, caso, naturaleza_grupo, naturaleza_debe, naturaleza_haber
):
    familia = Familia(
        f"REGRESION_628_{caso}",
        "CAJA_DOTACION",
        "DOT_CAJA",
        (
            Linea("DEBITO", "PRINCIPAL", "FIJA", None, "19999101"),
            Linea("CREDITO", "PRINCIPAL", "FIJA", None, "19999201"),
        ),
    )
    with motor.connect() as conn:
        tx = conn.begin()
        conn.execute(
            text("""
                SET NOCOUNT ON;
                INSERT Contabilidad.CuentasContables
                    (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable,EsCuentaValuacion)
                VALUES ('199991', 'Grupo ficticio', :grupo, 0, 1, SYSDATETIME(), 0, 0);
                DECLARE @grupo int = SCOPE_IDENTITY();
                INSERT Contabilidad.CuentasContables
                    (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable,EsCuentaValuacion,IdCuentaSuperior)
                VALUES ('199990', 'Ancestro del debe', :grupo, 0, 1, SYSDATETIME(), 0, 0, @grupo),
                       ('199993', 'Ancestro del haber', :grupo, 0, 1, SYSDATETIME(), 0, 0, @grupo);
                DECLARE @ancestroDebe int = (
                    SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='199990'
                );
                DECLARE @ancestroHaber int = (
                    SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='199993'
                );
                INSERT Contabilidad.CuentasContables
                    (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable,EsCuentaValuacion,IdCuentaSuperior)
                VALUES ('199992', 'Grupo del haber', :haber, 0, 1, SYSDATETIME(), 0, 0, @ancestroHaber);
                DECLARE @subgrupo int = SCOPE_IDENTITY();
                INSERT Contabilidad.CuentasContables
                    (CodigoCuenta,NombreCuenta,Naturaleza,Saldo,Estado,FechaCreacion,EsImputable,EsCuentaValuacion,IdCuentaSuperior)
                VALUES ('19999101', 'Hoja del debe', :debe, 0, 1, SYSDATETIME(), 1, 0, @ancestroDebe),
                       ('19999201', 'Hoja del haber', :haber, 0, 1, SYSDATETIME(), 1, 0, @subgrupo);
            """),
            {
                "grupo": naturaleza_grupo,
                "debe": naturaleza_debe,
                "haber": naturaleza_haber,
            },
        )
        _version(conn, familia, 1, VIGENTE)
        operacion = replace(
            MODELO,
            codigo_plantilla=familia.codigo,
            clave_evento=f"E401:628:{caso}",
            importes={"PRINCIPAL": Decimal(100)},
        )
        asiento = generar_asiento(conn, operacion)
        assert generar_asiento(conn, operacion) == asiento
        consulta = text("""
            SELECT CodigoCuenta,Saldo FROM Contabilidad.CuentasContables
            WHERE CodigoCuenta IN ('199990','199991','199992','199993','19999101','19999201')
            ORDER BY CodigoCuenta
        """)
        haber = Decimal(100 if naturaleza_haber == "ACREEDORA" else -100)
        debe_ancestro = Decimal(100 if naturaleza_grupo == "DEUDORA" else -100)
        # Los USD 100 al debe y al haber convergen en el mismo grupo y se anulan.
        assert dict(conn.execute(consulta).tuples().all()) == {
            "199990": debe_ancestro,
            "199991": Decimal(0),
            "19999101": Decimal(100),
            "199992": haber,
            "19999201": haber,
            "199993": -debe_ancestro,
        }
        monkeypatch.setattr(service, "ahora_ecuador", lambda: MODELO.fecha_hora)
        asientos.reversar(conn, asiento, "Regresión ficticia 628", actor=2)
        assert [saldo for _, saldo in conn.execute(consulta)] == [Decimal(0)] * 6
        tx.rollback()
        assert repository.buscar_asiento_evento(conn, operacion.clave_evento) is None
        assert conn.execute(consulta).all() == []


def test_vigencia_sql(motor):
    deposito = next(f for f in FAMILIAS if f.codigo == "CAJA_DEPOSITO")
    with motor.begin() as conn:
        anterior = _version(conn, deposito, 1, VIGENTE)
        nueva = _version(conn, deposito, 2, SIGUIENTE)
        conn.execute(
            text(
                "UPDATE Contabilidad.PlantillaAsiento SET VigenciaHasta=:fecha WHERE IdPlantillaAsiento=:id"
            ),
            {"fecha": VIGENTE, "id": anterior},
        )
    _probar_asiento(motor, deposito, anterior, VIGENTE, 2, MODELO, 100)
    _probar_asiento(motor, deposito, nueva, SIGUIENTE, 3, MODELO, 100)


def test_fk_verificadas_y_sin_cascada(motor):
    with motor.begin() as conn:
        filas = conn.execute(
            text("""
            SELECT is_disabled,is_not_trusted,delete_referential_action,update_referential_action
            FROM sys.foreign_keys
            WHERE name IN ('FK_E401_Asiento_Transaccion','FK_E401_Comision_CuentaIngreso')
        """)
        ).all()
        assert filas == [(0, 0, 0, 0)] * 2
        conn.exec_driver_sql("INSERT Transacciones.Comisiones VALUES (1,NULL)")
    with pytest.raises(IntegrityError), motor.begin() as conn:
        conn.exec_driver_sql("INSERT Transacciones.Comisiones VALUES (2,99999)")
    deposito = next(f for f in FAMILIAS if f.codigo == "DOT_CAJA")
    with motor.begin() as conn:
        version = _version(conn, deposito, 1, VIGENTE)
    with pytest.raises(IntegrityError):
        _probar_asiento(
            motor, deposito, version, VIGENTE, 2, replace(MODELO, id_transaccion=99999)
        )


def test_sin_plantilla_revierte_operacion(motor):
    with pytest.raises(HTTPException) as fallo, motor.begin() as conn:
        conn.exec_driver_sql(
            "INSERT Transacciones.Transaccion (IdTransaccion,TipoOperacion) VALUES (20,'Normal')"
        )
        generar_asiento(
            conn,
            replace(
                MODELO,
                codigo_plantilla="INEXISTENTE",
                clave_evento="E401:SIN_PLANTILLA",
                id_transaccion=20,
            ),
        )
    assert cast(dict[str, str], fallo.value.detail)["code"] == "PLANTILLA_NO_DEFINIDA"
    with motor.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT COUNT(*) FROM Transacciones.Transaccion WHERE IdTransaccion=20"
                )
            )
            == 0
        )
        assert repository.buscar_asiento_evento(conn, "E401:SIN_PLANTILLA") is None


def test_descuadre_nativo_revierte_y_audita(motor, monkeypatch):
    familia = next(f for f in FAMILIAS if f.codigo == "DOT_CAJA")
    with motor.begin() as conn:
        _version(conn, familia, 1, VIGENTE)
        saldos_antes = conn.exec_driver_sql(
            "SELECT IdCuentaContable, Saldo FROM Contabilidad.CuentasContables ORDER BY IdCuentaContable"
        ).all()
    insertar = repository.insertar_lineas_asiento
    monkeypatch.setattr(
        repository,
        "insertar_lineas_asiento",
        lambda conn, lineas: insertar(conn, lineas[:1]),
    )
    auditar = Mock()
    monkeypatch.setattr(asientos.audit, "registrar", auditar)
    clave = "E401:DESCUADRE"
    with pytest.raises(DBAPIError, match="51403") as error, motor.begin() as conn:
        conn.exec_driver_sql("SET ANSI_WARNINGS ON")
        conn.exec_driver_sql(
            "INSERT Transacciones.Transaccion (IdTransaccion,TipoOperacion) VALUES (21,'Normal')"
        )
        generar_asiento(
            conn,
            replace(
                MODELO,
                codigo_plantilla=familia.codigo,
                clave_evento=clave,
                id_transaccion=21,
                importes={"PRINCIPAL": Decimal(100)},
            ),
        )
    assert "8153" not in str(error.value.orig)
    auditar.assert_called_once()
    assert auditar.call_args.args[0].accion == "CON_CONTROL_DESCUADRE"
    with motor.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT COUNT(*) FROM Transacciones.Transaccion WHERE IdTransaccion=21"
                )
            )
            == 0
        )
        assert repository.buscar_asiento_evento(conn, clave) is None
        assert (
            conn.exec_driver_sql(
                "SELECT IdCuentaContable, Saldo FROM Contabilidad.CuentasContables ORDER BY IdCuentaContable"
            ).all()
            == saldos_antes
        )


def test_concurrencia_comision_cero_y_reverso_de_origen(motor, monkeypatch):
    familia = next(f for f in FAMILIAS if f.codigo == "CAJA_DEPOSITO")
    with motor.begin() as conn:
        _version(conn, familia, 2, SIGUIENTE)
        capital = conn.scalar(
            text(
                "SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='21013505'"
            )
        )
        conn.exec_driver_sql(
            "INSERT Transacciones.Transaccion (IdTransaccion,TipoOperacion) VALUES (10,'Normal')"
        )
    operacion = replace(
        MODELO,
        codigo_plantilla=familia.codigo,
        clave_evento="E401:TRX:10",
        id_fecha_contable=3,
        fecha_hora=datetime(2026, 11, 30, 12),
        importes={"PRINCIPAL": Decimal(100), "COMISION": Decimal(0)},
        cuentas_por_rol={("PRODUCTO", "CAPITAL"): capital},
        id_transaccion=10,
    )

    def contabilizar():
        with motor.begin() as conn:
            return generar_asiento(conn, operacion)

    with ThreadPoolExecutor(max_workers=2) as ejecutor:
        primero, segundo = [ejecutor.submit(contabilizar) for _ in range(2)]
        asiento = primero.result(timeout=20)
        assert segundo.result(timeout=20) == asiento
    monkeypatch.setattr(service, "ahora_ecuador", lambda: datetime(2026, 12, 1, 12))
    with motor.begin() as conn:
        conn.exec_driver_sql("""
            SET NOCOUNT ON;
            INSERT Contabilidad.PeriodoContable (Anio,Mes,Estado) VALUES (2026,12,'ABIERTO');
            INSERT Contabilidad.FechaContable
                (Fecha,NumeroDiaSemana,NombreDiaSemana,EsFeriado,FechaRegistro,HoraCorte)
            VALUES ('20261201',2,'Martes',0,SYSDATETIME(),'19:00');
            UPDATE Contabilidad.PeriodoContable
            SET Estado='CERRADO',FechaCierre='20261130',CerradoPor=2 WHERE Anio=2026 AND Mes=11;
            INSERT Transacciones.Transaccion
                (IdTransaccion,TipoOperacion,IdTransaccionRelacionada,IdFechaContable)
            SELECT 11,'Reverso',10,IdFechaContable
            FROM Contabilidad.FechaContable WHERE Fecha='20261201';
        """)
        with pytest.raises(HTTPException) as sin_espejo:
            reversar_asientos_transaccion(conn, 10, 99, "Ensayo", actor=2)
        assert (
            cast(dict[str, str], sin_espejo.value.detail)["code"]
            == "REVERSO_DE_OPERACION_REQUERIDO"
        )
        original = repository.movimientos_asiento(conn, asiento)
        assert len(original) == 2
        consulta_original = text(
            "SELECT * FROM Contabilidad.AsientoContable WHERE IdAsientoContable=:id"
        )
        cabecera_original = dict(
            conn.execute(consulta_original, {"id": asiento}).mappings().one()
        )
        assert cabecera_original["Estado"] == "CONTABILIZADO"
        (espejo,) = reversar_asientos_transaccion(conn, 10, 11, "Ensayo", actor=2)
        assert dict(
            conn.execute(consulta_original, {"id": asiento}).mappings().one()
        ) == {**cabecera_original, "Estado": "REVERSADO"}
        assert repository.movimientos_asiento(conn, asiento) == original
        assert conn.execute(
            text("""
                SELECT FechaAsiento,IdAsientoReversion,IdTransaccion
                FROM Contabilidad.AsientoContable WHERE IdAsientoContable=:id
            """),
            {"id": espejo},
        ).one() == (date(2026, 12, 1), asiento, 11)
        contrarios = repository.movimientos_asiento(conn, espejo)
        assert len(contrarios) == len(original)
        for linea, contrario in zip(original, contrarios, strict=True):
            assert linea["id_cuenta_contable"] == contrario["id_cuenta_contable"]
            assert linea["monto"] == contrario["monto"]
            assert linea["tipo_movimiento"] != contrario["tipo_movimiento"]
    with motor.begin() as conn, pytest.raises(HTTPException) as duplicado:
        reversar_asientos_transaccion(conn, 10, 11, "Ensayo", actor=2)
    assert duplicado.value.status_code == 409
    assert (
        cast(dict[str, str], duplicado.value.detail)["code"] == "ASIENTO_YA_REVERSADO"
    )
    with motor.connect() as conn:
        eventos = (
            conn.execute(
                text("""
            SELECT CONVERT(int,JSON_VALUE(Contenido,'$.idObjetivo'))
            FROM Auditoria.EventoPendiente WHERE CodigoEvento='CON_ASIENTO_AUTOMATICO'
        """)
            )
            .scalars()
            .all()
        )
        assert sorted(eventos) == sorted([asiento, espejo])


# PAR-I03 (#868) · La fecha contable de una operación durante el cierre del día.
# Viernes 8 y lunes 11 de enero de 2027; el sábado está en el calendario y no es contable.
DIA = date(2027, 1, 8)
ANTES_DEL_CORTE = datetime(2027, 1, 8, 18, 59)
TRAS_EL_CORTE = datetime(2027, 1, 8, 19, 5)


@pytest.fixture
def dias(motor, monkeypatch):
    """Ids del viernes y del lunes, sin cierres; el reloj ya pasó la hora de corte."""
    monkeypatch.setattr(service, "ahora_ecuador", lambda: TRAS_EL_CORTE)
    monkeypatch.setattr(cierre_diario, "ahora_ecuador", lambda: TRAS_EL_CORTE)
    ruta = MIGRACIONES / "cooperativa/202611302100_contabilidad_cierre_diario.up.sql"
    with motor.begin() as conn:
        conn.exec_driver_sql("""
            DECLARE @base sysname = DB_NAME();
            EXEC sys.sp_set_session_context @key=N'migration_database', @value=@base;
        """)
        _ejecutar(conn, ruta)
        conn.exec_driver_sql("""
            EXEC sys.sp_set_session_context @key=N'migration_database', @value=NULL;
            DELETE Contabilidad.CierreDiario;
            IF NOT EXISTS (SELECT 1 FROM Contabilidad.PeriodoContable WHERE Anio=2027 AND Mes=1)
                INSERT Contabilidad.PeriodoContable (Anio,Mes,Estado) VALUES (2027,1,'ABIERTO');
            IF NOT EXISTS (SELECT 1 FROM Contabilidad.FechaContable WHERE Fecha='20270108')
                INSERT Contabilidad.FechaContable
                    (Fecha,NumeroDiaSemana,NombreDiaSemana,EsFeriado,FechaRegistro,HoraCorte)
                VALUES ('20270108',5,'Viernes',0,SYSDATETIME(),'19:00'),
                       ('20270109',6,N'Sábado',0,SYSDATETIME(),'19:00'),
                       ('20270111',1,'Lunes',0,SYSDATETIME(),'19:00');
        """)
        ids = dict(
            conn.exec_driver_sql("""
                SELECT Fecha, IdFechaContable FROM Contabilidad.FechaContable
                WHERE Fecha IN ('20270108','20270111')
            """)
            .tuples()
            .all()
        )
    return ids[DIA], ids[date(2027, 1, 11)]


def _depositar(conn, id_transaccion, id_fecha):
    """Transacción y asiento de un depósito de USD 20 en la fecha contable ya fijada."""
    deposito = next(f for f in FAMILIAS if f.codigo == "CAJA_DEPOSITO")
    _version(conn, deposito, 1, VIGENTE)
    capital = conn.scalar(
        text(
            "SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='21013505'"
        )
    )
    conn.execute(
        text("""
            INSERT Transacciones.Transaccion (IdTransaccion,TipoOperacion,IdFechaContable)
            VALUES (:id,'Normal',:dia)
        """),
        {"id": id_transaccion, "dia": id_fecha},
    )
    return generar_asiento(
        conn,
        replace(
            MODELO,
            codigo_plantilla=deposito.codigo,
            clave_evento=f"E401:TRX:{id_transaccion}",
            id_fecha_contable=id_fecha,
            fecha_hora=ANTES_DEL_CORTE,
            importes={"PRINCIPAL": Decimal(20), "COMISION": Decimal(0)},
            cuentas_por_rol={("PRODUCTO", "CAPITAL"): capital},
            id_transaccion=id_transaccion,
        ),
    )


def _cerrar(motor):
    with motor.connect() as conn:
        return cierre_diario.cerrar(conn, USUARIO, 2, "127.0.0.1", DIA)


def _dia_y_total(motor, asiento):
    with motor.connect() as conn:
        return conn.execute(
            text("""
                SELECT IdFechaContable,TotalDebito FROM Contabilidad.AsientoContable
                WHERE IdAsientoContable=:id
            """),
            {"id": asiento},
        ).one()


def _esperando_el_dia(motor):
    """Espera a que el cierre quede en la cola del bloqueo del día."""
    fin = monotonic() + 8
    with motor.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        while monotonic() < fin:
            if conn.exec_driver_sql("""
                SELECT COUNT(*) FROM sys.dm_tran_locks
                WHERE resource_type='APPLICATION' AND request_mode='X'
                  AND request_status='WAIT' AND resource_database_id=DB_ID()
            """).scalar_one():
                return
            sleep(0.05)
    pytest.fail("El cierre no llegó a esperar el bloqueo del día.")


def test_deposito_con_el_cierre_en_curso_toma_el_dia_siguiente(
    motor, dias, monkeypatch
):
    viernes, lunes = dias
    en_curso, seguir, fijada = Event(), Event(), Event()
    verificar = cierre_diario.ejecutar_pasos

    def pasos(conn, dia):
        en_curso.set()
        assert seguir.wait(15)
        return verificar(conn, dia)

    def depositar():
        with motor.begin() as conn:
            id_fecha = service.fijar_fecha_contable(conn, ANTES_DEL_CORTE)
            fijada.set()
            return id_fecha, _depositar(conn, 30, id_fecha)

    monkeypatch.setattr(cierre_diario, "ejecutar_pasos", pasos)
    with ThreadPoolExecutor(max_workers=2) as ejecutor:
        cierre = ejecutor.submit(_cerrar, motor)
        try:
            assert en_curso.wait(15)
            deposito = ejecutor.submit(depositar)
            # La fecha se fija con el cierre todavía sin terminar
            assert fijada.wait(5)
            assert not cierre.done()
        finally:
            seguir.set()
        cerrado = cierre.result(timeout=20)
        id_fecha, asiento = deposito.result(timeout=20)
    assert id_fecha == lunes
    assert _dia_y_total(motor, asiento) == (lunes, Decimal(20))
    assert cerrado["estado"] == "CERRADO"
    with motor.connect() as conn:
        totales = cierre_diario.repo.totales_del_dia(conn, viernes)
    assert {c: cerrado[c] for c in totales} == totales


def test_el_cierre_espera_a_la_operacion_que_ya_fijo_el_dia(motor, dias):
    viernes, lunes = dias
    with ThreadPoolExecutor(max_workers=1) as ejecutor:
        with motor.begin() as operacion:
            assert service.fijar_fecha_contable(operacion, ANTES_DEL_CORTE) == viernes
            cierre = ejecutor.submit(_cerrar, motor)
            _esperando_el_dia(motor)
            # Con el cierre en la cola, una operación nueva no espera: va al lunes
            with motor.begin() as nueva:
                nueva.exec_driver_sql("SET LOCK_TIMEOUT 0")
                assert service.fijar_fecha_contable(nueva, ANTES_DEL_CORTE) == lunes
            # La que ya tenía el viernes lo conserva aunque lo vuelva a pedir
            assert service.fijar_fecha_contable(operacion, ANTES_DEL_CORTE) == viernes
            asiento = _depositar(operacion, 31, viernes)
            assert not cierre.done()
        cerrado = cierre.result(timeout=20)
    dia, total = _dia_y_total(motor, asiento)
    assert dia == viernes
    with motor.connect() as conn:
        totales = cierre_diario.repo.totales_del_dia(conn, viernes)
    assert cerrado["total_debitos"] == totales["total_debitos"] >= total


@pytest.mark.parametrize("estado", ["CERRADO", "EN_CIERRE"])
def test_un_dia_cerrado_o_en_cierre_pasa_al_siguiente_dia_contable(motor, dias, estado):
    viernes, lunes = dias
    with motor.begin() as conn:
        assert service.fijar_fecha_contable(conn, ANTES_DEL_CORTE) == viernes
    with motor.begin() as conn:
        conn.execute(
            text("""
                INSERT Contabilidad.CierreDiario
                    (IdFechaContable,Estado,IniciadoPor,FechaCierre,CerradoPor)
                SELECT :id, :estado, 2, IIF(:estado='CERRADO',SYSUTCDATETIME(),NULL),
                       IIF(:estado='CERRADO',2,NULL)
            """),
            {"id": viernes, "estado": estado},
        )
    with motor.begin() as conn:
        assert service.fijar_fecha_contable(conn, ANTES_DEL_CORTE) == lunes
        assert service.resolver_id_fecha_contable(conn, ANTES_DEL_CORTE) == viernes


def test_sin_un_dia_abierto_en_el_calendario_no_se_registra(motor, dias):
    with pytest.raises(HTTPException) as fallo, motor.begin() as conn:
        service.fijar_fecha_contable(conn, datetime(2027, 1, 11, 19, 1))
    assert cast(dict[str, str], fallo.value.detail)["code"] == "CALENDARIO_SIN_FECHA"
