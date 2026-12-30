"""CLI-I02.1 (#931): identidad única por cooperativa, garantes con ficha y fichas unidas.

Migraciones reales sobre una base desechable con dos cooperativas y su aislamiento activo.
"""

import pyodbc
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from scripts.generar_aislamiento import politicas
from tests.integration import test_par_i03_calculo_sql as calculo
from tests.integration import test_par_i03_migracion_sql as base

pytestmark = [
    base.pytestmark,
    pytest.mark.parametrize("laboratorio", base.PREVIAS[:1], indirect=True),
]
laboratorio = base.laboratorio

FUSIONES = base.MIGRACION.with_name("202612301300_cli_i02_identidad_fusiones")
ENLACE = base.MIGRACION.with_name("202612301301_cli_i02_garantes_ficha")
VERIFICADOR = base.VERIFICADOR.with_name("verificar_cli_i02.sql")
# Como quedaron en 202611271500, antes de separar las cooperativas
SIN_ENTIDAD = """
    CREATE UNIQUE INDEX UX_ClienteDocumento_Pasaporte
        ON Clientes.ClienteDocumento(TipoDocumento, CodigoPaisEmision, Numero)
        WHERE TipoDocumento = 'PAS';
    CREATE UNIQUE INDEX UX_ClienteDocumento_Numero
        ON Clientes.ClienteDocumento(TipoDocumento, Numero) WHERE TipoDocumento <> 'PAS';
    CREATE UNIQUE INDEX UX_ClienteDocumento_Principal
        ON Clientes.ClienteDocumento(IdCliente) WHERE Principal = 1;
"""
CON_ENTIDAD = SIN_ENTIDAD.replace("ClienteDocumento(", "ClienteDocumento(IdEntidad, ")
COLUMNAS = {
    "UX_ClienteDocumento_Numero": "IdEntidad, TipoDocumento, Numero",
    "UX_ClienteDocumento_Pasaporte": "IdEntidad, TipoDocumento, CodigoPaisEmision, Numero",
    "UX_ClienteDocumento_Principal": "IdEntidad, IdCliente",
}
DOCUMENTO = """
    INSERT Clientes.ClienteDocumento (IdEntidad, IdCliente, TipoDocumento, Numero, CodigoPaisEmision)
    VALUES (?, ?, ?, ?, ?)
"""
FUSION = """
    INSERT Clientes.PersonaFusion
        (IdClientePrincipal, IdClienteRepetido, IdSolicitud, SolicitadoPor, AprobadoPor, Motivo, Resumen)
    VALUES (:principal, :repetido, :solicitud, :solicita, :aprueba, :motivo, :resumen)
"""
VALIDA = {
    "principal": 1,
    "repetido": 2,
    "solicitud": 900,
    "solicita": 7,
    "aprueba": 8,
    "motivo": "Misma persona registrada dos veces",
    "resumen": '{"Cuentas.Cuenta":[5]}',
}


def _sql(migracion, extension: str) -> str:
    return migracion.with_suffix(f".{extension}.sql").read_text(encoding="utf-8")


