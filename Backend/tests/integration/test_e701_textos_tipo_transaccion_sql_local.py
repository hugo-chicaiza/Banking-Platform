"""E7-01 contra SQL Server local: 202612091900_e7401_textos_tipo_transaccion.

El laboratorio no tiene el catálogo heredado de Azure. Cada escenario crea la fila
`Desembolso_Credito` con los bytes exactos que dio el diagnóstico de Azure, aplica la
migración dentro de una transacción y la revierte: el laboratorio queda como estaba.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from tests.integration.test_autorizador_sql_local import aplicar
from tests.integration.test_persona_ventanilla_sql_local import motor

pytestmark = pytest.mark.skipif(
    os.getenv("E7_CAJ09_EXPORTACION_SQL") != "1",
    reason="Requiere la exportación institucional restaurada y la semilla CAJ-09.",
)

RAIZ = Path(__file__).resolve().parents[2]
MIGRACION = RAIZ / "migrations/cooperativa/202612091900_e7401_textos_tipo_transaccion"
TIPO = "Desembolso_Credito"
ANTERIOR = "Acreditación del crédito en la cuenta del socio".encode("cp1252")
NUEVO = "Acreditación del crédito en la cuenta del cliente".encode("cp1252")

CATALOGO = text("""
    SELECT CodigoTipo, CONVERT(varbinary(250), Nombre) AS Nombre,
           CONVERT(varbinary(250), Descripcion) AS Descripcion,
           Naturaleza, AfectaSaldo, Estado, EsReversible, RequierePresencia
    FROM Transacciones.TipoTransaccion ORDER BY CodigoTipo
""")
CANALES = text("""
    SELECT CodigoTipo, IdCanal, Permitido, CodigoProcesamiento, CodigoTipoAsiento,
           CodigoMovimientoCaja, PrefijoComprobante
    FROM Transacciones.TipoTransaccionCanal ORDER BY CodigoTipo, IdCanal
