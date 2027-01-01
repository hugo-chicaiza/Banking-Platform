"""CLI-I02.3 (#933): los enlaces acompañan a la cuenta y a la declaración que cambian de ficha.

Migración real sobre una base desechable con dos cooperativas y su aislamiento activo.
"""

import re
from dataclasses import dataclass

import pyodbc
import pytest

from scripts.generar_aislamiento import politicas
from tests.integration import test_par_i03_migracion_sql as base

pytestmark = [
    base.pytestmark,
    pytest.mark.parametrize("laboratorio", base.PREVIAS[:1], indirect=True),
]
laboratorio = base.laboratorio

ESTRUCTURA = base.BACKEND / "tests/sql/cli_i02_fusion.sql"
IDENTIDAD = base.MIGRACION.with_name("202612301300_cli_i02_identidad_fusiones")
GARANTES = base.MIGRACION.with_name("202612301301_cli_i02_garantes_ficha")
ENLACES = base.MIGRACION.with_name("202701011900_cli_i02_union_enlaces")
MARCAS = {
    "@entidad@": """IdEntidad smallint NOT NULL
        DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')))""",
    "@cliente@": """FOREIGN KEY (IdCliente, IdEntidad)
        REFERENCES Clientes.Cliente (IdCliente, IdEntidad)""",
}
CAMBIAN = (
    "FK_AbsorcionNumero_Cuenta",
    "FK_CreditoDesembolso_CuentaCliente",
    "FK_CreditoDesembolso_Solicitud",
    "FK_CreditoSolicitud_BuroCliente",
    "FK_CreditoSolicitud_SituacionCliente",
    "FK_Tarjeta_CuentaCliente",
)
CON_CLIENTE = "FK_CreditoDesembolso_Solicitud", "FK_CreditoSolicitud_BuroCliente"
FICHA = """
    SET NOCOUNT ON;
    DECLARE @documento varchar(13) = ?, @cliente int, @cuenta int, @situacion bigint,
        @reporte bigint, @solicitud bigint, @tarjeta int, @desembolso bigint;
    INSERT Clientes.Cliente (Identificacion, Nombres, Apellidos, FechaNacimiento, Email, Estado)
    VALUES (@documento, 'PRUEBA', 'FICHA', '19900101', CONCAT(@documento, '@prueba.invalid'), 'Activo');
    SET @cliente = SCOPE_IDENTITY();
    INSERT Cuentas.Cuenta (NumeroCuenta, IdCliente, Saldo) VALUES (@documento, @cliente, 25);
    SET @cuenta = SCOPE_IDENTITY();
    INSERT Tarjeta.Tarjeta (IdCliente, IdCuenta) VALUES (@cliente, @cuenta);
    SET @tarjeta = SCOPE_IDENTITY();
    INSERT Credito.SituacionFinanciera (IdCliente) VALUES (@cliente);
    SET @situacion = SCOPE_IDENTITY();
    INSERT Credito.ReporteBuro (IdCliente) VALUES (@cliente);
    SET @reporte = SCOPE_IDENTITY();
    INSERT Credito.CreditoSolicitud (IdCliente, IdSituacion, IdReporteBuro, Estado, FechaResolucion)
    VALUES (@cliente, @situacion, @reporte, 'APROBADA', SYSUTCDATETIME());
    SET @solicitud = SCOPE_IDENTITY();
    INSERT Credito.CreditoDesembolso (IdCliente, IdCuentaDesembolso, IdSolicitud, Estado, FechaDesembolso)
    VALUES (@cliente, @cuenta, @solicitud, 'DESEMBOLSADO', SYSUTCDATETIME());
    SET @desembolso = SCOPE_IDENTITY();
    INSERT Credito.Credito (NumeroCredito, IdSolicitud, IdCliente, IdCuentaDesembolso)
    VALUES (@documento, @solicitud, @cliente, @cuenta);
    UPDATE Credito.CreditoSolicitud SET Estado = 'DESEMBOLSADA' WHERE IdSolicitud = @solicitud;
    SELECT @cliente, @cuenta, @tarjeta, @situacion, @reporte, @solicitud, @desembolso;
"""
MOVER = """
    SET NOCOUNT ON;
    DECLARE @principal int = ?, @repetida int = ?;
    UPDATE Cuentas.Cuenta SET IdCliente = @principal WHERE IdCliente = @repetida;
    UPDATE Credito.SituacionFinanciera SET EsVigente = 0, IdCliente = @principal
    WHERE IdCliente = @repetida;
"""


@dataclass(frozen=True)
class Ficha:
    cliente: int
    cuenta: int
    tarjeta: int
    situacion: int
    reporte: int
    solicitud: int
    desembolso: int


