"""E9-08/E9-09: catálogo SIS de créditos (202612081400) en bases desechables.

Cada caso crea su base local, aplica las migraciones reales de E7-01 y la elimina al
terminar. Las tablas previas reproducen las columnas de Azure que usa la migración.
"""

import os
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pyodbc
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.modules.creditos.desembolso_sis import ContabilidadDesembolso
from app.modules.creditos.pagos import DependenciasPago

pytestmark = pytest.mark.skipif(
    os.getenv("E9_CATALOGO_SQL") != "1", reason="Laboratorio SQL Server local"
)

_ODBC = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
)
_BACKEND = Path(__file__).resolve().parents[2]
_MIG = _BACKEND / "migrations" / "cooperativa"
_UP = _MIG / "202612081400_e9_catalogo_sis.up.sql"
_DOWN = _MIG / "202612081400_e9_catalogo_sis.down.sql"
_VERIFICADOR = _BACKEND / "scripts" / "sql" / "e9" / "verificar_catalogo_sis.sql"
_E701 = (
    _MIG / "202612011400_e7401_operaciones_canal.up.sql",
    _MIG / "202612021100_e7401_metadatos_operacion.up.sql",
)
_PREVIO = """
CREATE TABLE Canal.Canal (
    IdCanal int IDENTITY PRIMARY KEY, CodigoCanal varchar(10) NOT NULL UNIQUE,
    NombreCanal varchar(50) NOT NULL, Descripcion varchar(200) NOT NULL,
    RequiereTarjeta bit NOT NULL, RequierePin bit NOT NULL, RequiereTerminal bit NOT NULL,
    RequiereJornadaCaja bit NOT NULL, Estado char(1) NOT NULL);
INSERT Canal.Canal VALUES ('VENT','Ventanilla','',0,0,0,1,'A'),('ATM','ATM','',1,1,1,0,'A');
-- Desplaza el identificador: SIS no debe quedar en el mismo Id que en Azure (6).
DBCC CHECKIDENT ('Canal.Canal', RESEED, 40) WITH NO_INFOMSGS;
CREATE TABLE Transacciones.TipoTransaccion (
    CodigoTipo varchar(30) PRIMARY KEY, Nombre varchar(80) NOT NULL, Naturaleza char(1) NULL,
    AfectaSaldo bit NOT NULL, Estado char(1) NOT NULL);
INSERT Transacciones.TipoTransaccion VALUES
    ('Deposito','Depósito','C',1,'A'),('Retiro','Retiro','D',1,'A'),
    ('Redencion_Certificado','Redención','D',1,'A'),
    ('Desembolso_Credito','Desembolso','C',1,'A'),('Pago_Credito','Pago','D',1,'A');
CREATE TABLE Transacciones.Transaccion (
    IdTransaccion bigint IDENTITY PRIMARY KEY, IdCanal int NOT NULL,
    TipoTransaccion varchar(30) NOT NULL, Estado varchar(12) NOT NULL);
CREATE TABLE Contabilidad.TiposAsiento (
    IdTipoAsiento int PRIMARY KEY, Codigo varchar(30) NOT NULL, EsManual bit NOT NULL,
    Estado char(1) NOT NULL);
INSERT Contabilidad.TiposAsiento VALUES (14,'CREDITO_DESEMBOLSO',0,'A'),(15,'CREDITO_PAGO',0,'A');
CREATE TABLE Contabilidad.PlantillaAsiento (
    IdPlantillaAsiento int PRIMARY KEY, CodigoPlantilla varchar(50) NOT NULL,
    IdTipoAsiento int NOT NULL, Estado bit NOT NULL, Version smallint NOT NULL,
    VigenciaDesde date NOT NULL, VigenciaHasta date NULL, CreadoPor int NULL, AprobadoPor int NULL);
INSERT Contabilidad.PlantillaAsiento VALUES
    (14,'CREDITO_PAGO_CUENTA',15,1,1,'20261127',NULL,37,38),
    (36,'CREDITO_DESEMBOLSO_CUENTA',14,1,1,'20261130',NULL,37,38),
    (38,'CREDITO_PAGO',15,1,1,'19000101',NULL,NULL,NULL);
CREATE TABLE Credito.Configuracion (
    Clase varchar(20), Alcance int, VigenciaDesde date, VigenciaHasta date, PorConfirmar bit);
CREATE TABLE Credito.TipoCreditoImpuesto (Estado char(1));
CREATE TABLE Credito.CuentaPagoRubro (CodigoRubro varchar(20), VigenciaHasta date);
"""
_CREDITO = (
    "t.CodigoTipo IN ('Desembolso_Credito','Pago_Credito') AND c.CodigoCanal='SIS'"
)
_CATALOGO = """
    SELECT t.CodigoTipo, c.CodigoCanal, t.Permitido, t.CodigoProcesamiento,
           t.CodigoTipoAsiento, t.CodigoMovimientoCaja, t.PrefijoComprobante
    FROM Transacciones.TipoTransaccionCanal t JOIN Canal.Canal c ON c.IdCanal=t.IdCanal
    WHERE {} ORDER BY 2, 1
"""
_ACORDADO = [
    ("Desembolso_Credito", "SIS", False, "280000", "CREDITO_DESEMBOLSO_CUENTA")
    + (None, "DES"),
    ("Pago_Credito", "SIS", False, "500000", "CREDITO_PAGO", None, "PCR"),
]
_SIS = "(SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS')"


