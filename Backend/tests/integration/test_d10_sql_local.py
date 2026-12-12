"""D10 sobre copias desechables de las bases E7 locales (nunca Azure).

Migraciones de sensibilidad y de la bandera de transferencias, scripts operativos que no
pueden eludir la aprobación independiente y los seis casos de autorización de PAR-EDITAR
con el servicio real de E0-08. Las identidades son sintéticas: los permisos efectivos se
dan explícitamente y no dependen de la asignación de permisos.py ni del tenant WorkOS.
"""

import os
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, text

from app.modules.aprobaciones.auditoria import ContextoAuditoria
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.manejadores import registro_inicial
from app.modules.aprobaciones.registro import Objetivo
from app.modules.aprobaciones.servicio import Servicio, causa
from app.modules.parametros import general
from tests.copias_sql import (
    ODBC,
    conexion_migracion,
    copia_desechable,
    ejecutar_lote,
    motor,
)

pytestmark = pytest.mark.skipif(
    os.getenv("E7_D10_SQL_LOCAL") != "1",
    reason="Requiere las bases E7 locales de laboratorio",
)

RAIZ = Path(__file__).resolve().parents[2]
MIGRACIONES = RAIZ / "migrations" / "cooperativa"
A_SUBIDA = MIGRACIONES / "202612121400_d10_banderas_ventanilla_sensibles.up.sql"
A_BAJADA = MIGRACIONES / "202612121400_d10_banderas_ventanilla_sensibles.down.sql"
B_SUBIDA = MIGRACIONES / "202612121410_d10_funcion_caja_transferencia.up.sql"
B_BAJADA = MIGRACIONES / "202612121410_d10_funcion_caja_transferencia.down.sql"
SCRIPTS = RAIZ / "scripts" / "sql" / "e7"
# El laboratorio E7 no tiene E7-10; Azure sí. Se aplica sobre la copia antes de D10.
E710 = MIGRACIONES / "202612111000_e710_aporte_ventanilla.up.sql"
# Igual con el catálogo PAR-EDITAR de E0-08 (verificado en Azure): idempotente.
CATALOGO = (
    RAIZ / "migrations" / "seguridad" / "202611180800_aprobaciones_catalogo.up.sql"
)
REVERSION = RAIZ / "scripts" / "sql" / "d10" / "reversion_congelar_seguridad.sql"
VERIFICADOR = RAIZ / "scripts" / "sql" / "verificacion" / "d10_banderas_sensibles.sql"

CINCO = (
    "FUNCION_CAJA_APORTE",
    "FUNCION_CAJA_DEPOSITO",
    "FUNCION_CAJA_PAGO_REDENCION",
    "FUNCION_CAJA_RETIRO",
    "FUNCION_TRANSACCION_REVERSO",
)
TRANSFERENCIA = "FUNCION_CAJA_TRANSFERENCIA"
HOY = datetime.now(ZoneInfo("America/Guayaquil")).date()
ORG = "org_qa_d10"
CONTEXTO = ContextoAuditoria("sesion-qa", "127.0.0.1", "qa-d10", "QA_SQL_LOCAL")
APROBAR = frozenset({"parametros:aprobar"})


def _actor(sujeto: str, interno: int, roles: tuple[str, ...], permisos, agencias):
    return Actor(sujeto, ORG, sujeto, interno, roles, permisos, agencias)