def _tablas(conn: pyodbc.Connection) -> None:
    """Clientes 1 a 5 en la 41 y los mismos números en la 42; el 4, eliminado."""
    for esquema in ("Clientes", "Credito"):
        conn.execute(f"CREATE SCHEMA {esquema}")
    conn.execute("""
        CREATE TABLE Clientes.Cliente (
            IdCliente int NOT NULL, IdEntidad smallint NOT NULL,
            TipoCliente varchar(10) NOT NULL DEFAULT 'Natural',
            Estado varchar(10) NOT NULL DEFAULT 'Activo', FechaNacimiento date NULL,
            CONSTRAINT PK_Cliente PRIMARY KEY (IdCliente, IdEntidad));
        CREATE TABLE Clientes.ClienteDocumento (
            IdDocumento bigint IDENTITY NOT NULL, IdEntidad smallint NOT NULL,
            IdCliente int NOT NULL, TipoDocumento varchar(10) NOT NULL,
            Numero varchar(20) NOT NULL, CodigoPaisEmision char(3) NULL,
            Principal bit NOT NULL DEFAULT 0, Estado varchar(20) NOT NULL DEFAULT 'REGISTRADO',
            CONSTRAINT PK_ClienteDocumento PRIMARY KEY (IdDocumento, IdEntidad));
        CREATE TABLE Credito.Garante (
            IdGarante int NOT NULL, IdEntidad smallint NOT NULL, IdCliente int NULL,
            Identificacion varchar(13) NOT NULL, EsExterno bit NOT NULL,
            CodigoTipoDocumento varchar(20) NULL, FechaNacimiento date NULL,
            FechaConsentimiento datetime2(7) NULL,
            CONSTRAINT PK_Garante PRIMARY KEY (IdGarante, IdEntidad),
            CONSTRAINT CK_Garante_Origen CHECK (EsExterno = 0 AND IdCliente IS NOT NULL
                OR EsExterno = 1 AND IdCliente IS NULL));
        INSERT Clientes.Cliente (IdCliente, IdEntidad, FechaNacimiento)
        SELECT c.Id, e.Id, '19900101'
        FROM (VALUES (1),(2),(3),(4),(5)) AS c(Id) CROSS JOIN (VALUES (41),(42)) AS e(Id);
        UPDATE Clientes.Cliente SET Estado = 'Eliminado' WHERE IdCliente = 4;
    """)
    for tabla in ("Clientes.Cliente", "Clientes.ClienteDocumento", "Credito.Garante"):
        esquema, nombre = tabla.split(".")
        archivos = politicas(
            [
                {
                    "esquema": esquema,
                    "tabla": nombre,
                    "grupo": "Propia",
                    "tipo": "smallint",
                }
            ]
        )
        if nombre == "ClienteDocumento":
            conn.execute("""
                ALTER SECURITY POLICY Aislamiento.Entidad_Clientes
                    ADD FILTER PREDICATE Aislamiento.fn_Filtro(IdEntidad) ON Clientes.ClienteDocumento,
                    ADD BLOCK PREDICATE Aislamiento.fn_Bloqueo(IdEntidad) ON Clientes.ClienteDocumento;
            """)
        else:
            conn.execute(archivos[f"10_politica_{esquema}.up.sql"])
            conn.execute(archivos[f"activar_{esquema}.sql"])


@pytest.fixture
def bd(laboratorio: pyodbc.Connection) -> pyodbc.Connection:
    _tablas(laboratorio)
    return laboratorio


def _documentos(conn: pyodbc.Connection, *filas: tuple) -> None:
    for fila in filas:
        base._entidad(conn, fila[0])
        conn.execute(DOCUMENTO, *fila, *[None] * (5 - len(fila)))


def _indices(conn: pyodbc.Connection) -> dict[str, str]:
    filas = conn.execute(VERIFICADOR.read_text(encoding="utf-8")).fetchall()
    assert all(f.Unico and not f.Apagado and f.Filtro for f in filas)
    return {f.Indice: f.Columnas for f in filas}


@pytest.mark.parametrize("previos", [SIN_ENTIDAD, CON_ENTIDAD, ""])
def test_la_misma_identificacion_cabe_en_dos_cooperativas_y_no_repetida_en_una(
    bd, previos
):
    if previos:
        bd.execute(previos)
    _documentos(bd, (41, 1, "CED", "0100000001"), (41, 2, "PAS", "SINT01", "COL"))
    bd.execute(_sql(FUSIONES, "up"))
    assert _indices(bd) == COLUMNAS

    # La otra cooperativa registra a las mismas personas
    _documentos(bd, (42, 1, "CED", "0100000001"), (42, 2, "PAS", "SINT01", "COL"))
    # El mismo número de pasaporte de otro país es otra persona
    _documentos(bd, (41, 3, "PAS", "SINT01", "ECU"))
    for repetido in (
        (41, 3, "CED", "0100000001"),
        (42, 3, "CED", "0100000001"),
        (41, 5, "PAS", "SINT01", "COL"),
    ):
        with pytest.raises(pyodbc.IntegrityError, match="UX_ClienteDocumento"):
            _documentos(bd, repetido)


