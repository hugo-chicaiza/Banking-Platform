"""CLI-I02.4 en una base desechable: la búsqueda de clientes en SQL Server.

Corre `consultar_clientes` sobre la columna real de E5-05, con dos cooperativas separadas
por el mismo filtro de seguridad de la aplicación.
"""

from collections.abc import Iterator
from typing import Any, cast
from unittest.mock import MagicMock

import pyodbc
import pytest
from sqlalchemy import Connection

from app.modules.clientes import repository
from app.modules.clientes.parecidos import clave_sonido
from scripts.generar_aislamiento import politicas
from tests.integration import test_par_i03_calculo_sql as calculo
from tests.integration import test_par_i03_migracion_sql as base

pytestmark = [
    base.pytestmark,
    pytest.mark.parametrize("laboratorio", base.PREVIAS[:1], indirect=True),
]
laboratorio = base.laboratorio

BUSQUEDA = base.BACKEND / "migrations/cooperativa/202611251000_clientes_busqueda.up.sql"
# (cooperativa, nombres, apellidos, razón social, celular, convencional)
CLIENTES = [
    (41, "María José", "González Pérez", None, "0991234567", "022345678"),
    (41, "Mario", "Gonzales", None, "+593 98-765-4321", None),
    (41, "Christian", "Quishpe", None, "(099) 111 2222", None),
    (41, "Ximena", "Chávez", None, "0993334444", None),
    (41, None, None, "Ferretería D'Hernández & Cía.", "0995556666", None),
    (42, "Rosa", "Gonzalez", None, "0991234567", None),
]
NOMBRES = [
    "María José González Pérez",
    "Christian Quishpe Llumiquinga",
    "Ximena Chávez Cevallos",
    "Ferretería D'Hernández & Cía. (Matriz)",
    "Stephanny Jennyfer Muñoz-Yánez",
    "Wladimir Guerrero Giménez",
    "Eddisson Accili Ñacato",
    "Comercial 3H / Qué_Rico 100% [Sur] S.A.",
    "Zoë Façanha Müller",
]
# Una columna calculada guardada con la misma definición que en la base real
TABLA = """
    CREATE TABLE Clientes.Cliente (
        IdEntidad smallint NOT NULL
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int IDENTITY(1,1) NOT NULL PRIMARY KEY,
        Identificacion varchar(20) NULL, TipoDocumento char(1) NULL,
        TipoCliente varchar(10) NOT NULL DEFAULT 'Natural',
        Nombres varchar(150) NULL, Apellidos varchar(150) NULL,
        RazonSocial varchar(255) NULL, NombreComercial varchar(255) NULL,
        IdActividadEconomica int NULL, FechaNacimiento date NULL,
        FechaConstitucion date NULL, Genero char(1) NULL, EstadoCivil varchar(20) NULL,
        CodigoPaisNacionalidad char(3) NULL, TelefonoConvencional varchar(15) NULL,
        TelefonoCelular varchar(20) NOT NULL, Email varchar(150) NULL,
        ConsentimientoDatos bit NULL, FechaConsentimiento datetime2 NULL,
        Estado varchar(10) NOT NULL DEFAULT 'Activo', MotivoEstado varchar(300) NULL,
        FechaRegistro datetime2 NOT NULL DEFAULT SYSDATETIME(), CreadoPor int NULL,
        EmailVerificadoPor int NULL, FechaEmailVerificado datetime2 NULL);
    CREATE TABLE Catalogo.Ciudad (IdCiudad int NOT NULL, CodigoPais char(3) NOT NULL);
    CREATE TABLE Clientes.Direcciones (
        IdCliente int NOT NULL, IdDireccion int NOT NULL, TipoDireccion varchar(20) NULL,
        IdCiudad int NULL, Sector varchar(100) NULL, CalleDireccion varchar(200) NULL,
        ReferenciaUbicacion varchar(200) NULL, CodigoPostal varchar(10) NULL,
        EsPrincipal bit NULL, Estado varchar(10) NOT NULL);
"""