SOLICITANTE = _actor("user_qa_d10_admin_a", 910001, ("ADMIN",), APROBAR, ("001",))
ADMIN_B = _actor("user_qa_d10_admin_b", 910002, ("ADMIN",), APROBAR, ("001",))
SUPERVISOR = _actor("user_qa_d10_sup_001", 910003, ("SUPERVISOR",), APROBAR, ("001",))
SUPERVISOR_SIN = _actor(
    "user_qa_d10_sup_sin", 910004, ("SUPERVISOR",), frozenset(), ("001",)
)
ADMIN_SIN = _actor("user_qa_d10_admin_sin", 910005, ("ADMIN",), frozenset(), ("001",))
SUPERVISOR_002 = _actor(
    "user_qa_d10_sup_002", 910006, ("SUPERVISOR",), APROBAR, ("002",)
)
ADMIN_CAJERO_002 = _actor(
    "user_qa_d10_admin_caj", 910007, ("ADMIN", "CAJERO"), APROBAR, ("002",)
)
ACTORES = {
    a.sujeto: a
    for a in (
        SOLICITANTE,
        ADMIN_B,
        SUPERVISOR,
        SUPERVISOR_SIN,
        ADMIN_SIN,
        SUPERVISOR_002,
        ADMIN_CAJERO_002,
    )
}


@pytest.fixture(scope="module")
def bases() -> Iterator[tuple[str, str]]:
    cooperativa = copia_desechable("CooperativaDB_E7_Actual_Lab", "CooperativaDB_D10")
    seguridad = copia_desechable("SeguridadDB_E7_Actual_Lab", "SeguridadDB_D10")
    coop = next(cooperativa)
    seg = next(seguridad)
    try:
        _ejecutar(coop, E710)
        _ejecutar(seg, CATALOGO)
        yield coop, seg
    finally:
        for generador in (cooperativa, seguridad):
            next(generador, None)


@pytest.fixture(scope="module")
def motores(bases) -> Iterator[tuple[Engine, Engine]]:
    coop, seg = motor(bases[0]), motor(bases[1])
    yield coop, seg
    coop.dispose()
    seg.dispose()


def _ejecutar(base: str, script: Path | str, cambios: dict[str, str] | None = None):
    sql = script.read_text(encoding="utf-8") if isinstance(script, Path) else script
    for antes, despues in (cambios or {}).items():
        assert sql.count(antes) == 1, antes
        sql = sql.replace(antes, despues)
    with closing(conexion_migracion(base)) as conn:
        ejecutar_lote(conn, sql)


def reversion(seg: str, accion: str) -> str | None:
    """Ejecuta un paso de reversion_congelar_seguridad.sql; devuelve la constancia si la hay."""
    sql = REVERSION.read_text(encoding="utf-8")
    for antes, despues in {
        "DECLARE @BaseDestino sysname = N'';": "DECLARE @BaseDestino sysname = DB_NAME();",
        "DECLARE @Accion varchar(12) = '';": f"DECLARE @Accion varchar(12) = '{accion}';",
        "DECLARE @Confirmar bit = 0;": "DECLARE @Confirmar bit = 1;",
    }.items():
        assert sql.count(antes) == 1, antes
        sql = sql.replace(antes, despues)
    constancia = None
    with closing(pyodbc.connect(ODBC + f"DATABASE={seg}", autocommit=True)) as c:
        cursor = c.execute(sql)
        while True:
            if cursor.description and cursor.description[0][0] == "Constancia":
                fila = cursor.fetchone()
                assert fila is not None
                constancia = str(fila[0])
            if not cursor.nextset():
                break
    return constancia


@contextmanager
def congelado(seg: str) -> Iterator[str]:
    """CONGELAR y CONSTANCIA en SeguridadDB; DESCONGELAR al salir."""
    reversion(seg, "CONGELAR")
    try:
        constancia = reversion(seg, "CONSTANCIA")
        assert constancia is not None
        yield constancia
    finally:
        reversion(seg, "DESCONGELAR")


def con_constancia(script: Path, constancia: str) -> str:
    """El down de D1 o D2 con la constancia en SESSION_CONTEXT, como en SSMS."""
    return (
        f"EXEC sys.sp_set_session_context N'd10_constancia_seguridad', N'{constancia}';\n"
        + script.read_text(encoding="utf-8")
    )


def verificador(coop: str) -> list[list[tuple]]:
    """Los seis resultados del verificador de solo lectura de CooperativaDB."""
    with closing(pyodbc.connect(ODBC + f"DATABASE={coop}", autocommit=True)) as c:
        cursor, resultados = c.execute(VERIFICADOR.read_text(encoding="utf-8")), []
        while True:
            resultados.append([tuple(f) for f in cursor.fetchall()])
            if not cursor.nextset():
                return resultados


