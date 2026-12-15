"""E1-04 como única fuente de la asignación de cajeros, en SQL Server local descartable.

Cubre la regla de `agencias_repository` (agencia principal vigente, cajeros vigentes y
pertenencia a una agencia) para usuarios anteriores a E1-04, altas, cambios de rol,
traslados, agencias nuevas, bajas y asignaciones revocadas.
"""

import os
from uuid import uuid4

import pytest
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.engine import URL

from app.modules.auth import agencias_repository as e104

pytestmark = pytest.mark.skipif(
    os.getenv("E104_SQL_LOCAL") != "1", reason="Requiere SQL Server local explícito"
)

ESQUEMA = """
CREATE SCHEMA Organizacion;
GO
CREATE TABLE Organizacion.Usuarios (
    UsuarioID int PRIMARY KEY, Nombres varchar(60), Apellidos varchar(60),
    Estado varchar(10), KeyUsuario varchar(60), AgenciaID int, RolesWorkOS varchar(60)
);
CREATE TABLE Organizacion.UsuarioAgencia (
    UsuarioID int NOT NULL REFERENCES Organizacion.Usuarios(UsuarioID),
    IdAgencia char(3) NOT NULL,
    Activo bit NOT NULL DEFAULT (1),
    FechaAsignacion datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    AsignadoPor int NULL REFERENCES Organizacion.Usuarios(UsuarioID),
    Origen varchar(16) NOT NULL,
    PRIMARY KEY (UsuarioID, IdAgencia),
    CHECK (Origen IN ('Migracion', 'Administrador')),
    CHECK (Origen = 'Migracion' OR AsignadoPor IS NOT NULL)
);
"""
ADMIN = 1


def motor(base: str, **opciones):
    url = URL.create(
        "mssql+pyodbc",
        query={
            "odbc_connect": (
                "DRIVER={ODBC Driver 18 for SQL Server};SERVER=lpc:localhost;"
                f"DATABASE={base};Trusted_Connection=yes;TrustServerCertificate=yes;"
            )
        },
    )
    return create_engine(url, **opciones)


@pytest.fixture
def conn():
    nombre = f"E104_Caja_Lab_{uuid4().hex}"
    servidor = motor("master", isolation_level="AUTOCOMMIT")
    with servidor.connect() as admin:
        assert admin.scalar(text("SELECT CONNECTIONPROPERTY('net_transport')")) == (
            "Shared memory"
        )
        admin.exec_driver_sql(f"CREATE DATABASE [{nombre}]")
        lab = motor(nombre)
        try:
            with lab.connect() as conexion:
                for lote in ESQUEMA.strip().split("\nGO\n"):
                    conexion.exec_driver_sql(lote)
                conexion.exec_driver_sql(
                    "INSERT Organizacion.Usuarios VALUES "
                    "(1,'Admin','QA','Activo','admin',1,'ADMIN')"
                )
                conexion.commit()
                yield conexion
        finally:
            lab.dispose()
            admin.exec_driver_sql(
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{nombre}]"
            )
    servidor.dispose()


def _usuario(
    conn: Connection,
    id_: int,
    roles: str,
    agencia: int | None,
    *,
    estado: str = "Activo",
    llave: str | None = "llave",
) -> None:
    conn.execute(
        text(
            "INSERT Organizacion.Usuarios VALUES "
            "(:id, 'Nombre', :apellido, :estado, :llave, :agencia, :roles)"
        ),
        {
            "id": id_,
            "apellido": f"U{id_:03d}",
            "estado": estado,
            "llave": f"{llave}_{id_}" if llave else None,
            "agencia": agencia,
            "roles": roles,
        },
    )


def _migrado(conn: Connection, id_: int, agencia: str) -> None:
    """Copia hecha por la migración multiagencia (20261117)."""
    conn.execute(
        text(
            "INSERT Organizacion.UsuarioAgencia (UsuarioID, IdAgencia, Origen) "
            "VALUES (:id, :agencia, 'Migracion')"
        ),
        {"id": id_, "agencia": agencia},
    )


def _alta(conn: Connection, id_: int, roles: str, agencia: str) -> None:
    """AUT-06: el alta escribe la principal y su fila E1-04 en la misma transacción."""
    _usuario(conn, id_, roles, int(agencia))
    e104.guardar_asignacion(conn, id_, agencia, True, ADMIN)


def _traslado(conn: Connection, id_: int, anterior: str, nueva: str) -> None:
    """AUT-08: la agencia anterior queda inactiva y la nueva es la principal."""
    e104.guardar_asignacion(conn, id_, nueva, True, ADMIN)
    e104.principal(conn, id_, nueva)
    e104.guardar_asignacion(conn, id_, anterior, False, ADMIN)


def _asignado(conn: Connection, id_: int, agencia: str) -> bool:
    return (
        conn.scalar(
            text(
                "SELECT COUNT(*) FROM Organizacion.Usuarios u "
                f"WHERE u.UsuarioID = :id AND {e104.ASIGNADO_A_AGENCIA}"
            ),
            {"id": id_, "agencia": agencia},
        )
        == 1
    )