def test_un_repetido_anterior_detiene_la_migracion_sin_mostrar_el_documento(bd):
    _documentos(bd, (42, 1, "CED", "0100000001"), (42, 2, "CED", "0100000001"))
    base._entidad(bd, 41)
    with pytest.raises(pyodbc.Error, match="58442") as error:
        bd.execute(_sql(FUSIONES, "up"))
    assert "0100000001" not in str(error.value)
    assert bd.execute("SELECT OBJECT_ID('Clientes.PersonaFusion')").fetchval() is None


def test_enlaza_a_los_garantes_que_ya_son_clientes_de_su_cooperativa(bd):
    _documentos(
        bd,
        (41, 1, "CED", "0100000001"),
        (41, 2, "RUC", "0100000002001"),
        (41, 3, "PAS", "SINT01", "COL"),
        (41, 4, "CED", "0100000004"),
        (41, 5, "CED", "0100000005"),
        (42, 1, "CED", "0100000006"),
        (42, 2, "RUC", "0100000007001"),
        (42, 3, "RUC", "0100000008001"),
        (42, 5, "CED", "0100000008"),
    )
    externos = [
        (41, 10, " 0100000001", "CED", "19900101"),
        (41, 11, "0100000002001", None, None),
        (41, 12, "SINT01", "PAS", "19900101"),
        (41, 13, "0100000004", "CED", None),
        (41, 14, "0100000005", "CED", "19850505"),
        (41, 15, "0100000006", "CED", None),
        (42, 10, "0100000006", "CED", None),
        # La cédula y su RUC son la misma persona; manda el número exacto
        (41, 16, "0100000001001", "RUC", None),
        (41, 17, "0100000001002", "RUC", None),
        (42, 11, "0100000007", "CED", None),
        (42, 12, "0100000007", "PAS", None),
        (42, 13, "0100000008", "CED", None),
    ]
    for cooperativa, *garante in externos:
        base._entidad(bd, cooperativa)
        bd.execute(
            """INSERT Credito.Garante (IdEntidad, IdGarante, Identificacion, EsExterno,
                   CodigoTipoDocumento, FechaNacimiento, FechaConsentimiento)
               VALUES (?, ?, ?, 1, ?, ?, '20261201')""",
            cooperativa,
            *garante,
        )
    base._entidad(bd, 41)
    with pytest.raises(pyodbc.Error, match="58441"):
        bd.execute(_sql(ENLACE, "up"))
    bd.execute(_sql(FUSIONES, "up"))
    for _ in range(2):
        for cooperativa in (41, 42):
            base._entidad(bd, cooperativa)
            bd.execute(_sql(ENLACE, "up"))

    def enlaces(cooperativa: int) -> dict[int, int | None]:
        base._entidad(bd, cooperativa)
        filas = bd.execute("""
            SELECT IdGarante, IdCliente FROM Credito.Garante
            WHERE FechaConsentimiento = '20261201'""").fetchall()
        return {f.IdGarante: f.IdCliente for f in filas}

    # Sin enlazar: pasaporte sin país, cliente eliminado, otro nacimiento, otra cooperativa
    # y el RUC de otro establecimiento
    sueltos = {12: None, 13: None, 14: None, 15: None, 17: None}
    en_42 = {10: 1, 11: 2, 12: None, 13: 5}
    assert enlaces(41) == {10: 1, 11: 2, 16: 1} | sueltos
    assert enlaces(42) == en_42

    # Un garante no puede apuntar a una ficha que no es de su cooperativa
    base._entidad(bd, 41)
    with pytest.raises(pyodbc.IntegrityError, match="FK_Garante_FichaCliente"):
        bd.execute(
            "UPDATE Credito.Garante SET IdCliente = 77, EsExterno = 0 WHERE IdGarante = 15"
        )

    # Revertir no suelta un enlace correcto
    bd.execute(_sql(ENLACE, "down"))
    assert enlaces(41) == {10: 1, 11: 2, 16: 1} | sueltos