def _consulta(base: str, sql: str, *params: Any) -> list[tuple]:
    with closing(pyodbc.connect(ODBC + f"DATABASE={base}", autocommit=True)) as c:
        cursor = c.execute(sql, *params)
        return [tuple(r) for r in cursor.fetchall()] if cursor.description else []


def _definiciones(base: str) -> dict[str, tuple]:
    filas = _consulta(
        base,
        """SELECT Clave, IdParametro, Modulo, Descripcion, TipoDato, Unidad, ValorMinimo,
                  ValorMaximo, ValoresPermitidos, EsSensible, AdmiteAgencia, Estado
           FROM Parametros.Parametro""",
    )
    return {f[0]: f[1:] for f in filas}


def _valores(base: str) -> list[tuple]:
    return _consulta(
        base,
        """SELECT IdParametroValor, IdParametro, IdAgencia, Valor, VigenciaDesde,
                  VigenciaHasta, Estado, CreadoPor, IdSolicitud
           FROM Parametros.ParametroValor ORDER BY IdParametroValor""",
    )


def _sensible(base: str, clave: str) -> bool:
    return bool(
        _consulta(
            base, "SELECT EsSensible FROM Parametros.Parametro WHERE Clave=?", clave
        )[0][0]
    )


def _version(engine: Engine, clave: str, agencia: str | None) -> str:
    with engine.connect() as conn:
        return general.version(conn, clave, agencia)


# --- Migración A ---------------------------------------------------------------------


def test_a_se_detiene_con_valores_futuros_sin_aprobar(bases):
    coop, _ = bases
    futuro = HOY + timedelta(days=30)
    _consulta(
        coop,
        """INSERT Parametros.ParametroValor (IdParametro, Valor, VigenciaDesde, CreadoPor)
           SELECT IdParametro, 'true', ?, NULL FROM Parametros.Parametro
           WHERE Clave='FUNCION_TRANSACCION_REVERSO'""",
        futuro,
    )
    antes_def, antes_val = _definiciones(coop), _valores(coop)

    with pytest.raises(pyodbc.Error, match="57231"):
        _ejecutar(coop, A_SUBIDA)

    assert _definiciones(coop) == antes_def
    assert _valores(coop) == antes_val
    _consulta(
        coop,
        """UPDATE v SET Estado='C' FROM Parametros.ParametroValor v
           JOIN Parametros.Parametro p ON p.IdParametro=v.IdParametro
           WHERE p.Clave='FUNCION_TRANSACCION_REVERSO' AND v.VigenciaDesde=?""",
        futuro,
    )


def test_a_solo_marca_las_cinco_banderas(bases, motores):
    coop, _ = bases
    antes_def, antes_val = _definiciones(coop), _valores(coop)
    assert all(not antes_def[c][8] for c in CINCO), "el laboratorio ya era sensible"
    version_antes = _version(motores[0], "FUNCION_CAJA_RETIRO", "001")

    _ejecutar(coop, A_SUBIDA)
    despues = _definiciones(coop)
    _ejecutar(coop, A_SUBIDA)  # idempotente

    assert _definiciones(coop) == despues
    assert _valores(coop) == antes_val, "no cambia valores ni historial"
    for clave, fila in antes_def.items():
        if clave in CINCO:
            assert despues[clave][8] is True
            assert despues[clave][:8] + despues[clave][9:] == fila[:8] + fila[9:]
        else:
            assert despues[clave] == fila, clave
    # La versión de E0-08 incluye la definición: las solicitudes en vuelo caducan.
    assert _version(motores[0], "FUNCION_CAJA_RETIRO", "001") != version_antes


