"""D10 · Guiones de configuración con las dos intercalaciones posibles de Parametros.Parametro.

El laboratorio tiene Clave y TipoDato en SQL_Latin1_General_CP1_CI_AS (predeterminado de
la base); la migración de estructura los declara Latin1_General_100_BIN2. El error 468 se
produce al compilar el lote, antes de cualquier THROW, así que basta ejecutar cada guion
para detectarlo. También comprueba que E7-02 y E7-05 ya no escriben banderas sensibles y
que su carga por acta solo sirve para la carga inicial. Copias desechables; nunca Azure.
"""

import os
import re
from collections.abc import Iterator
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pyodbc
import pytest

from tests.copias_sql import ODBC, conexion_migracion, copia_desechable, ejecutar_lote
from tests.integration.test_d10_sql_local import (
    A_SUBIDA,
    B_SUBIDA,
    E710,
    HOY,
    MIGRACIONES,
    RAIZ,
    SCRIPTS,
)

pytestmark = pytest.mark.skipif(
    os.getenv("E7_D10_SQL_LOCAL") != "1",
    reason="Requiere las bases E7 locales de laboratorio",
)

E702 = MIGRACIONES / "202612081700_e702_horario_caja.up.sql"
VERIFICACION = RAIZ / "scripts" / "sql" / "verificacion" / "d10_banderas_sensibles.sql"
BIN2 = """
ALTER TABLE Parametros.Parametro DROP CONSTRAINT CK_Parametro_Clave;
ALTER TABLE Parametros.Parametro DROP CONSTRAINT UQ_Parametro_Clave;
ALTER TABLE Parametros.Parametro ALTER COLUMN Clave varchar(60) COLLATE Latin1_General_100_BIN2 NOT NULL;
ALTER TABLE Parametros.Parametro ADD CONSTRAINT UQ_Parametro_Clave UNIQUE (Clave);
ALTER TABLE Parametros.Parametro ADD CONSTRAINT CK_Parametro_Clave
    CHECK (LEN(Clave) > 0 AND Clave NOT LIKE '%[^A-Z0-9_]%');
ALTER TABLE Parametros.Parametro DROP CONSTRAINT CK_Parametro_TipoDato;
ALTER TABLE Parametros.Parametro ALTER COLUMN TipoDato varchar(10) COLLATE Latin1_General_100_BIN2 NOT NULL;
ALTER TABLE Parametros.Parametro ADD CONSTRAINT CK_Parametro_TipoDato
    CHECK (TipoDato IN ('Entero','Decimal','Texto','Booleano','Hora','Lista'));
"""
DIAS = (
    "LUNES",
    "MARTES",
    "MIERCOLES",
    "JUEVES",
    "VIERNES",
    "SABADO",
    "DOMINGO",
    "FERIADO",
)


def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8-sig")


def _ejecutar(base: str, sql: str, contexto: dict[str, str] | None = None) -> None:
    with closing(conexion_migracion(base)) as conn:
        for clave, valor in (contexto or {}).items():
            conn.execute("EXEC sys.sp_set_session_context ?, ?", clave, valor)
        ejecutar_lote(conn, sql)


def _consulta(base: str, sql: str, *params: Any) -> list[tuple]:
    with closing(pyodbc.connect(ODBC + f"DATABASE={base}", autocommit=True)) as c:
        cursor = c.execute(sql, *params)
        return [tuple(r) for r in cursor.fetchall()] if cursor.description else []


def _con(sql: str, cambios: dict[str, str]) -> str:
    for antes, despues in cambios.items():
        assert sql.count(antes) == 1, antes
        sql = sql.replace(antes, despues)
    return sql


@pytest.fixture(scope="module", params=["CI_AS", "BIN2"])
def base(request) -> Iterator[str]:
    generador = copia_desechable("CooperativaDB_E7_Actual_Lab", "CooperativaDB_D10I")
    nombre = next(generador)
    try:
        for migracion in (E710, E702, A_SUBIDA, B_SUBIDA):
            _ejecutar(nombre, _leer(migracion))
        if request.param == "BIN2":
            _ejecutar(nombre, BIN2)
        colacion = _consulta(
            nombre,
            "SELECT collation_name FROM sys.columns WHERE object_id=OBJECT_ID('Parametros.Parametro') AND name='Clave'",
        )[0][0]
        assert colacion == (
            "Latin1_General_100_BIN2"
            if request.param == "BIN2"
            else "SQL_Latin1_General_CP1_CI_AS"
        )
        yield nombre
    finally:
        next(generador, None)