def aplicar(conn: pyodbc.Connection, migracion, extension: str = "up") -> None:
    """Hasta el último resultado, como el ejecutor: un error puede venir después de un aviso."""
    archivo = migracion.with_suffix(f".{extension}.sql")
    cursor = conn.execute(archivo.read_text(encoding="utf-8"))
    while cursor.nextset():
        pass


def estructura(conn: pyodbc.Connection) -> None:
    """Las tablas que toca la unión, su aislamiento y las migraciones anteriores a ésta."""
    texto = ESTRUCTURA.read_text(encoding="utf-8")
    for marca, valor in MARCAS.items():
        texto = texto.replace(marca, valor)
    tablas = [
        t for t in re.findall(r"CREATE TABLE (\w+)\.(\w+)", texto) if t[0] != "Catalogo"
    ]
    conn.execute("SET NOCOUNT ON")
    for esquema in dict.fromkeys(["Catalogo", *(e for e, _ in tablas)]):
        if esquema != "Parametros":
            conn.execute(f"CREATE SCHEMA {esquema}")
    for lote in re.split(r"(?m)^GO\s*$", texto):
        if lote.strip():
            conn.execute(lote)
    propias = [
        {"esquema": e, "tabla": t, "grupo": "Propia", "tipo": "smallint"}
        for e, t in tablas
        if e != "Parametros"
    ]
    archivos = politicas(propias)
    for esquema in dict.fromkeys(p["esquema"] for p in propias):
        conn.execute(archivos[f"10_politica_{esquema}.up.sql"])
        conn.execute(archivos[f"activar_{esquema}.sql"])
        conn.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON SCHEMA::{esquema} TO multientidad_aplicacion"
        )
    conn.execute("""
        ALTER SECURITY POLICY Aislamiento.Entidad_Parametros
            ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Parametros.LimiteOperacion,
            ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Parametros.LimiteOperacion;
        GRANT SELECT, INSERT, UPDATE, DELETE ON SCHEMA::Parametros TO multientidad_aplicacion;
        GRANT SELECT ON SCHEMA::Catalogo TO multientidad_aplicacion;
    """)
    base._entidad(conn, 41)
    for migracion in (IDENTIDAD, GARANTES):
        aplicar(conn, migracion)


def ficha(conn: pyodbc.Connection, documento: str, entidad: int = 41) -> Ficha:
    """Una persona con cuenta, tarjeta y un crédito ya desembolsado."""
    base._entidad(conn, entidad)
    fila = conn.execute(FICHA, documento).fetchone()
    assert fila is not None
    return Ficha(*fila)


def _enlaces(conn: pyodbc.Connection) -> dict[str, tuple]:
    """Columnas, acción y si la base confía en cada uno de los seis."""
    filas = conn.execute(
        """
        SELECT f.name, f.update_referential_action_desc AS Accion,
            CONVERT(int, f.is_disabled) + CONVERT(int, f.is_not_trusted) AS Dudas,
            STRING_AGG(CONCAT(COL_NAME(c.parent_object_id, c.parent_column_id), '>',
                COL_NAME(c.referenced_object_id, c.referenced_column_id)), ',')
                WITHIN GROUP (ORDER BY COL_NAME(c.parent_object_id, c.parent_column_id)) AS Pares
        FROM sys.foreign_keys AS f
        JOIN sys.foreign_key_columns AS c ON c.constraint_object_id = f.object_id
        WHERE f.name IN (?, ?, ?, ?, ?, ?)
        GROUP BY f.name, f.update_referential_action_desc, f.is_disabled, f.is_not_trusted
        """,
        *CAMBIAN,
    ).fetchall()
    assert len(filas) == len(CAMBIAN)
    return {f.name: (f.Accion, f.Dudas, f.Pares) for f in filas}


def _reglas(conn: pyodbc.Connection) -> str:
    return conn.execute(
        "SELECT OBJECT_DEFINITION(OBJECT_ID('Credito.trg_CreditoDesembolso_Reglas'))"
    ).fetchval()


def _titulares(conn: pyodbc.Connection, f: Ficha) -> dict[str, int]:
    fila = conn.execute(
        """
        SELECT
            (SELECT IdCliente FROM Cuentas.Cuenta WHERE IdCuenta = ?) AS cuenta,
            (SELECT IdCliente FROM Tarjeta.Tarjeta WHERE IdTarjeta = ?) AS tarjeta,
            (SELECT IdCliente FROM Credito.SituacionFinanciera WHERE IdSituacion = ?) AS situacion,
            (SELECT IdCliente FROM Credito.CreditoSolicitud WHERE IdSolicitud = ?) AS solicitud,
            (SELECT IdCliente FROM Credito.CreditoDesembolso WHERE IdDesembolso = ?) AS desembolso,
            (SELECT IdCliente FROM Credito.ReporteBuro WHERE IdReporte = ?) AS reporte
        """,
        f.cuenta,
        f.tarjeta,
        f.situacion,
        f.solicitud,
        f.desembolso,
        f.reporte,
    ).fetchone()
    assert fila is not None
    return dict(zip([c[0] for c in fila.cursor_description], fila, strict=True))