def test_a_reversion_y_reaplicacion_sin_valores_aprobados(bases):
    coop, seg = bases
    antes = _definiciones(coop)
    historial = verificador(coop)[5]
    assert historial and all(f[1] >= 1 for f in historial)
    # Sin constancia de SeguridadDB, o con una vencida o mal formada, no se revierte.
    for constancia in (None, "D10|2020-01-01T00:00:00|1", "sin formato"):
        with pytest.raises(pyodbc.Error, match="57243"):
            _ejecutar(
                coop,
                A_BAJADA
                if constancia is None
                else con_constancia(A_BAJADA, constancia),
            )
        assert _definiciones(coop) == antes
    with congelado(seg) as constancia:
        _ejecutar(coop, con_constancia(A_BAJADA, constancia))
    assert not any(_sensible(coop, c) for c in CINCO)
    assert verificador(coop)[5] == historial
    _ejecutar(coop, A_SUBIDA)
    assert _definiciones(coop) == antes
    resultados = verificador(coop)
    assert resultados[5] == historial
    assert {f[0]: f[-1] for f in resultados[0]} == {c: "LISTO" for c in CINCO} | {
        TRANSFERENCIA: "LISTO" if TRANSFERENCIA in _definiciones(coop) else "FALTA"
    }


# --- Migración B ---------------------------------------------------------------------


def test_b_crea_la_bandera_sensible_apagada_e_idempotente(bases):
    coop, _ = bases
    otras = {k: v for k, v in _definiciones(coop).items()}
    _ejecutar(coop, B_SUBIDA)
    _ejecutar(coop, B_SUBIDA)

    definiciones = _definiciones(coop)
    fila = definiciones[TRANSFERENCIA]
    assert (fila[1], fila[3], fila[8], fila[9], fila[10]) == (
        "Caja",
        "Booleano",
        True,
        True,
        "A",
    )
    assert {k: v for k, v in definiciones.items() if k != TRANSFERENCIA} == otras
    assert _consulta(
        coop,
        """SELECT v.IdAgencia, v.Valor, v.VigenciaDesde, v.CreadoPor, v.IdSolicitud
           FROM Parametros.ParametroValor v JOIN Parametros.Parametro p
             ON p.IdParametro=v.IdParametro WHERE p.Clave=?""",
        TRANSFERENCIA,
    ) == [(None, "false", date(2026, 1, 1), None, None)]


def test_b_no_sobrescribe_una_clave_distinta_y_revierte_solo_la_original(bases):
    coop, seg = bases
    with pytest.raises(pyodbc.Error, match="57243"):
        _ejecutar(coop, B_BAJADA)
    with congelado(seg) as constancia:
        _ejecutar(coop, con_constancia(B_BAJADA, constancia))
    assert TRANSFERENCIA not in _definiciones(coop)
    _consulta(
        coop,
        """INSERT Parametros.Parametro (Clave, Modulo, Descripcion, TipoDato, EsSensible, AdmiteAgencia)
           VALUES (?, 'Caja', N'Clave previa QA', 'Booleano', 0, 1)""",
        TRANSFERENCIA,
    )
    with pytest.raises(pyodbc.Error, match="57237"):
        _ejecutar(coop, B_SUBIDA)
    assert _definiciones(coop)[TRANSFERENCIA][8] is False
    _consulta(coop, "DELETE FROM Parametros.Parametro WHERE Clave=?", TRANSFERENCIA)

    _ejecutar(coop, B_SUBIDA)
    _consulta(
        coop,
        """INSERT Parametros.ParametroValor (IdParametro, IdAgencia, Valor, VigenciaDesde, CreadoPor)
           SELECT IdParametro, '001', 'true', ?, 'user_qa_d10' FROM Parametros.Parametro
           WHERE Clave=?""",
        HOY + timedelta(days=90),
        TRANSFERENCIA,
    )
    with pytest.raises(pyodbc.Error, match="57239"), congelado(seg) as constancia:
        _ejecutar(coop, con_constancia(B_BAJADA, constancia))
    _consulta(
        coop,
        """DELETE v FROM Parametros.ParametroValor v JOIN Parametros.Parametro p
             ON p.IdParametro=v.IdParametro WHERE p.Clave=? AND v.IdAgencia='001'""",
        TRANSFERENCIA,
    )


