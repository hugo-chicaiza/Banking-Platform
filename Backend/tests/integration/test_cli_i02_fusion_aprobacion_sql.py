"""CLI-I02.3 (#933): alta y retiro de la operación de unir fichas en los catálogos de seguridad."""

import pyodbc
import pytest

from tests.integration import test_par_i03_migracion_sql as base
from tests.integration.test_cli_i02_union_enlaces_sql import aplicar

pytestmark = [
    base.pytestmark,
    pytest.mark.parametrize("laboratorio", base.PREVIAS[:1], indirect=True),
]
laboratorio = base.laboratorio

MIGRACION = base.BACKEND / "migrations/seguridad/202701011901_cli_i02_fusion_aprobacion"
# Como los crean 202611180800 y 202611191000
CATALOGOS = """
    CREATE TABLE Seguridad.TransaccionesInterfaz(
        CodigoTransaccion varchar(20) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        NombreTransaccion nvarchar(100) NOT NULL, Modulo varchar(30) NOT NULL,
        BaseObjetivo varchar(12) NOT NULL CHECK(BaseObjetivo IN ('cooperativa','seguridad')),
        RolesEjecucion nvarchar(300) NOT NULL
            CHECK(ISJSON(RolesEjecucion)=1 AND LEFT(LTRIM(RolesEjecucion),1)='['),
        PermisoAprobacion varchar(100) NOT NULL, EsSensible bit NOT NULL DEFAULT 1,
        Estado char(1) NOT NULL DEFAULT 'A' CHECK(Estado IN ('A','I')));
    CREATE TABLE Seguridad.SolicitudAprobacion(CodigoTransaccion varchar(20)
        COLLATE Latin1_General_100_BIN2 NOT NULL
        REFERENCES Seguridad.TransaccionesInterfaz(CodigoTransaccion));
    CREATE TABLE Auditoria.TipoEvento(
        CodigoEvento varchar(100) NOT NULL PRIMARY KEY, Modulo varchar(30) NOT NULL,
        Severidad varchar(12) NOT NULL
            CHECK(Severidad IN ('Informativo','Sensible','Seguridad')),
        EnTransaccion bit NOT NULL,
        Estado char(1) NOT NULL DEFAULT 'A');
    CREATE TABLE Auditoria.Bitacora(CodigoEvento varchar(100), NombreAccion varchar(100));
"""
ALTA = (
    [("cooperativa", '["ADMIN","ASESOR","SUPERVISOR"]', "clientes:aprobar", True, "A")],
    [("clientes", "Sensible", True, "A")],
)


@pytest.fixture
def bd(laboratorio: pyodbc.Connection) -> pyodbc.Connection:
    for esquema in ("Seguridad", "Auditoria"):
        laboratorio.execute(
            f"IF SCHEMA_ID('{esquema}') IS NULL EXEC('CREATE SCHEMA {esquema}')"
        )
    laboratorio.execute(CATALOGOS)
    laboratorio.execute(
        "CREATE VIEW Auditoria.vw_Bitacora AS "
        "SELECT CodigoEvento, NombreAccion FROM Auditoria.Bitacora"
    )
    # La base compartida del laboratorio trae aislamiento; SeguridadDB se prueba sin él y con él
    _aislamiento(laboratorio, "OFF")
    return laboratorio


def _aislamiento(conn: pyodbc.Connection, estado: str) -> None:
    for (politica,) in conn.execute(
        "SELECT QUOTENAME(SCHEMA_NAME(schema_id)) + '.' + QUOTENAME(name) "
        "FROM sys.security_policies"
    ).fetchall():
        conn.execute(f"ALTER SECURITY POLICY {politica} WITH (STATE = {estado})")


def _catalogos(conn: pyodbc.Connection) -> tuple[list[tuple], list[tuple]]:
    operacion = conn.execute(
        "SELECT BaseObjetivo, RolesEjecucion, PermisoAprobacion, EsSensible, Estado "
        "FROM Seguridad.TransaccionesInterfaz WHERE CodigoTransaccion = 'CLI-FUSION'"
    ).fetchall()
    evento = conn.execute(
        "SELECT Modulo, Severidad, EnTransaccion, Estado "
        "FROM Auditoria.TipoEvento WHERE CodigoEvento = 'CLI_FUSION'"
    ).fetchall()
    return [tuple(f) for f in operacion], [tuple(f) for f in evento]


def _estados(conn: pyodbc.Connection) -> list[str]:
    return [filas[0][-1] if filas else "" for filas in _catalogos(conn)]


def test_se_repite_sin_duplicar_y_sin_historial_se_retira(bd):
    aplicar(bd, MIGRACION)
    aplicar(bd, MIGRACION)
    assert _catalogos(bd) == ALTA
    aplicar(bd, MIGRACION, "down")
    aplicar(bd, MIGRACION, "down")
    assert _catalogos(bd) == ([], [])
    aplicar(bd, MIGRACION)
    assert _catalogos(bd) == ALTA


@pytest.mark.parametrize("columna", ["CodigoEvento", "NombreAccion"])
def test_con_historial_queda_inactiva_y_vuelve(bd, columna):
    aplicar(bd, MIGRACION)
    bd.execute("INSERT Seguridad.SolicitudAprobacion VALUES ('CLI-FUSION')")
    bd.execute(f"INSERT Auditoria.Bitacora ({columna}) VALUES ('CLI_FUSION')")
    aplicar(bd, MIGRACION, "down")
    assert _estados(bd) == ["I", "I"]
    aplicar(bd, MIGRACION)
    assert _catalogos(bd) == ALTA


def test_con_el_aislamiento_activo_no_borra_nada(bd):
    aplicar(bd, MIGRACION)
    _aislamiento(bd, "ON")
    activas = "SELECT COUNT(*) FROM sys.security_policies WHERE is_enabled = 1"
    assert bd.execute(activas).fetchval() > 0
    aplicar(bd, MIGRACION, "down")
    assert _estados(bd) == ["I", "I"]


@pytest.mark.parametrize("extension", ["up", "down"])
def test_se_niega_en_otra_base(bd, extension):
    aplicar(bd, MIGRACION)
    bd.execute(
        "EXEC sys.sp_set_session_context @key=N'migration_database',@value=N'Otra'"
    )
    with pytest.raises(pyodbc.Error, match="58459"):
        aplicar(bd, MIGRACION, extension)
    assert _catalogos(bd) == ALTA
