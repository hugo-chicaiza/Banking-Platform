"""CLI-I02.2 (#932): una sola ficha por persona, en SQL Server y con dos cooperativas.

El garante que se hace cliente conserva su registro, enlazado a su ficha, y el aviso de
fichas parecidas solo mira las de la cooperativa de la sesión.
"""

from collections.abc import Iterator
from datetime import date
from typing import Any

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.modules.clientes import documentos_identidad, ficha_unica
from app.modules.clientes.schemas import ConsultaDocumentoBody, ParecidosBody
from app.modules.creditos import garantes
from app.modules.creditos.garantes_schemas import GaranteCreate
from scripts.generar_aislamiento import politicas
from tests.integration import test_par_i03_calculo_sql as calculo
from tests.integration import test_par_i03_migracion_sql as base

pytestmark = [
    base.pytestmark,
    pytest.mark.parametrize("laboratorio", base.PREVIAS[:1], indirect=True),
]
laboratorio = base.laboratorio

CEDULA = "0100000009"  # dato-sintetico
OTRA = "0100000017"  # dato-sintetico
NACIMIENTO = date(1990, 1, 1)
TABLAS = """
    CREATE TABLE Clientes.Cliente (
        IdEntidad smallint NOT NULL
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int NOT NULL, Identificacion varchar(20) NULL,
        TipoDocumento char(1) NULL, TipoCliente varchar(10) NOT NULL DEFAULT 'Natural',
        Estado varchar(10) NOT NULL DEFAULT 'Activo', Nombres varchar(150) NULL,
        Apellidos varchar(150) NULL, FechaNacimiento date NULL,
        TelefonoCelular varchar(20) NOT NULL DEFAULT '0000000000',
        Email varchar(150) NULL, IdAgenciaRegistro char(3) NULL,
        PRIMARY KEY (IdCliente, IdEntidad));
    CREATE TABLE Clientes.ClienteDocumento (
        IdEntidad smallint NOT NULL
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdDocumento bigint IDENTITY NOT NULL PRIMARY KEY, IdCliente int NOT NULL,
        TipoDocumento varchar(10) NOT NULL, Numero varchar(20) NOT NULL,
        CodigoPaisEmision char(3) NULL, FechaVencimiento date NULL,
        Principal bit NOT NULL DEFAULT 1,
        Estado varchar(20) NOT NULL DEFAULT 'REGISTRADO');
    CREATE TABLE Clientes.ClientesHis (
        IdEntidad smallint NOT NULL
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdCliente int NOT NULL, TipoOperacion char(1) NOT NULL,
        CampoModificado varchar(100) NOT NULL, ModificadoPor int NOT NULL,
        DireccionIP varchar(45) NOT NULL, FechaModificacion datetime2 NOT NULL,
        Observaciones varchar(300) NULL, ValorAnterior nvarchar(500) NULL,
        ValorNuevo nvarchar(500) NULL, IdSolicitud bigint NULL);
    CREATE TABLE Credito.Garante (
        IdEntidad smallint NOT NULL
            DEFAULT (CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))),
        IdGarante int IDENTITY(10,1) NOT NULL PRIMARY KEY, IdCliente int NULL,
        Identificacion varchar(13) NOT NULL, Nombres nvarchar(150) NULL,
        Apellidos nvarchar(150) NULL, TelefonoCelular varchar(20) NULL, Email varchar(150) NULL,
        IngresoMensual decimal(18,2) NULL, EsExterno bit NOT NULL,
        CodigoTipoDocumento varchar(20) NULL, FechaNacimiento date NULL,
        FechaConsentimiento datetime2(7) NULL, IdAgenciaRegistro char(3) NULL,
        CONSTRAINT CK_Garante_Origen CHECK (EsExterno = 0 AND IdCliente IS NOT NULL
            OR EsExterno = 1 AND IdCliente IS NULL));
"""