# --- Scripts operativos --------------------------------------------------------------

COMUNES = {
    "DECLARE @Confirmar bit = 0;": "DECLARE @Confirmar bit = 1;",
    "IF DB_NAME() <> N'CooperativaDB'": "IF DB_NAME() <> DB_NAME()",
    "DECLARE @Responsable varchar(64) = NULL;": "DECLARE @Responsable varchar(64) = 'user_qa_d10';",
}


def test_scripts_no_escriben_banderas_sensibles(bases):
    coop, _ = bases
    antes = _valores(coop)
    vigencia = (HOY + timedelta(days=60)).strftime("%Y%m%d")
    retiro = COMUNES | {
        "DECLARE @VigenciaDesde date = NULL;": f"DECLARE @VigenciaDesde date = '{vigencia}';",
        "DECLARE @HabilitarRetiro bit = NULL;": "DECLARE @HabilitarRetiro bit = 1;",
    }
    with pytest.raises(pyodbc.Error, match="57807"):
        _ejecutar(coop, SCRIPTS / "configurar_azure_e704_retiro.sql", retiro)

    deposito = COMUNES | {
        "DECLARE @VigenciaDesde date = NULL;                 ": f"DECLARE @VigenciaDesde date = '{vigencia}';",
        "DECLARE @MontoOrigenFondos decimal(18,2) = NULL;": "DECLARE @MontoOrigenFondos decimal(18,2) = 10000;",
    }
    with pytest.raises(pyodbc.Error, match="57807"):
        _ejecutar(
            coop,
            SCRIPTS / "configurar_azure_e703_deposito.sql",
            deposito
            | {
                "DECLARE @HabilitarDeposito bit = NULL;": "DECLARE @HabilitarDeposito bit = 1;"
            },
        )
    with pytest.raises(pyodbc.Error, match="57792"):
        _ejecutar(
            coop,
            SCRIPTS / "configurar_azure_e703_deposito.sql",
            deposito
            | {
                "DECLARE @AgenciaDeposito char(3) = NULL;": "DECLARE @AgenciaDeposito char(3) = '001';"
            },
        )
    assert _valores(coop) == antes