def _valores(base: str, patron: str) -> list[tuple]:
    return _consulta(
        base,
        """SELECT p.Clave, v.IdAgencia, v.Valor, v.VigenciaDesde, v.VigenciaHasta, v.Estado,
                  v.IdSolicitud
           FROM Parametros.ParametroValor v JOIN Parametros.Parametro p
             ON p.IdParametro = v.IdParametro
           WHERE p.Clave LIKE ? ORDER BY v.IdParametroValor""",
        patron,
    )


@pytest.mark.parametrize(
    ("guion", "contexto"),
    [
        ("configurar_azure_e703_deposito.sql", None),
        ("configurar_azure_e704_retiro.sql", None),
        ("configurar_e702_horarios.sql", None),
        ("configurar_e705_impuesto.sql", None),
        ("configurar_e710_aportes.sql", {"e710_aporte": "123456"}),
        (
            "configurar_e711_vent.sql",
            {
                "e711_procesamiento_envio": "000111",
                "e711_procesamiento_recepcion": "000222",
            },
        ),
        ("verificar_e702_horarios.sql", None),
        ("verificar_e705_impuesto.sql", None),
    ],
)
def test_guion_compila_sin_conflicto_de_intercalacion(base, guion, contexto):
    """Sin entradas, cada guion se detiene en una regla propia (o termina), nunca en 468."""
    sql = _leer(SCRIPTS / guion).replace(
        "IF DB_NAME() <> N'CooperativaDB'", "IF DB_NAME() <> DB_NAME()"
    )
    try:
        _ejecutar(base, sql, contexto)
    except pyodbc.Error as error:
        codigos = [int(c) for c in re.findall(r"\((\d+)\)", str(error))]
        assert codigos and all(c >= 50000 for c in codigos), str(error)


def test_verificacion_d10_de_solo_lectura(base):
    antes = _valores(base, "%")
    _ejecutar(base, _leer(VERIFICACION))
    assert _valores(base, "%") == antes


# --- E7-02: horarios -------------------------------------------------------------------

DESDE = HOY + timedelta(days=5)


def _e702(accion: str, extra: str = "", desde: str = "NULL") -> str:
    return _con(
        _leer(SCRIPTS / "configurar_e702_horarios.sql"),
        {
            "DECLARE @BaseDestino sysname = N'';": "DECLARE @BaseDestino sysname = DB_NAME();",
            "DECLARE @Confirmar bit = 0;": "DECLARE @Confirmar bit = 1;",
            "DECLARE @FechaActa date = NULL;": f"DECLARE @FechaActa date = '{HOY - timedelta(days=1):%Y%m%d}';",
            "DECLARE @Registra varchar(64) = NULL;": "DECLARE @Registra varchar(64) = 'user_qa_registra';",
            "DECLARE @Aprueba varchar(64) = NULL;": "DECLARE @Aprueba varchar(64) = 'user_qa_aprueba';",
            "DECLARE @Accion varchar(10) = '';": f"DECLARE @Accion varchar(10) = '{accion}';",
            "DECLARE @Desde date = NULL;": f"DECLARE @Desde date = {desde};",
            "/* ===== FIN ===== */": extra + "\n/* ===== FIN ===== */",
        },
    )


HORARIOS = "INSERT @Valores (Clave, IdAgencia, Valor, Desde) VALUES " + ", ".join(
    f"('CAJ_HORARIO_{d}', NULL, N'{'CERRADO' if d in ('DOMINGO', 'FERIADO') else '08:00-16:00'}', '{DESDE:%Y%m%d}')"
    for d in DIAS
)


def test_e702_rechaza_activar_y_apagar(base):
    antes = _valores(base, "FUNCION_CAJA_HORARIO")
    for accion in ("ACTIVAR", "APAGAR"):
        with pytest.raises(pyodbc.Error, match="D10: FUNCION_CAJA_HORARIO es sensible"):
            _ejecutar(
                base,
                _e702(
                    accion,
                    "INSERT @Agencias VALUES ('001');",
                    f"'{DESDE:%Y%m%d}'",
                ),
            )
    assert _valores(base, "FUNCION_CAJA_HORARIO") == antes