def test_una_clave_vigente_del_garante_se_conserva(bd):
    bd.execute("""
        ALTER TABLE Credito.Garante ADD CONSTRAINT FK_Garante_Cliente
            FOREIGN KEY (IdCliente, IdEntidad) REFERENCES Clientes.Cliente (IdCliente, IdEntidad)
    """)
    claves = "SELECT name FROM sys.foreign_keys WHERE parent_object_id = OBJECT_ID('Credito.Garante')"
    for migracion in ("up", "up", "down"):
        bd.execute(_sql(FUSIONES, migracion))
        assert [f.name for f in bd.execute(claves)] == ["FK_Garante_Cliente"]

    # Apagada ya no protege: la migración agrega la suya
    bd.execute("ALTER TABLE Credito.Garante NOCHECK CONSTRAINT FK_Garante_Cliente")
    bd.execute(_sql(FUSIONES, "up"))
    assert {f.name for f in bd.execute(claves)} == {
        "FK_Garante_Cliente",
        "FK_Garante_FichaCliente",
    }


def test_un_garante_huerfano_de_otra_cooperativa_detiene_la_migracion(bd):
    base._entidad(bd, 42)
    bd.execute(
        "INSERT Credito.Garante (IdEntidad, IdGarante, IdCliente, Identificacion, EsExterno) "
        "VALUES (42, 1, 77, '0100000077', 0)"
    )
    base._entidad(bd, 41)
    with pytest.raises(pyodbc.Error, match="FK_Garante_FichaCliente"):
        bd.execute(_sql(FUSIONES, "up"))


def test_las_fichas_unidas_quedan_por_cooperativa_y_no_se_modifican(bd):
    bd.execute(_sql(FUSIONES, "up"))
    bd.execute(_sql(FUSIONES, "up"))
    cursor = bd.execute(VERIFICADOR.read_text(encoding="utf-8"))
    assert cursor.nextset() and cursor.nextset()
    assert tuple(cursor.fetchone()) == ("Propia", 2, 1)
    cursor.close()

    with calculo._aplicacion(bd, 41) as conn:
        conn.execute(text(FUSION), VALIDA)
        # Otra repetida de la misma persona, y la principal unida después a otra ficha
        conn.execute(text(FUSION), VALIDA | {"repetido": 3, "solicitud": 901})
        cadena = {"principal": 5, "repetido": 1, "solicitud": 902}
        conn.execute(text(FUSION), VALIDA | cadena)
        conn.commit()
        nueva = VALIDA | {"repetido": 4, "solicitud": 903}
        for cambio, regla in (
            ({"principal": 5, "repetido": 2}, "UQ_PersonaFusion_Repetido"),
            ({"solicitud": 900}, "UQ_PersonaFusion_Solicitud"),
            ({"principal": 4}, "CK_PersonaFusion_Fichas"),
            ({"aprueba": 7}, "CK_PersonaFusion_Aprobador"),
            ({"motivo": " "}, "CK_PersonaFusion_Motivo"),
            ({"resumen": "cuentas"}, "CK_PersonaFusion_Resumen"),
            ({"repetido": 77}, "FK_PersonaFusion_Repetido"),
        ):
            with pytest.raises(DBAPIError, match=regla):
                conn.execute(text(FUSION), nueva | cambio)
            conn.rollback()
        for orden in (
            "UPDATE Clientes.PersonaFusion SET Motivo = N'Otro'",
            "DELETE Clientes.PersonaFusion",
        ):
            with pytest.raises(DBAPIError, match="permission"):
                conn.execute(text(orden))
            conn.rollback()
    # Tampoco con la cuenta administrativa
    for orden in (
        "UPDATE Clientes.PersonaFusion SET Motivo = N'Otro'",
        "DELETE Clientes.PersonaFusion",
    ):
        base._entidad(bd, 41)
        with pytest.raises(pyodbc.Error, match="58445"):
            bd.execute(orden)

    base._entidad(bd, 42)
    assert base._contar(bd, "Clientes.PersonaFusion") == 0
    # Con historia, no se revierte aunque se pida desde otra cooperativa
    with pytest.raises(pyodbc.Error, match="58444"):
        bd.execute(_sql(FUSIONES, "down"))
    base._entidad(bd, 41)
    assert base._contar(bd, "Clientes.PersonaFusion") == 3


def test_sin_fichas_unidas_se_revierte_y_se_repite(bd):
    for extension in ("up", "down", "down", "up"):
        bd.execute(_sql(FUSIONES, extension))
    assert _indices(bd) == COLUMNAS