def test_e711_habilita_filas_solo_con_la_bandera_sensible_apagada():
    script = (SCRIPTS / "configurar_e711_vent.sql").read_text(encoding="utf-8")
    base = f"E711_D10_{uuid4().hex[:10]}"
    with closing(pyodbc.connect(ODBC + "DATABASE=master", autocommit=True)) as admin:
        assert admin.execute(
            "SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))"
        ).fetchval() not in (5, 8)
        admin.execute(f"CREATE DATABASE [{base}]")
        try:
            with closing(
                pyodbc.connect(ODBC + f"DATABASE={base}", autocommit=True)
            ) as conn:
                for esquema in ("Canal", "Transacciones", "Contabilidad", "Parametros"):
                    conn.execute(f"CREATE SCHEMA {esquema}")
                ejecutar_lote(
                    conn,
                    """
                    CREATE TABLE Canal.Canal (IdCanal int, CodigoCanal varchar(12), Estado char(1), RequiereJornadaCaja bit);
                    CREATE TABLE Transacciones.TipoTransaccion (CodigoTipo varchar(40), Naturaleza char(1), Estado char(1), AfectaSaldo bit);
                    CREATE TABLE Transacciones.TipoTransaccionCanal (
                        CodigoTipo varchar(40), IdCanal int, Permitido bit, CodigoProcesamiento varchar(6),
                        CodigoTipoAsiento varchar(40), CodigoMovimientoCaja varchar(40), PrefijoComprobante varchar(3),
                        PRIMARY KEY (IdCanal, CodigoTipo));
                    CREATE TABLE Contabilidad.PlantillaAsiento (CodigoPlantilla varchar(40), Estado bit);
                    CREATE TABLE Parametros.Parametro (IdParametro int IDENTITY PRIMARY KEY, Clave varchar(60),
                        TipoDato varchar(20), EsSensible bit, Estado char(1));
                    CREATE TABLE Parametros.ParametroValor (IdParametroValor int IDENTITY PRIMARY KEY,
                        IdParametro int, Valor nvarchar(500), Estado char(1), VigenciaHasta date NULL);
                    INSERT Canal.Canal VALUES (1,'VENT','A',1);
                    INSERT Transacciones.TipoTransaccion VALUES
                        ('Transferencia_Enviada','D','A',1),('Transferencia_Recibida','C','A',1);
                    INSERT Transacciones.TipoTransaccionCanal VALUES
                        ('Deposito',1,1,'210000','CAJA_DEPOSITO','DEPOSITO','VEN'),
                        ('Retiro',1,1,'010000','CAJA_RETIRO','RETIRO','VEN');
                    INSERT Contabilidad.PlantillaAsiento VALUES ('CUENTAS_TRANSFERENCIA_INTERNA',1);
                    """,
                )
                for clave, valor in (
                    ("migration_database", base),
                    ("e711_procesamiento_envio", "000111"),
                    ("e711_procesamiento_recepcion", "000222"),
                ):
                    conn.execute("EXEC sys.sp_set_session_context ?, ?", clave, valor)

                def permitidos() -> list[bool]:
                    return [
                        bool(r[0])
                        for r in conn.execute(
                            """SELECT Permitido FROM Transacciones.TipoTransaccionCanal
                               WHERE CodigoTipo LIKE 'Transferencia%' ORDER BY CodigoTipo"""
                        ).fetchall()
                    ]

                # Sin D10: como antes, filas deshabilitadas.
                ejecutar_lote(conn, script)
                assert permitidos() == [False, False]
                # Bandera sensible pero con un 'true' vigente: no se toca la fila.
                ejecutar_lote(
                    conn,
                    """INSERT Parametros.Parametro VALUES ('FUNCION_CAJA_TRANSFERENCIA','Booleano',1,'A');
                       INSERT Parametros.ParametroValor VALUES (1,'false','A','20261231');
                       INSERT Parametros.ParametroValor VALUES (1,'true','A',NULL);""",
                )
                ejecutar_lote(conn, script)
                assert permitidos() == [False, False]
                # Un 'true' que ya terminó no cuenta; uno cancelado tampoco.
                ejecutar_lote(
                    conn,
                    """UPDATE Parametros.ParametroValor SET VigenciaHasta='20200101' WHERE Valor='true';
                       INSERT Parametros.ParametroValor VALUES (1,'true','C',NULL);
                       UPDATE Parametros.Parametro SET EsSensible=0;""",
                )
                ejecutar_lote(conn, script)
                assert permitidos() == [False, False], "sin sensibilidad no se habilita"
                ejecutar_lote(conn, "UPDATE Parametros.Parametro SET EsSensible=1;")
                ejecutar_lote(conn, script)
                assert permitidos() == [True, True]
                ejecutar_lote(conn, script)  # idempotente
                assert permitidos() == [True, True]
                assert conn.execute("SELECT @@TRANCOUNT").fetchval() == 0
        finally:
            admin.execute(
                f"ALTER DATABASE [{base}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{base}]")


# --- Autorización de PAR-EDITAR (seis casos aprobados) ---------------------------------


@pytest.fixture(scope="module")
def servicio(motores) -> Servicio:
    coop, seg = motores
    return Servicio(seg, coop, registro_inicial(), lambda sujeto, _org: ACTORES[sujeto])


# FUNCION_CAJA_APORTE: la migración de E7-10 la deja en 'false' global; el retiro del
# laboratorio ya está encendido en 001 y no serviría para ver el cambio.
OBJETIVO = "FUNCION_CAJA_APORTE"