""")


def foto(conn: Connection) -> tuple[list[tuple], list[tuple], int]:
    return (
        [tuple(f) for f in conn.execute(CATALOGO)],
        [tuple(f) for f in conn.execute(CANALES)],
        int(conn.scalar(text("SELECT COUNT(*) FROM Transacciones.Transaccion")) or 0),
    )


def descripcion(conn: Connection) -> bytes | None:
    valor = conn.scalar(
        text("""
        SELECT CONVERT(varbinary(250), Descripcion)
        FROM Transacciones.TipoTransaccion WHERE CodigoTipo=:tipo
        """),
        {"tipo": TIPO},
    )
    return bytes(valor) if valor is not None else None


def fijar_descripcion(conn: Connection, valor: bytes | str) -> None:
    conn.execute(
        text("""
        UPDATE Transacciones.TipoTransaccion
        SET Descripcion = CONVERT(varchar(250), CONVERT(varbinary(250), :valor))
        WHERE CodigoTipo=:tipo
        """),
        {
            "valor": valor if isinstance(valor, bytes) else valor.encode("cp1252"),
            "tipo": TIPO,
        },
    )


def crear_fila_azure(conn: Connection) -> None:
    """La fila de Azure, con un permiso SIS para comprobar que no se toca."""
    if conn.scalar(
        text("SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo=:t"),
        {"t": TIPO},
    ):
        pytest.skip("El laboratorio ya tiene Desembolso_Credito.")
    conn.execute(
        text("""
        INSERT Transacciones.TipoTransaccion
            (CodigoTipo, Nombre, Naturaleza, AfectaSaldo, Descripcion, Estado)
        VALUES (:tipo, 'Desembolso de crédito', 'C', 1, 'x', 'A')
        """),
        {"tipo": TIPO},
    )
    fijar_descripcion(conn, ANTERIOR)
    conn.execute(
        text("""
        INSERT Transacciones.TipoTransaccionCanal
            (CodigoTipo, IdCanal, Permitido, CodigoProcesamiento, CodigoTipoAsiento,
             CodigoMovimientoCaja, PrefijoComprobante)
        SELECT :tipo, IdCanal, 1, '210000', 'CAJA_DEPOSITO', NULL, 'SIS'
        FROM Canal.Canal WHERE CodigoCanal = 'SIS'
        """),
        {"tipo": TIPO},
    )


def migrar(conn: Connection, sentido: str) -> None:
    aplicar(conn, Path(f"{MIGRACION}.{sentido}.sql"))


def codigo_error(conn: Connection, sentido: str) -> str:
    with pytest.raises(DBAPIError) as error:
        migrar(conn, sentido)
    return str(error.value.orig)


@pytest.fixture
def conn() -> Iterator[Connection]:
    with motor().connect() as conexion:
        tx = conexion.begin()
        try:
            if conexion.scalar(
                text("SELECT CONVERT(int,SERVERPROPERTY('EngineEdition'))")
            ) in (5, 8):
                pytest.fail("Solo SQL Server local")
            yield conexion
        finally:
            if tx.is_active:
                tx.rollback()


def test_aplica_solo_esa_descripcion_idempotente_y_reversible(conn: Connection) -> None:
    crear_fila_azure(conn)
    antes = foto(conn)

    migrar(conn, "up")
    assert descripcion(conn) == NUEVO
    despues = foto(conn)
    # Solo cambia la Descripcion de Desembolso_Credito: códigos, nombres, banderas,
    # permisos de canal (incluido SIS) y transacciones quedan iguales.
    assert despues[1:] == antes[1:]
    cambiadas = [(a, d) for a, d in zip(antes[0], despues[0], strict=True) if a != d]
    assert len(cambiadas) == 1
    original, nueva = cambiadas[0]
    assert original[0] == nueva[0] == TIPO
    assert original[:2] + original[3:] == nueva[:2] + nueva[3:]

    migrar(conn, "up")
    assert foto(conn) == despues

    migrar(conn, "down")
    assert descripcion(conn) == ANTERIOR
    assert foto(conn) == antes
    migrar(conn, "down")
    assert foto(conn) == antes


def test_sin_contexto_de_migracion_no_escribe(conn: Connection) -> None:
    crear_fila_azure(conn)
    with pytest.raises(DBAPIError) as error:
        conn.exec_driver_sql(Path(f"{MIGRACION}.up.sql").read_text(encoding="utf-8"))
    assert "57476" in str(error.value.orig)


@pytest.mark.parametrize(
    "actual",
    [
        "Acreditacion del credito en la cuenta del socio",  # sin tildes
        "Acreditación del crédito en la cuenta del socio ",  # espacio final
        "ACREDITACIÓN DEL CRÉDITO EN LA CUENTA DEL SOCIO",  # mayúsculas
        "Texto editado a mano",
    ],
)
def test_texto_actual_desconocido_detiene(conn: Connection, actual: str) -> None:
    crear_fila_azure(conn)
    fijar_descripcion(conn, actual)
    assert "57478" in codigo_error(conn, "up")


def test_reversion_sobre_valor_desconocido_detiene(conn: Connection) -> None:
    crear_fila_azure(conn)
    migrar(conn, "up")
    fijar_descripcion(conn, "Texto editado a mano")
    assert "57478" in codigo_error(conn, "down")


def test_sin_la_fila_no_hace_nada(conn: Connection) -> None:
    if conn.scalar(
        text("SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo=:t"),
        {"t": TIPO},
    ):
        pytest.skip("El laboratorio ya tiene Desembolso_Credito.")
    antes = foto(conn)
    migrar(conn, "up")
    assert foto(conn) == antes
    migrar(conn, "down")
    assert foto(conn) == antes


def test_otra_palabra_socio_fuera_del_mapeo_detiene(conn: Connection) -> None:
    crear_fila_azure(conn)
    conn.execute(
        text("""
        UPDATE Transacciones.TipoTransaccion SET Descripcion = 'Pago a socios'
        WHERE CodigoTipo = 'Deposito'
        """)
    )
    assert "57479" in codigo_error(conn, "up")


def test_fragmento_dentro_de_otra_palabra_no_cuenta(conn: Connection) -> None:
    crear_fila_azure(conn)
    conn.execute(
        text("""
        UPDATE Transacciones.TipoTransaccion SET Descripcion = 'Dato socioeconómico'
        WHERE CodigoTipo = 'Deposito'
        """)
    )
    migrar(conn, "up")
    assert descripcion(conn) == NUEVO


@pytest.mark.parametrize("sentido", ["up", "down"])
def test_script_con_otra_codificacion_no_escribe(
    conn: Connection, sentido: str
) -> None:
    """Tildes alteradas (UTF-8 leído como Windows-1252): se detiene antes de escribir."""
    crear_fila_azure(conn)
    if sentido == "down":
        migrar(conn, "up")
    sql = Path(f"{MIGRACION}.{sentido}.sql").read_text(encoding="utf-8")
    correcto = "Acreditación del crédito en la cuenta del cliente"
    alterado = correcto.encode("utf-8").decode("cp1252")
    assert sql.count(correcto) >= 1
    conn.exec_driver_sql(
        "EXEC sys.sp_set_session_context N'migration_database', ?",
        (conn.scalar(text("SELECT DB_NAME()")),),
    )
    with pytest.raises(DBAPIError) as error:
        conn.exec_driver_sql(sql.replace(f"N'{correcto}'", f"N'{alterado}'"))
    assert "57477" in str(error.value.orig)
