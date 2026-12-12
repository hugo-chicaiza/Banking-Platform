"""D10 · Guiones de configuración con las dos intercalaciones posibles de Parametros.Parametro.

El laboratorio tiene Clave y TipoDato en SQL_Latin1_General_CP1_CI_AS (predeterminado de
la base); la migración de estructura los declara Latin1_General_100_BIN2. El error 468 se
produce al compilar el lote, antes de cualquier THROW, así que basta ejecutar cada guion
para detectarlo. También comprueba que E7-02 y E7-05 ya no escriben banderas sensibles y
que su carga por acta solo sirve para la carga inicial: no sustituye ni reemplaza valores
(tampoco cancelados), no programa cambios, no cancela, deja el evento con el acta y las
dos personas, y es segura ante ejecuciones repetidas y simultáneas. Copias desechables;
nunca Azure.
"""

import json
import os
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pyodbc
import pytest

from app.modules.aprobaciones.congelacion import congelar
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
def bases(request) -> Iterator[tuple[str, str]]:
    """La base migrada de las pruebas y un molde intacto de ella para las copias frescas."""
    generador = copia_desechable("CooperativaDB_E7_Actual_Lab", "CooperativaDB_D10I")
    nombre = next(generador)
    molde: Iterator[str] | None = None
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
        molde = copia_desechable(nombre, "CooperativaDB_D10M")
        yield nombre, next(molde)
    finally:
        if molde is not None:
            next(molde, None)
        next(generador, None)


@pytest.fixture(scope="module")
def base(bases: tuple[str, str]) -> str:
    return bases[0]


@pytest.fixture
def fresca(bases: tuple[str, str]) -> Iterator[str]:
    """Copia propia del molde recién migrado: cada prueba de carga inicial empieza sin cargas."""
    generador = copia_desechable(bases[1], "CooperativaDB_D10F")
    nombre = next(generador)
    try:
        yield nombre
    finally:
        next(generador, None)


def _todos(base: str) -> list[tuple]:
    """Todas las filas de valores y tratamientos, para ver que una carga no toca las que ya había."""
    return _consulta(
        base,
        """SELECT 'V', IdParametroValor, IdParametro, IdAgencia, Valor, VigenciaDesde,
                  VigenciaHasta, Estado, IdSolicitud, IdValorAnterior, VigenciaHastaAnterior
           FROM Parametros.ParametroValor
           UNION ALL
           SELECT 'T', IdComisionImpuesto, IdComision, NULL, Tratamiento, VigenciaDesde,
                  VigenciaHasta, NULL, IdSolicitud, NULL, NULL
           FROM Transacciones.ComisionImpuesto
           ORDER BY 1, 2""",
    )


def _eventos(base: str) -> list[dict[str, Any]]:
    filas = _consulta(
        base,
        """SELECT Contenido FROM Auditoria.EventoPendiente
           WHERE CodigoEvento = 'PAR_VALOR_REGISTRADO' AND Enviado = 0
             AND JSON_VALUE(Contenido, '$.canal') = 'SSMS_ACTA'""",
    )
    return [json.loads(f[0]) for f in filas]