def _solicitar(
    servicio: Servicio, dias: int, clave: str = OBJETIVO, valor: str = "true"
):
    return servicio.solicitar(
        SOLICITANTE,
        "PAR-EDITAR",
        Objetivo("Parametro", clave, "001"),
        {"valor": valor, "vigenciaDesde": (HOY + timedelta(days=dias)).isoformat()},
        HOY,
        CONTEXTO,
    )


def _rechazo(servicio: Servicio, actor: Actor, id_: int) -> tuple[int, str]:
    with pytest.raises(HTTPException) as error:
        servicio.aprobar(actor, id_, "QA D10", CONTEXTO)
    return error.value.status_code, causa(error.value)[0]


def _estado(motores, id_: int) -> str:
    with motores[1].connect() as conn:
        return conn.execute(
            text(
                "SELECT Estado FROM Seguridad.SolicitudAprobacion WHERE IdSolicitud=:id"
            ),
            {"id": id_},
        ).scalar_one()


def _valor(motores, dias: int) -> Any:
    with motores[0].connect() as conn:
        return general.valor(conn, OBJETIVO, HOY + timedelta(days=dias), "001")


def test_programar_una_bandera_sensible_exige_la_cola(servicio):
    """Con D10 el valor de la bandera solo entra por PAR-EDITAR (incluida la nueva)."""
    assert _solicitar(servicio, 5, TRANSFERENCIA) > 0


@pytest.mark.parametrize(
    ("actor", "esperado"),
    [
        (SOLICITANTE, (403, "APROBADOR_ES_SOLICITANTE")),
        (SUPERVISOR_SIN, (403, "SIN_PERMISO")),
        (ADMIN_SIN, (403, "SIN_PERMISO")),
        (SUPERVISOR_002, (404, "SOLICITUD_NO_ENCONTRADA")),
        (ADMIN_CAJERO_002, (404, "SOLICITUD_NO_ENCONTRADA")),
    ],
    ids=[
        "admin_propia",
        "supervisor_sin_permiso",
        "admin_sin_permiso",
        "supervisor_otra_agencia",
        "admin_cajero_sin_alcance",
    ],
)
def test_aprobador_no_autorizado_no_cambia_la_bandera(
    servicio, motores, actor, esperado
):
    id_ = _solicitar(servicio, 10)
    try:
        assert _rechazo(servicio, actor, id_) == esperado
        assert _estado(motores, id_) == "Pendiente"
        assert _valor(motores, 10) is False
    finally:
        servicio.resolver(SOLICITANTE, id_, "Cancelada", "QA D10", CONTEXTO)


@pytest.mark.parametrize(
    ("actor", "dias", "valor"),
    [(ADMIN_B, 20, True), (SUPERVISOR, 30, False)],
    ids=["otro_admin", "supervisor"],
)
def test_aprobador_autorizado_aplica_la_bandera(servicio, motores, actor, dias, valor):
    anterior = _valor(motores, dias)
    assert anterior is not valor
    id_ = _solicitar(servicio, dias, valor=str(valor).lower())
    assert servicio.aprobar(actor, id_, "QA D10", CONTEXTO)["estado"] == "Ejecutada"
    assert _valor(motores, dias) is valor
    assert _valor(motores, dias - 1) is anterior


def test_a_no_se_revierte_con_valores_aprobados(bases, servicio):
    coop, seg = bases
    antes = _definiciones(coop)
    # Procedimiento: antes de la constancia se resuelven las solicitudes en curso.
    for (id_,) in _consulta(
        seg,
        """SELECT IdSolicitud FROM Seguridad.SolicitudAprobacion
           WHERE EnCurso = 1 AND Estado = 'Pendiente' AND IdOrganizacion = ?""",
        ORG,
    ):
        servicio.resolver(SOLICITANTE, id_, "Cancelada", "QA D10: reversión", CONTEXTO)
    with pytest.raises(pyodbc.Error, match="5723[45]"), congelado(seg) as constancia:
        _ejecutar(coop, con_constancia(A_BAJADA, constancia))
    assert _definiciones(coop) == antes