def test_e702_carga_inicial_una_vez_y_comprobar_sin_escribir(base):
    bandera = _valores(base, "FUNCION_CAJA_HORARIO")
    _ejecutar(base, _e702("CARGAR", HORARIOS))
    cargados = _valores(base, "CAJ[_]HORARIO[_]%")
    assert len(cargados) == 8
    assert all(f[6] is not None and f[6] < 0 for f in cargados), "aprobados por acta"

    with pytest.raises(pyodbc.Error, match="D10: ya hay un valor"):
        _ejecutar(base, _e702("CARGAR", HORARIOS))
    assert _valores(base, "CAJ[_]HORARIO[_]%") == cargados

    # COMPROBAR conserva las validaciones de ACTIVAR y no escribe nada.
    _ejecutar(
        base,
        _e702("COMPROBAR", "INSERT @Agencias VALUES ('001');", f"'{DESDE:%Y%m%d}'"),
    )
    with pytest.raises(pyodbc.Error, match="Faltan horarios vigentes y aprobados"):
        _ejecutar(
            base,
            _e702(
                "COMPROBAR",
                "INSERT @Agencias VALUES ('001');",
                f"'{DESDE - timedelta(days=1):%Y%m%d}'",
            ),
        )
    assert _valores(base, "CAJ[_]HORARIO[_]%") == cargados
    assert _valores(base, "FUNCION_CAJA_HORARIO") == bandera


def test_e702_carga_no_admite_la_bandera(base):
    with pytest.raises(pyodbc.Error, match="Solo se admiten claves CAJ_HORARIO_"):
        _ejecutar(
            base,
            _e702(
                "CARGAR",
                f"INSERT @Valores (Clave, IdAgencia, Valor, Desde) VALUES ('FUNCION_CAJA_HORARIO', '001', N'true', '{DESDE:%Y%m%d}');",
            ),
        )


# --- E7-05: impuesto ------------------------------------------------------------------


def _e705(accion: str, cambios: dict[str, str] | None = None) -> str:
    return _con(
        _leer(SCRIPTS / "configurar_e705_impuesto.sql"),
        {
            "DECLARE @BaseDestino sysname = N'';": "DECLARE @BaseDestino sysname = DB_NAME();",
            "DECLARE @Confirmar bit = 0;": "DECLARE @Confirmar bit = 1;",
            "DECLARE @FechaActa date = NULL;": f"DECLARE @FechaActa date = '{HOY - timedelta(days=1):%Y%m%d}';",
            "DECLARE @Registra varchar(64) = NULL;": "DECLARE @Registra varchar(64) = 'user_qa_registra';",
            "DECLARE @Aprueba varchar(64) = NULL;": "DECLARE @Aprueba varchar(64) = 'user_qa_aprueba';",
            "DECLARE @Accion varchar(10) = '';": f"DECLARE @Accion varchar(10) = '{accion}';",
        }
        | (cambios or {}),
    )


PORCENTAJE = {
    "DECLARE @Porcentaje nvarchar(10) = NULL;": "DECLARE @Porcentaje nvarchar(10) = N'15';",
    "DECLARE @PorcentajeDesde date = NULL;": f"DECLARE @PorcentajeDesde date = '{DESDE:%Y%m%d}';",
}


def test_e705_rechaza_activar_y_apagar(base):
    antes = _valores(base, "FUNCION_COMISION_IMPUESTO")
    for accion in ("ACTIVAR", "APAGAR"):
        with pytest.raises(
            pyodbc.Error, match="D10: FUNCION_COMISION_IMPUESTO es sensible"
        ):
            _ejecutar(
                base,
                _e705(
                    accion,
                    {
                        "DECLARE @Desde date = NULL;": f"DECLARE @Desde date = '{DESDE:%Y%m%d}';"
                    },
                ),
            )
    assert _valores(base, "FUNCION_COMISION_IMPUESTO") == antes


def test_e705_porcentaje_solo_carga_inicial_y_comprobar_sin_escribir(base):
    bandera = _valores(base, "FUNCION_COMISION_IMPUESTO")
    _ejecutar(base, _e705("CARGAR", PORCENTAJE))
    cargado = _valores(base, "TRX_IMPUESTO_COMISION_PORCENTAJE")
    assert [(f[2], f[3], f[6] < 0) for f in cargado] == [("15", DESDE, True)]

    with pytest.raises(pyodbc.Error, match="D10: ya hay un porcentaje cargado"):
        _ejecutar(base, _e705("CARGAR", PORCENTAJE))

    contable = _consulta(
        base,
        "SELECT MIN(Fecha) FROM Contabilidad.FechaContable WHERE Fecha > ? AND EsDiaContable = 1",
        DESDE,
    )[0][0]
    try:
        _ejecutar(
            base,
            _e705(
                "COMPROBAR",
                {
                    "DECLARE @Desde date = NULL;": f"DECLARE @Desde date = '{contable:%Y%m%d}';"
                },
            ),
        )
    except pyodbc.Error as error:
        # El laboratorio puede no tener tratamientos o plantilla: es una regla, no un 468.
        assert "57968" in str(error), str(error)
    assert _valores(base, "TRX_IMPUESTO_COMISION_PORCENTAJE") == cargado
    assert _valores(base, "FUNCION_COMISION_IMPUESTO") == bandera