@pytest.fixture
def bd(laboratorio: pyodbc.Connection) -> pyodbc.Connection:
    estructura(laboratorio)
    return laboratorio


def test_repetirla_y_revertirla_deja_todo_como_estaba(bd):
    for entidad in (41, 42):
        ficha(bd, "0100000001", entidad)
    base._entidad(bd, None)
    antes, reglas = _enlaces(bd), _reglas(bd)

    aplicar(bd, ENLACES)
    despues, con_salida = _enlaces(bd), _reglas(bd)
    assert {n for n, e in despues.items() if e[0] == "CASCADE"} == {
        n for n in CAMBIAN if n not in CON_CLIENTE
    }
    assert all("IdCliente" not in despues[n][2] for n in CON_CLIENTE)
    assert all(e[1] == 0 for e in despues.values())
    assert con_salida.count("CLI-I02.3 inicio") == 1

    aplicar(bd, ENLACES)
    assert (_enlaces(bd), _reglas(bd)) == (despues, con_salida)

    aplicar(bd, ENLACES, "down")
    assert (_enlaces(bd), _reglas(bd)) == (antes, reglas)
    nuevos = "SELECT COUNT(*) FROM sys.triggers WHERE name LIKE 'trg_Credito%Titular%'"
    assert bd.execute(nuevos).fetchval() == 0

    aplicar(bd, ENLACES)
    assert (_enlaces(bd), _reglas(bd)) == (despues, con_salida)
    assert bd.execute(nuevos).fetchval() == 2


@pytest.mark.parametrize("previo", ["\r\n\t  ", "\n\n", ""])
def test_reconoce_el_disparador_aunque_empiece_con_saltos_de_linea(bd, previo):
    texto = _reglas(bd).strip()
    bd.execute("DROP TRIGGER Credito.trg_CreditoDesembolso_Reglas")
    bd.execute(previo + texto)
    assert _reglas(bd).startswith(previo + "CREATE")
    aplicar(bd, ENLACES)
    assert "CLI-I02.3 inicio" in _reglas(bd)


def test_un_enlace_distinto_detiene_la_migracion_sin_cambiar_nada(bd):
    bd.execute("""
        ALTER TABLE Tarjeta.Tarjeta DROP CONSTRAINT FK_Tarjeta_CuentaCliente;
        ALTER TABLE Tarjeta.Tarjeta ADD CONSTRAINT FK_Tarjeta_CuentaCliente
            FOREIGN KEY (IdCuenta, IdEntidad) REFERENCES Cuentas.Cuenta (IdCuenta, IdEntidad);
    """)
    antes, reglas = _enlaces(bd), _reglas(bd)
    with pytest.raises(pyodbc.Error, match="58454"):
        aplicar(bd, ENLACES)
    assert (_enlaces(bd), _reglas(bd)) == (antes, reglas)


def test_sin_el_disparador_de_reglas_no_cambia_nada(bd):
    antes = _enlaces(bd)
    bd.execute("DROP TRIGGER Credito.trg_CreditoDesembolso_Reglas")
    with pytest.raises(pyodbc.Error, match="58455"):
        aplicar(bd, ENLACES)
    assert _enlaces(bd) == antes


def test_la_cuenta_y_la_declaracion_llevan_consigo_lo_que_depende_de_ellas(bd):
    principal, repetida = ficha(bd, "0100000001"), ficha(bd, "0100000002")
    ajena = ficha(bd, "0100000002", 42)
    aplicar(bd, ENLACES)
    base._entidad(bd, 41)
    bd.execute(MOVER, principal.cliente, repetida.cliente)

    # El reporte de buró se queda en la ficha cerrada
    assert _titulares(bd, repetida) == {
        **dict.fromkeys(
            ("cuenta", "tarjeta", "situacion", "solicitud", "desembolso"),
            principal.cliente,
        ),
        "reporte": repetida.cliente,
    }
    estados = """
        SELECT s.Estado, d.Estado FROM Credito.CreditoSolicitud AS s
        JOIN Credito.CreditoDesembolso AS d ON d.IdSolicitud = s.IdSolicitud
        WHERE s.IdSolicitud = ?
    """
    assert tuple(bd.execute(estados, repetida.solicitud).fetchone()) == (
        "DESEMBOLSADA",
        "DESEMBOLSADO",
    )
    base._entidad(bd, 42)
    assert set(_titulares(bd, ajena).values()) == {ajena.cliente}