def test_usuario_anterior_a_e104_conserva_su_agencia_principal(conn):
    # Perfil del usuario 37 en Azure dev: CAJERO y CONTADOR, AgenciaID 1, sin filas E1-04
    _usuario(conn, 37, "CAJERO,CONTADOR", 1)
    assert e104.principal_institucional(conn, 37) == "001"
    assert e104.asignaciones(conn, 37) == ["001"]
    assert _asignado(conn, 37, "001") and not _asignado(conn, 37, "002")
    assert e104.tiene_cajeros_vigentes(conn, "001")
    assert not e104.tiene_cajeros_vigentes(conn, "002")


def test_usuario_migrado_y_cajero_nuevo_usan_sus_filas_e104(conn):
    _usuario(conn, 40, "CAJERO", 1)
    _migrado(conn, 40, "001")
    _alta(conn, 41, "CAJERO", "002")
    assert e104.principal_institucional(conn, 40) == "001"
    assert e104.principal_institucional(conn, 41) == "002"
    assert e104.tiene_cajeros_vigentes(conn, "002")
    # Las filas adicionales dan alcance, no otra agencia principal
    e104.guardar_asignacion(conn, 41, "003", True, ADMIN)
    assert e104.principal_institucional(conn, 41) == "002"
    assert _asignado(conn, 41, "003")
    assert not e104.tiene_cajeros_vigentes(conn, "003")


def test_rol_cajero_incorporado_despues_cuenta_sin_otra_sincronizacion(conn):
    _alta(conn, 42, "ASESOR", "004")
    assert e104.principal_institucional(conn, 42) == "004"
    assert not e104.tiene_cajeros_vigentes(conn, "004")
    conn.execute(
        text(
            "UPDATE Organizacion.Usuarios SET RolesWorkOS='ASESOR,CAJERO' WHERE UsuarioID=42"
        )
    )
    assert e104.tiene_cajeros_vigentes(conn, "004")
    # Y deja de contar en cuanto pierde el rol
    conn.execute(
        text("UPDATE Organizacion.Usuarios SET RolesWorkOS='ASESOR' WHERE UsuarioID=42")
    )
    assert not e104.tiene_cajeros_vigentes(conn, "004")


@pytest.mark.parametrize("migrado", [True, False])
def test_traslado_mueve_la_principal_y_libera_la_agencia_anterior(conn, migrado):
    _usuario(conn, 43, "CAJERO", 1)
    if migrado:
        _migrado(conn, 43, "001")
    _traslado(conn, 43, "001", "005")
    assert e104.principal_institucional(conn, 43) == "005"
    assert not _asignado(conn, 43, "001")
    assert not e104.tiene_cajeros_vigentes(conn, "001")
    assert e104.tiene_cajeros_vigentes(conn, "005")


def test_agencia_nueva_sin_cajeros_hasta_su_primera_alta(conn):
    assert not e104.tiene_cajeros_vigentes(conn, "010")
    _alta(conn, 44, "CAJERO", "010")
    assert e104.tiene_cajeros_vigentes(conn, "010")
    assert e104.principal_institucional(conn, 44) == "010"


@pytest.mark.parametrize(
    ("filas", "agencia"),
    [
        # Revocada en su principal: la fila inactiva impide el respaldo por AgenciaID
        ([("001", False)], 1),
        # Revocada después de un traslado incompleto: activa en otra agencia
        ([("001", False), ("002", True)], 1),
        # Todas revocadas
        ([("001", False), ("002", False)], 2),
    ],
)
def test_asignacion_revocada_no_se_elude_con_el_respaldo(conn, filas, agencia):
    _usuario(conn, 45, "CAJERO", agencia)
    for id_agencia, activa in filas:
        e104.guardar_asignacion(conn, 45, id_agencia, activa, ADMIN)
    assert e104.principal_institucional(conn, 45) is None
    assert not _asignado(conn, 45, f"{agencia:03d}")
    assert not e104.tiene_cajeros_vigentes(conn, f"{agencia:03d}")


@pytest.mark.parametrize(
    ("estado", "llave", "roles", "agencia", "cuenta"),
    [
        ("Activo", "llave", "CAJERO", 6, True),
        ("Inactivo", "llave", "CAJERO", 6, False),
        ("Bloqueado", "llave", "CAJERO", 6, False),
        ("Activo", "llave", "SUPERVISOR,CAJERO", 6, True),
        ("Activo", "llave", "CAJEROS", 6, False),
        ("Activo", "llave", "CAJERO", None, False),
    ],
)
def test_cajeros_vigentes_para_la_baja_de_agencias(
    conn, estado, llave, roles, agencia, cuenta
):
    _usuario(conn, 46, roles, agencia, estado=estado, llave=llave)
    assert e104.tiene_cajeros_vigentes(conn, "006") is cuenta


def test_sin_agencia_principal_no_hay_principal_vigente(conn):
    _usuario(conn, 47, "CAJERO", None)
    assert e104.principal_institucional(conn, 47) is None
    assert e104.principal_institucional(conn, 999) is None