@pytest.fixture
def conn() -> Iterator[pyodbc.Connection]:
    nombre = f"E9_Catalogo_{uuid4().hex}"
    with closing(pyodbc.connect(_ODBC + "DATABASE=master", autocommit=True)) as admin:
        admin.execute(
            f"CREATE DATABASE [{nombre}] COLLATE SQL_Latin1_General_CP1_CI_AS"
        )
        try:
            with closing(
                pyodbc.connect(_ODBC + f"DATABASE={nombre}", autocommit=True)
            ) as conexion:
                for esquema in ("Canal", "Transacciones", "Contabilidad", "Credito"):
                    conexion.execute(f"CREATE SCHEMA {esquema}")
                ejecutar(conexion, _PREVIO)
                confirmar_base(conexion, nombre)
                for ruta in _E701:
                    aplicar(conexion, ruta)
                ejecutar(
                    conexion,
                    f"""INSERT Transacciones.TipoTransaccionCanal VALUES
                    ('Redencion_Certificado',{_SIS},1,'400000','APORTE_REDENCION_AHORRO',NULL,'RED')""",
                )
                yield conexion
        finally:
            admin.execute(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
            )
            admin.execute(f"DROP DATABASE [{nombre}]")


def ejecutar(conn: pyodbc.Connection, sql: str) -> list[list[tuple]]:
    """Ejecuta el guion completo, como SSMS, y devuelve sus conjuntos de resultados."""
    cursor, resultados = conn.cursor(), []
    cursor.execute(sql)
    while True:
        if cursor.description:
            resultados.append([tuple(fila) for fila in cursor.fetchall()])
        if not cursor.nextset():
            return resultados


def confirmar_base(conn: pyodbc.Connection, nombre: str | None) -> None:
    conn.execute("EXEC sys.sp_set_session_context N'migration_database', ?", nombre)


def aplicar(conn: pyodbc.Connection, ruta: Path) -> None:
    ejecutar(conn, ruta.read_text(encoding="utf-8"))


def catalogo(conn: pyodbc.Connection, filtro: str = "1=1") -> list[tuple]:
    return ejecutar(conn, _CATALOGO.format(filtro))[0]


def rechaza(conn: pyodbc.Connection, ruta: Path, mensaje: str) -> None:
    antes = catalogo(conn)
    with pytest.raises(pyodbc.Error, match=mensaje) as error:
        aplicar(conn, ruta)
    assert "57960" in str(error.value)
    assert conn.execute("SELECT @@TRANCOUNT").fetchval() == 0
    assert catalogo(conn) == antes