@pytest.fixture
def bd(laboratorio: pyodbc.Connection) -> pyodbc.Connection:
    for esquema in ("Clientes", "Credito"):
        laboratorio.execute(f"CREATE SCHEMA {esquema}")
    laboratorio.execute(TABLAS)
    laboratorio.execute("SET LOCK_TIMEOUT 5000")
    grupos = {
        "Clientes": ("Cliente", "ClienteDocumento", "ClientesHis"),
        "Credito": ("Garante",),
    }
    for esquema, tablas in grupos.items():
        comun = {"esquema": esquema, "grupo": "Propia", "tipo": "smallint"}
        archivos = politicas([comun | {"tabla": tabla} for tabla in tablas])
        laboratorio.execute(archivos[f"10_politica_{esquema}.up.sql"])
        laboratorio.execute(archivos[f"activar_{esquema}.sql"])
        laboratorio.execute(
            f"GRANT SELECT, INSERT, UPDATE ON SCHEMA::{esquema} TO multientidad_aplicacion"
        )
    return laboratorio


@pytest.fixture
def app(bd: pyodbc.Connection) -> Iterator[Connection]:
    with calculo._aplicacion(bd, 41) as conn:
        yield conn


def _cliente(
    bd: pyodbc.Connection, entidad: int, id_cliente: int, **datos: Any
) -> None:
    base._entidad(bd, entidad)
    datos = {"FechaNacimiento": NACIMIENTO, "IdCliente": id_cliente} | datos
    bd.execute(
        f"INSERT Clientes.Cliente ({', '.join(datos)}) VALUES ({', '.join('?' * len(datos))})",
        *datos.values(),
    )


def _documento(
    bd: pyodbc.Connection,
    entidad: int,
    id_cliente: int,
    tipo: str,
    numero: str,
    estado: str = "REGISTRADO",
) -> None:
    base._entidad(bd, entidad)
    bd.execute(
        """INSERT Clientes.ClienteDocumento (IdCliente, TipoDocumento, Numero, Estado)
           VALUES (?, ?, ?, ?)""",
        id_cliente,
        tipo,
        numero,
        estado,
    )


def _garante(
    bd: pyodbc.Connection,
    entidad: int,
    numero: str,
    tipo: str | None = "CED",
    nacimiento: date | None = NACIMIENTO,
    id_cliente: int | None = None,
) -> int:
    base._entidad(bd, entidad)
    return bd.execute(
        """INSERT Credito.Garante (IdCliente, Identificacion, EsExterno, Nombres,
               CodigoTipoDocumento, FechaNacimiento, FechaConsentimiento)
           OUTPUT inserted.IdGarante VALUES (?, ?, ?, 'PRUEBA', ?, ?, '20261201')""",
        id_cliente,
        numero,
        id_cliente is None,
        tipo,
        nacimiento,
    ).fetchval()


def _enlaces(bd: pyodbc.Connection, entidad: int) -> dict[int, int | None]:
    base._entidad(bd, entidad)
    filas = bd.execute("""
        SELECT IdGarante, IdCliente FROM Credito.Garante
        WHERE FechaConsentimiento = '20261201'""").fetchall()
    return {f.IdGarante: f.IdCliente for f in filas}


# --- El garante se hace cliente ---------------------------------------------------------


@pytest.mark.parametrize(
    ("documento", "garante"),
    [
        (("CED", CEDULA), (CEDULA, "CED")),
        (("CED", CEDULA), (f" {CEDULA}", None)),
        (("CED", CEDULA), (CEDULA + "001", "RUC")),
        (("RUC", CEDULA + "001"), (CEDULA, "CED")),
        (("RUC", CEDULA + "001"), (CEDULA, None)),
        (("PAS", "SINT01"), ("sint01", "PAS")),
    ],
)
def test_el_garante_que_se_hace_cliente_conserva_su_registro(
    bd, app, documento, garante
):
    _cliente(bd, 41, 1)
    _documento(bd, 41, 1, *documento)
    propio = _garante(bd, 41, *garante)
    # La misma persona en la otra cooperativa no se toca
    _cliente(bd, 42, 1)
    ajeno = _garante(bd, 42, *garante)

    for _ in range(2):
        ficha_unica.enlazar_garantes(app, 1, actor=7, ip="127.0.0.1", id_solicitud=90)
    app.commit()

    assert _enlaces(bd, 41) == {propio: 1}
    assert _enlaces(bd, 42) == {ajeno: None}
    base._entidad(bd, 41)
    [constancia] = bd.execute("SELECT * FROM Clientes.ClientesHis").fetchall()
    assert (constancia.IdCliente, constancia.ModificadoPor) == (1, 7)
    assert (constancia.CampoModificado, constancia.ValorNuevo) == (
        "Garante",
        str(propio),
    )
    assert constancia.IdSolicitud == 90
    assert garante[0].strip() not in constancia.Observaciones