@pytest.fixture
def cooperativa(laboratorio: pyodbc.Connection) -> Iterator[Connection]:
    for esquema in ("Clientes", "Catalogo", "Organizacion"):
        laboratorio.execute(f"CREATE SCHEMA {esquema}")
    laboratorio.execute(
        "CREATE TABLE Organizacion.Agencia (IdAgencia char(3) NOT NULL PRIMARY KEY)"
    )
    laboratorio.execute(TABLA)
    laboratorio.execute(BUSQUEDA.read_text(encoding="utf-8"))
    for id_entidad, *datos in CLIENTES:
        base._entidad(laboratorio, id_entidad)
        laboratorio.execute(
            """
            INSERT Clientes.Cliente (Nombres, Apellidos, RazonSocial,
                                     TelefonoCelular, TelefonoConvencional)
            VALUES (?, ?, ?, ?, ?)
            """,
            *datos,
        )
    propia = {"esquema": "Clientes", "tabla": "Cliente", "grupo": "Propia"}
    archivos = politicas([propia | {"tipo": "smallint"}])
    laboratorio.execute(archivos["10_politica_Clientes.up.sql"])
    laboratorio.execute(archivos["activar_Clientes.sql"])
    laboratorio.execute(
        "GRANT SELECT ON SCHEMA::Clientes TO multientidad_aplicacion;"
        "GRANT SELECT ON SCHEMA::Catalogo TO multientidad_aplicacion;"
    )
    with calculo._aplicacion(laboratorio, 41) as conn:
        yield conn


def _buscar(conn: Connection, **filtros: Any) -> list[str]:
    filas, total = repository.consultar_clientes(conn, **filtros)
    assert total == len(filas)
    return [f["razon_social"] or f"{f['nombres']} {f['apellidos']}" for f in filas]


def test_primero_el_nombre_tal_cual_y_despues_el_parecido(cooperativa):
    maria, mario = "María José González Pérez", "Mario Gonzales"
    # La de la otra cooperativa (Rosa Gonzalez) nunca sale
    assert _buscar(cooperativa, nombre="Gonzales") == [mario, maria]
    assert _buscar(cooperativa, nombre="gonzález") == [maria, mario]
    # El orden pedido se respeta dentro de cada grupo
    orden = {"campo": "IdCliente", "direccion": "desc"}
    assert _buscar(cooperativa, nombre="Gonzalez", **orden) == [maria, mario]
    assert _buscar(cooperativa, nombre="Gonsales", **orden) == [mario, maria]


@pytest.mark.parametrize(
    ("nombre", "esperado"),
    [
        ("perez maria", ["María José González Pérez"]),
        ("Cristian Kispe", ["Christian Quishpe"]),
        ("Jimena Chaves", ["Ximena Chávez"]),
        ("Ernandez", ["Ferretería D'Hernández & Cía."]),
        ("Gonsales Peres Maria Jose", ["María José González Pérez"]),
        ("Cabez", []),
        ("%%%", []),
        ("[a-z]%", []),
        ("' OR 1=1 --", []),
    ],
)
def test_nombres_parecidos_en_cualquier_orden(cooperativa, nombre, esperado):
    assert _buscar(cooperativa, nombre=nombre) == esperado


@pytest.mark.parametrize(
    ("telefono", "esperado"),
    [
        ("+593 99 123 4567", ["María José González Pérez"]),
        ("2345678", ["María José González Pérez"]),
        ("0987654321", ["Mario Gonzales"]),
        ("099-111-2222", ["Christian Quishpe"]),
        ("0990000000", []),
    ],
)
def test_telefono_escrito_de_otra_forma(cooperativa, telefono, esperado):
    assert _buscar(cooperativa, telefono=telefono) == esperado


def test_los_filtros_se_suman_y_sin_nombre_salen_todos(cooperativa):
    assert _buscar(cooperativa, nombre="Gonzales", telefono="0987654321") == [
        "Mario Gonzales"
    ]
    assert len(_buscar(cooperativa, estado="Activo")) == 5
    filas, total = repository.consultar_clientes(
        cooperativa, nombre="Gonzales", page=2, page_size=1
    )
    assert (filas[0]["nombres"], total) == ("María José", 2)


def test_python_y_sql_escriben_igual_cada_nombre(laboratorio):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value = []
    repository.consultar_clientes(cast(Connection, conn), nombre="Gonzales")
    sql = str(conn.execute.call_args.args[0])
    fin = sql.index(" AS clave")
    expresion = sql[sql.rindex("SELECT ", 0, fin) + len("SELECT ") : fin]
    columna = "CAST(UPPER(?) AS varchar(760)) COLLATE Latin1_General_CI_AI"
    consulta = "SELECT " + expresion.replace("NombreBusqueda", columna)
    for nombre in NOMBRES:
        clave = laboratorio.execute(consulta, nombre).fetchval()
        assert " ".join(clave.split()) == clave_sonido(nombre), nombre