def test_unida_la_ficha_las_reglas_del_desembolso_siguen_valiendo(bd):
    principal, repetida = ficha(bd, "0100000001"), ficha(bd, "0100000002")
    aplicar(bd, ENLACES)
    bd.execute(MOVER, principal.cliente, repetida.cliente)
    for cambio in (
        "Estado = 'PENDIENTE'",
        "MontoDesembolsado = 900",
        "FechaDesembolso = SYSUTCDATETIME()",
        "IdCliente = IdCliente",
    ):
        with pytest.raises(pyodbc.Error, match="55005"):
            bd.execute(
                f"UPDATE Credito.CreditoDesembolso SET {cambio} WHERE IdDesembolso = ?",
                repetida.desembolso,
            )
    # Otro reporte o la tarjeta de otro titular tampoco entran
    with pytest.raises(pyodbc.IntegrityError, match="FK_Tarjeta_CuentaCliente"):
        bd.execute(
            "INSERT Tarjeta.Tarjeta (IdCliente, IdCuenta) VALUES (?, ?)",
            repetida.cliente,
            repetida.cuenta,
        )


def test_una_solicitud_o_un_desembolso_nuevos_no_mezclan_clientes(bd):
    una, otra = ficha(bd, "0100000001"), ficha(bd, "0100000002")
    aplicar(bd, ENLACES)
    solicitud = """
        SET NOCOUNT ON;
        INSERT Credito.CreditoSolicitud (IdCliente, IdSituacion, IdReporteBuro, Estado, FechaResolucion)
        VALUES (?, ?, ?, 'APROBADA', SYSUTCDATETIME());
        SELECT CONVERT(bigint, SCOPE_IDENTITY());
    """
    with pytest.raises(pyodbc.Error, match="58456"):
        bd.execute(solicitud, una.cliente, una.situacion, otra.reporte)
    with pytest.raises(pyodbc.Error, match="58456"):
        bd.execute(
            "UPDATE Credito.CreditoSolicitud SET IdReporteBuro = ? WHERE IdSolicitud = ?",
            otra.reporte,
            una.solicitud,
        )
    nueva = bd.execute(solicitud, una.cliente, una.situacion, una.reporte).fetchval()

    desembolso = """
        INSERT Credito.CreditoDesembolso (IdCliente, IdCuentaDesembolso, IdSolicitud) VALUES (?, ?, ?)
    """
    with pytest.raises(pyodbc.Error, match="58457"):
        bd.execute(desembolso, otra.cliente, otra.cuenta, nueva)
    bd.execute(desembolso, una.cliente, una.cuenta, nueva)


def test_con_fichas_unidas_la_reversion_no_cambia_nada(bd):
    principal, repetida = ficha(bd, "0100000001"), ficha(bd, "0100000002")
    aplicar(bd, ENLACES)
    bd.execute(MOVER, principal.cliente, repetida.cliente)
    antes, reglas = _enlaces(bd), _reglas(bd)
    # Quien revierte no trabaja en ninguna cooperativa
    base._entidad(bd, None)
    with pytest.raises(pyodbc.Error, match="58458"):
        aplicar(bd, ENLACES, "down")
    assert (_enlaces(bd), _reglas(bd)) == (antes, reglas)


def test_mientras_se_unen_dos_fichas_la_otra_cooperativa_sigue_trabajando(bd):
    principal, repetida = ficha(bd, "0100000001"), ficha(bd, "0100000002")
    ajena = ficha(bd, "0100000003", 42)
    aplicar(bd, ENLACES)
    nombre = bd.execute("SELECT DB_NAME()").fetchval()
    with base._conectar(nombre) as union, base._conectar(nombre) as otra:
        union.autocommit = False
        base._entidad(union, 41)
        union.execute(MOVER, principal.cliente, repetida.cliente)

        base._entidad(otra, 42)
        otra.execute("SET LOCK_TIMEOUT 1500")
        assert _titulares(otra, ajena)["cuenta"] == ajena.cliente
        otra.execute(
            "UPDATE Cuentas.Cuenta SET Saldo = Saldo + 1 WHERE IdCuenta = ?",
            ajena.cuenta,
        )
        otra.execute(
            "INSERT Tarjeta.Tarjeta (IdCliente, IdCuenta) VALUES (?, ?)",
            ajena.cliente,
            ajena.cuenta,
        )
        union.rollback()