@pytest.mark.parametrize(
    ("cliente", "documento", "garante"),
    [
        # Otro nacimiento, y pasaporte sin nacimiento que confirme el país
        ({}, ("CED", CEDULA), (CEDULA, "CED", date(1985, 5, 5))),
        ({}, ("PAS", "SINT01"), ("SINT01", "PAS", None)),
        # El mismo número en otro tipo de documento es otra persona
        ({}, ("PAS", CEDULA), (CEDULA, "CED")),
        ({}, ("CED", CEDULA), (CEDULA, "PAS")),
        ({}, ("CED", CEDULA), (OTRA, "CED")),
        # Un documento anulado no identifica; una empresa o una baja no son la persona
        ({}, ("CED", CEDULA, "ANULADO"), (CEDULA, "CED")),
        ({"TipoCliente": "Juridico"}, ("RUC", CEDULA + "001"), (CEDULA, "CED")),
        ({"Estado": "Eliminado"}, ("CED", CEDULA), (CEDULA, "CED")),
    ],
)
def test_ante_la_duda_el_garante_sigue_suelto(bd, app, cliente, documento, garante):
    _cliente(bd, 41, 1, **cliente)
    _documento(bd, 41, 1, *documento)
    suelto = _garante(bd, 41, *garante)
    ficha_unica.enlazar_garantes(app, 1, actor=7, ip="127.0.0.1")
    app.commit()
    assert _enlaces(bd, 41) == {suelto: None}
    base._entidad(bd, 41)
    assert bd.execute("SELECT COUNT(*) FROM Clientes.ClientesHis").fetchval() == 0


# --- Registro del garante ---------------------------------------------------------------


def _externo(numero: str, tipo: str = "CED") -> GaranteCreate:
    return GaranteCreate.model_validate(
        {
            "esExterno": True,
            "tipoDocumento": tipo,
            "identificacion": numero,
            "nombres": "Rosa",
            "apellidos": "Prueba",
            "fechaNacimiento": "1990-01-01",
            "telefonoCelular": "0990000000",
            "consentimientoDatos": True,
        }
    )


@pytest.fixture
def sin_catalogo(monkeypatch) -> None:
    monkeypatch.setattr(documentos_identidad, "validar", lambda *_: {})


def _rechazo(conn: Connection, datos: GaranteCreate) -> tuple[int, str]:
    with pytest.raises(HTTPException) as error:
        garantes.registrar(conn, datos, "001")
    conn.rollback()
    detalle: Any = error.value.detail
    return error.value.status_code, detalle["code"]


@pytest.mark.usefixtures("sin_catalogo")
def test_un_cliente_no_se_registra_aparte_como_garante_externo(bd, app):
    _cliente(bd, 41, 1)
    _documento(bd, 41, 1, "CED", CEDULA)
    _cliente(bd, 41, 2)
    _documento(bd, 41, 2, "CED", OTRA, "ANULADO")
    for documento in ((CEDULA, "CED"), (CEDULA + "001", "RUC")):
        assert _rechazo(app, _externo(*documento)) == (422, "GARANTE_CLIENTE_EXISTENTE")
    # Un número anulado por error en otra ficha no deja fuera a su verdadero dueño
    assert garantes.registrar(app, _externo(OTRA), "001") >= 10


@pytest.mark.usefixtures("sin_catalogo")
def test_una_persona_es_garante_una_sola_vez(bd, app):
    _garante(bd, 41, CEDULA)
    assert _rechazo(app, _externo(CEDULA + "001", "RUC")) == (409, "GARANTE_DUPLICADO")
    # Enlazado a su ficha con otro documento, tampoco se repite como cliente
    _cliente(
        bd,
        41,
        5,
        Identificacion=OTRA,
        Nombres="Rosa",
        Apellidos="Prueba",
        IdAgenciaRegistro="001",
    )
    _garante(bd, 41, "SINT01", "PAS", id_cliente=5)
    interno = GaranteCreate.model_validate({"esExterno": False, "idCliente": 5})
    assert _rechazo(app, interno) == (409, "GARANTE_DUPLICADO")
    # La cooperativa 42 no se entera
    with calculo._aplicacion(bd, 42) as otra:
        assert garantes.registrar(otra, _externo(CEDULA), "001") >= 10