def _simultaneas(base: str, sql: str) -> list[str]:
    """Dos ejecuciones a la vez del mismo guion: devuelve 'ok' o el error de cada una."""
    salida: list[str] = []
    barrera = threading.Barrier(2)

    def correr() -> None:
        with closing(conexion_migracion(base)) as conn:
            barrera.wait()
            try:
                ejecutar_lote(conn, sql)
                salida.append("ok")
            except pyodbc.Error as error:
                salida.append(str(error))

    hilos = [threading.Thread(target=correr) for _ in range(2)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    return salida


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

    with pytest.raises(pyodbc.Error, match="D10: esa clave ya tuvo un valor"):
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
    with pytest.raises(
        pyodbc.Error, match="Solo se admiten las nueve claves CAJ_HORARIO_"
    ):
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

    with pytest.raises(pyodbc.Error, match="D10: el porcentaje ya tuvo un valor"):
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


# --- Carga inicial por acta (D10) -------------------------------------------------------


def _sin_cambios(antes: list[tuple], despues: list[tuple]) -> list[tuple]:
    """Las filas que ya había siguen idénticas; devuelve las nuevas."""
    previas = {f[:2]: f for f in antes}
    assert [f for f in despues if f[:2] in previas] == antes
    return [f for f in despues if f[:2] not in previas]


def _rechaza(base: str, sql: str, mensaje: str) -> None:
    antes = _todos(base)
    with pytest.raises(pyodbc.Error, match=mensaje):
        _ejecutar(base, sql)
    assert _todos(base) == antes


def _cancelar_todo(base: str, clave: str) -> None:
    """Deja la clave como la deja PAR-CANCELAR: filas en C, sin borrar nada."""
    _ejecutar(
        base,
        f"""UPDATE v SET Estado = 'C' FROM Parametros.ParametroValor v
            JOIN Parametros.Parametro p ON p.IdParametro = v.IdParametro
            WHERE p.Clave = '{clave}'""",
    )


def _horario(clave: str, agencia: str | None, desde: Any = DESDE) -> str:
    alcance = "NULL" if agencia is None else f"'{agencia}'"
    return (
        "INSERT @Valores (Clave, IdAgencia, Valor, Desde) VALUES "
        f"('{clave}', {alcance}, N'08:00-12:00', '{desde:%Y%m%d}');"
    )


def test_e702_carga_no_sustituye_un_valor_ni_reemplaza_uno_cancelado(fresca):
    _ejecutar(fresca, _e702("CARGAR", HORARIOS))
    # Ni en el mismo alcance ni encima del institucional (horario propio de agencia).
    for agencia in (None, "001"):
        _rechaza(
            fresca,
            _e702("CARGAR", _horario("CAJ_HORARIO_LUNES", agencia)),
            "D10: esa clave ya tuvo un valor",
        )
    # Tampoco reemplaza lo que PAR-CANCELAR dejó cancelado.
    _cancelar_todo(fresca, "CAJ_HORARIO_LUNES")
    _rechaza(
        fresca,
        _e702("CARGAR", _horario("CAJ_HORARIO_LUNES", None)),
        "D10: esa clave ya tuvo un valor",
    )


def test_e702_carga_solo_futura_sin_bandera_y_sin_tocar_lo_existente(fresca):
    _rechaza(
        fresca,
        _e702("CARGAR", _horario("CAJ_HORARIO_LUNES", None, HOY)),
        "deben empezar después de hoy",
    )
    for clave in ("FUNCION_CAJA_HORARIO", "CAJ_HORARIO_OTRA", "FUNCION_CAJA_DEPOSITO"):
        _rechaza(
            fresca,
            _e702("CARGAR", _horario(clave, "001")),
            "Solo se admiten las nueve claves CAJ_HORARIO_",
        )
    antes = _todos(fresca)
    _ejecutar(fresca, _e702("CARGAR", HORARIOS))
    nuevas = _sin_cambios(antes, _todos(fresca))
    # Solo filas nuevas, activas, futuras, sin cadena previa y aprobadas por acta.
    assert len(nuevas) == 8
    assert all(
        f[5] == DESDE and f[6] is None and f[7] == "A" and f[8] < 0 and f[9] is None
        for f in nuevas
    )


def _comprobar_eventos(
    eventos: list[dict[str, Any]], tabla: str, filas: list[tuple]
) -> None:
    assert sorted(e["idSolicitud"] for e in eventos) == sorted(f[8] for f in filas)
    for evento in eventos:
        congelar(evento)  # el relevo lo acepta
        assert (evento["codigo"], evento["sujeto"], evento["resultado"]) == (
            "PAR_VALOR_REGISTRADO",
            "user_qa_registra",
            "Exitoso",
        )
        assert evento["tablaAfectada"] == evento["tipoObjetivo"] == tabla
        assert evento["correlacion"] and evento["idObjetivo"]
        cambios = evento["cambios"]
        assert cambios["acta"] == f"{HOY - timedelta(days=1):%Y-%m-%d}"
        assert (cambios["solicitante"], cambios["aprobador"]) == (
            "user_qa_registra",
            "user_qa_aprueba",
        )
        assert cambios["antes"] == []
        assert [d["IdSolicitud"] for d in cambios["despues"]] == [evento["idSolicitud"]]


def test_e702_carga_deja_el_evento_con_el_acta_y_las_dos_personas(fresca):
    antes = _todos(fresca)
    _ejecutar(fresca, _e702("CARGAR", HORARIOS))
    nuevas = _sin_cambios(antes, _todos(fresca))
    eventos = _eventos(fresca)
    _comprobar_eventos(eventos, "Parametros.Parametro", nuevas)
    assert {e["idObjetivo"] for e in eventos} == {f"CAJ_HORARIO_{d}" for d in DIAS}


def _una_gana(base: str, sql: str, mensaje: str, contar: Callable[[], int]) -> None:
    resultados = _simultaneas(base, sql)
    assert sorted(r == "ok" for r in resultados) == [False, True], resultados
    assert mensaje in next(r for r in resultados if r != "ok")
    assert contar() == 1


def test_e702_carga_simultanea_solo_una_vez(fresca):
    _una_gana(
        fresca,
        _e702("CARGAR", HORARIOS),
        "D10: esa clave ya tuvo un valor",
        lambda: len(_valores(fresca, "CAJ[_]HORARIO[_]LUNES")),
    )
    assert len(_valores(fresca, "CAJ[_]HORARIO[_]%")) == 8
    assert len(_eventos(fresca)) == 8


def _comision_sin_tratamiento(base: str) -> tuple[int, str]:
    filas = _consulta(
        base,
        """SELECT TOP (1) c.IdComision, c.CodigoComision FROM Transacciones.Comisiones c
           WHERE c.Estado = 'A' AND NOT EXISTS (
               SELECT 1 FROM Transacciones.ComisionImpuesto i WHERE i.IdComision = c.IdComision)
           ORDER BY c.IdComision""",
    )
    if not filas:
        pytest.skip("El laboratorio no tiene una comisión activa sin tratamiento.")
    return filas[0][0], filas[0][1]


def test_e705_carga_inicial_no_sustituye_ni_reemplaza_y_deja_eventos(fresca):
    comision, codigo = _comision_sin_tratamiento(fresca)
    tratamiento = {
        "/* ===== FIN ===== */": (
            f"INSERT @Tratamientos VALUES ({comision}, '{codigo}', 'EXENTA', NULL, '{DESDE:%Y%m%d}');"
            "\n/* ===== FIN ===== */"
        )
    }
    bandera = _valores(fresca, "FUNCION_COMISION_IMPUESTO")
    antes = _todos(fresca)
    _ejecutar(fresca, _e705("CARGAR", PORCENTAJE | tratamiento))
    nuevas = _sin_cambios(antes, _todos(fresca))
    assert sorted(f[0] for f in nuevas) == ["T", "V"]
    assert all(f[5] == DESDE and f[6] is None and f[8] < 0 for f in nuevas)
    eventos = _eventos(fresca)
    _comprobar_eventos(
        [e for e in eventos if e["tablaAfectada"] == "Parametros.Parametro"],
        "Parametros.Parametro",
        [f for f in nuevas if f[0] == "V"],
    )
    _comprobar_eventos(
        [e for e in eventos if e["tablaAfectada"] == "Transacciones.ComisionImpuesto"],
        "Transacciones.ComisionImpuesto",
        [f for f in nuevas if f[0] == "T"],
    )
    # Repetir no sustituye; un porcentaje cancelado tampoco se reemplaza por acta.
    _rechaza(
        fresca, _e705("CARGAR", tratamiento), "D10: la comisión ya tiene tratamiento"
    )
    _rechaza(fresca, _e705("CARGAR", PORCENTAJE), "D10: el porcentaje ya tuvo un valor")
    _cancelar_todo(fresca, "TRX_IMPUESTO_COMISION_PORCENTAJE")
    _rechaza(fresca, _e705("CARGAR", PORCENTAJE), "D10: el porcentaje ya tuvo un valor")
    assert _valores(fresca, "FUNCION_COMISION_IMPUESTO") == bandera


def test_e705_carga_simultanea_solo_una_vez(fresca):
    _una_gana(
        fresca,
        _e705("CARGAR", PORCENTAJE),
        "D10: el porcentaje ya tuvo un valor",
        lambda: len(_valores(fresca, "TRX_IMPUESTO_COMISION_PORCENTAJE")),
    )
    assert len(_eventos(fresca)) == 1


def test_e702_carga_espera_a_la_aplicacion_e008_y_no_duplica(fresca):
    """Una PAR-EDITAR aprobada aplica el primer valor mientras alguien ejecuta CARGAR."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    from app.modules.parametros import general

    motor = create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(ODBC + f"DATABASE={fresca}"),
        poolclass=NullPool,
    )
    resultado: list[str] = []

    def cargar() -> None:
        try:
            _ejecutar(fresca, _e702("CARGAR", HORARIOS))
            resultado.append("ok")
        except pyodbc.Error as error:
            resultado.append(str(error))

    hilo = threading.Thread(target=cargar)
    with motor.connect() as conn:
        # Como el manejador de PAR-EDITAR: bloquea la definición y programa el valor.
        general.definicion(conn, "CAJ_HORARIO_LUNES", bloquear=True)
        general.programar(
            conn,
            "CAJ_HORARIO_LUNES",
            "08:00-12:00",
            DESDE,
            actor="user_qa_api",
            solicitud=987654,
        )
        hilo.start()
        hilo.join(timeout=3)
        assert hilo.is_alive(), "CARGAR debe esperar a la transacción de E0-08"
        conn.commit()
    hilo.join()
    motor.dispose()
    assert len(resultado) == 1 and "D10: esa clave ya tuvo un valor" in resultado[0]
    assert [(f[2], f[6]) for f in _valores(fresca, "CAJ[_]HORARIO[_]%")] == [
        ("08:00-12:00", 987654)
    ]
    assert _eventos(fresca) == []