def test_aplica_revierte_y_reaplica_sin_tocar_otras_operaciones(conn) -> None:
    inicial = catalogo(conn)
    contable = "SELECT * FROM Contabilidad.PlantillaAsiento ORDER BY 1"
    plantillas = ejecutar(conn, contable)
    for _ in range(2):  # aplicar dos veces, revertir dos veces y volver a aplicar
        for _ in range(2):
            aplicar(conn, _UP)
            assert catalogo(conn, _CREDITO) == _ACORDADO
            assert catalogo(conn, f"NOT ({_CREDITO})") == inicial
        for _ in range(2):
            aplicar(conn, _DOWN)
            assert catalogo(conn) == inicial
    aplicar(conn, _UP)
    assert catalogo(conn, _CREDITO) == _ACORDADO
    assert ejecutar(conn, contable) == plantillas
    assert conn.execute(f"SELECT {_SIS}").fetchval() > 40


def test_completa_una_fila_faltante_y_conserva_la_habilitada(conn) -> None:
    aplicar(conn, _UP)
    ejecutar(
        conn,
        """DELETE Transacciones.TipoTransaccionCanal WHERE CodigoTipo='Pago_Credito';
           UPDATE Transacciones.TipoTransaccionCanal SET Permitido=1
           WHERE CodigoTipo='Desembolso_Credito';""",
    )
    aplicar(conn, _UP)
    assert [(f[0], f[2]) for f in catalogo(conn, _CREDITO)] == [
        ("Desembolso_Credito", True),
        ("Pago_Credito", False),
    ]


@pytest.mark.parametrize(
    "cambio",
    [
        "CodigoProcesamiento='210000'",
        "CodigoTipoAsiento='CREDITO_DESEMBOLSO'",
        "CodigoMovimientoCaja='DEPOSITO'",
        "PrefijoComprobante='SIS'",
        "PrefijoComprobante=NULL",
    ],
)
def test_una_fila_distinta_detiene_up_y_down(conn, cambio) -> None:
    aplicar(conn, _UP)
    ejecutar(
        conn,
        f"""UPDATE Transacciones.TipoTransaccionCanal SET {cambio}
            WHERE CodigoTipo='Desembolso_Credito'""",
    )
    rechaza(conn, _UP, "distinta de la acordada")
    rechaza(conn, _DOWN, "habilitada o cambi")
    assert "INCOMPATIBLE" in [f[-1] for f in verificar(conn)[1]]


@pytest.mark.parametrize(
    ("preparacion", "mensaje"),
    [
        ("UPDATE Canal.Canal SET Estado='I' WHERE CodigoCanal='SIS'", "canal SIS"),
        (
            "UPDATE Canal.Canal SET RequiereJornadaCaja=1 WHERE CodigoCanal='SIS'",
            "canal SIS",
        ),
        (
            "UPDATE Transacciones.TipoTransaccion SET Naturaleza='C' WHERE CodigoTipo='Pago_Credito'",
            "naturaleza es incompatible",
        ),
        (
            "UPDATE Transacciones.TipoTransaccion SET Estado='I' WHERE CodigoTipo='Desembolso_Credito'",
            "naturaleza es incompatible",
        ),
        (
            "UPDATE Contabilidad.PlantillaAsiento SET Estado=0 WHERE CodigoPlantilla='CREDITO_PAGO'",
            "plantilla",
        ),
        (
            "UPDATE Contabilidad.PlantillaAsiento SET IdTipoAsiento=15 WHERE IdPlantillaAsiento=36",
            "plantilla",
        ),
        (
            "UPDATE Transacciones.TipoTransaccionCanal SET PrefijoComprobante='PCR' WHERE CodigoTipo='Redencion_Certificado'",
            "prefijo DES o PCR",
        ),
    ],
)
def test_up_se_detiene_sin_cambios(conn, preparacion, mensaje) -> None:
    ejecutar(conn, preparacion)
    rechaza(conn, _UP, mensaje)


def test_exige_confirmar_la_base(conn) -> None:
    for valor in (None, "OtraBase"):
        confirmar_base(conn, valor)
        rechaza(conn, _UP, "Confirme la base")
        rechaza(conn, _DOWN, "Confirme la base")