@pytest.mark.usefixtures("sin_catalogo")
def test_alta_y_garante_a_la_vez_no_dejan_dos_registros(bd, app):
    consulta = ConsultaDocumentoBody(
        tipo_documento="CED", numero=CEDULA, tipo_cliente="Natural"
    )
    documentos_identidad.bloquear_identidad(app, consulta)
    with calculo._aplicacion(bd, 41) as otra:
        rechazo = _rechazo(otra, _externo(CEDULA + "001", "RUC"))
    assert rechazo == (409, "DOCUMENTO_EN_PROCESO")


# --- Aviso de fichas parecidas ----------------------------------------------------------


def _parecidos(conn: Connection, nombres: str, apellidos: str, **datos: str) -> dict:
    cuerpo = ParecidosBody.model_validate(
        {"nombres": nombres, "apellidos": apellidos} | datos
    )
    fichas = ficha_unica.buscar_parecidos(conn, cuerpo).fichas
    return {ficha.id_cliente: ficha.coincidencias for ficha in fichas}


def test_avisa_de_quien_suena_igual_y_comparte_nacimiento_o_contacto(bd, app):
    maria = {"Nombres": "María José", "Apellidos": "González Pérez"}
    contacto = {"TelefonoCelular": "+593 99-123-4567", "Email": "maria@example.com"}
    _cliente(bd, 41, 1, Identificacion=CEDULA, **maria, **contacto)
    _cliente(bd, 41, 2, **maria | {"FechaNacimiento": date(1970, 1, 1)})
    _cliente(bd, 41, 3, Nombres="Luis", Apellidos="González Pérez", **contacto)
    _cliente(bd, 41, 4, **maria, Estado="Eliminado")
    _cliente(bd, 41, 5, **maria, TipoCliente="Juridico")
    # Guardados al revés y con un solo apellido
    _cliente(bd, 41, 6, Nombres="Gonzales", Apellidos="Maria")
    _cliente(bd, 42, 7, **maria, **contacto)

    datos = {"fechaNacimiento": "1990-01-01", "telefonoCelular": "0991234567"}
    datos["email"] = "maria@example.com"
    todas = {1: ["NACIMIENTO", "TELEFONO", "CORREO"], 6: ["NACIMIENTO"]}
    assert _parecidos(app, "Maria", "Gonsales", **datos) == todas
    # El teléfono y el correo de la familia, con otro nombre, no avisan de nada
    assert list(_parecidos(app, "Pedro", "Suárez", **datos)) == []
    assert list(_parecidos(app, "Luisa", "Gonzalez", **datos)) == []
    del datos["fechaNacimiento"]
    assert _parecidos(app, "Maria", "Gonsales", **datos) == {1: ["TELEFONO", "CORREO"]}

    [ficha, _] = ficha_unica.buscar_parecidos(
        app,
        ParecidosBody(
            nombres="María", apellidos="Pérez González", fecha_nacimiento=NACIMIENTO
        ),
    ).fichas
    assert ficha.nombre == "María José González Pérez"
    assert ficha.identificacion.endswith(CEDULA[-3:]) and CEDULA not in str(ficha)


def test_el_aviso_no_escribe_ni_pasa_de_diez(bd, app):
    for numero in range(1, 13):
        _cliente(bd, 41, numero, Nombres="Ana", Apellidos="Prueba")
    cuerpo = ParecidosBody(
        nombres="Ana", apellidos="Prueba", fecha_nacimiento=NACIMIENTO
    )
    fichas = ficha_unica.buscar_parecidos(app, cuerpo).fichas
    assert [ficha.id_cliente for ficha in fichas] == list(range(1, 11))
    assert app.execute(text("SELECT COUNT(*) FROM Clientes.ClientesHis")).scalar() == 0