def test_down_se_niega_si_esta_habilitada(conn) -> None:
    aplicar(conn, _UP)
    ejecutar(
        conn,
        """UPDATE Transacciones.TipoTransaccionCanal SET Permitido=1
           WHERE CodigoTipo='Pago_Credito'""",
    )
    rechaza(conn, _DOWN, "habilitada o cambi")


@pytest.mark.parametrize("estado", ["Completada", "Rechazada"])
def test_down_se_niega_con_transacciones(conn, estado) -> None:
    aplicar(conn, _UP)
    ejecutar(
        conn,
        f"""INSERT Transacciones.Transaccion (IdCanal,TipoTransaccion,Estado)
            SELECT {_SIS},'Pago_Credito','{estado}'""",
    )
    rechaza(conn, _DOWN, "Existen transacciones")


def test_up_dentro_de_la_transaccion_del_ejecutor(conn) -> None:
    """E0-01 abre una transacción por archivo: al revertirla no queda nada."""
    inicial = catalogo(conn)
    conn.autocommit = False
    aplicar(conn, _UP)
    assert catalogo(conn, _CREDITO) == _ACORDADO
    conn.rollback()
    assert catalogo(conn) == inicial
    conn.rollback()
    conn.autocommit = True


def test_los_productores_de_credito_aceptan_la_configuracion(conn) -> None:
    aplicar(conn, _UP)
    canal = conn.execute(f"SELECT {_SIS}").fetchval()
    base = conn.execute("SELECT DB_NAME()").fetchval()
    engine = create_engine(
        "mssql+pyodbc://",
        creator=lambda: pyodbc.connect(_ODBC + f"DATABASE={base}"),
        poolclass=NullPool,
    )
    # La configuración se lee antes de usar la orden; aquí no hace falta una real.
    productores = (
        ContabilidadDesembolso(canal, "ECU", None, 0),  # type: ignore[arg-type]
        DependenciasPago(canal, "ECU"),
    )
    with engine.connect() as sesion:
        for productor in productores:  # Permitido = 0
            with pytest.raises(HTTPException) as error:
                productor.cargar(sesion)
            assert error.value.status_code == 503
    ejecutar(
        conn,
        f"UPDATE Transacciones.TipoTransaccionCanal SET Permitido=1 WHERE IdCanal={canal}",
    )
    with engine.connect() as sesion:
        for productor in productores:
            productor.cargar(sesion)
    assert [(p.procesamiento, p.prefijo, p.evento) for p in productores] == [
        ("280000", "DES", "CREDITO_DESEMBOLSO_CUENTA"),
        ("500000", "PCR", "CREDITO_PAGO"),
    ]
    # El tipo de asiento en lugar de la plantilla deja el desembolso inoperante.
    ejecutar(
        conn,
        """UPDATE Transacciones.TipoTransaccionCanal SET CodigoTipoAsiento='CREDITO_DESEMBOLSO'
           WHERE CodigoTipo='Desembolso_Credito'""",
    )
    with engine.connect() as sesion, pytest.raises(HTTPException) as error:
        productores[0].cargar(sesion)
    assert error.value.status_code == 409


def verificar(conn: pyodbc.Connection) -> list[list[tuple]]:
    return ejecutar(conn, _VERIFICADOR.read_text(encoding="utf-8"))


def test_verificador_antes_y_despues(conn) -> None:
    antes = verificar(conn)
    assert len(antes) == 6
    assert antes[0][0][-1] == "OK"
    assert [f[-1] for f in antes[1]] == ["SIN APLICAR"] * 2
    aplicar(conn, _UP)
    despues = verificar(conn)
    assert [f[-1] for f in despues[1]] == ["OK"] * 2
    assert despues[2] == antes[2]
    assert [f[-1] for f in despues[3]] == ["OK", "ACTIVA SIN APROBACION"]
    assert {f[-1] for f in despues[5]} == {"PENDIENTE"}
