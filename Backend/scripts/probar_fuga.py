"""Prueba de fuga entre dos entidades. SOLO contra una copia desechable: escribe en ella.

Desde Backend, una vez por base:  FUGA_ODBC="<cadena ODBC>" python -m scripts.probar_fuga
La cadena es de un administrador de la copia (no usa Settings). Se niega si la base no se
llama `*_desechable` o no tiene la propiedad extendida de base `multientidad_desechable`=1:
    EXEC sys.sp_addextendedproperty @name = N'multientidad_desechable', @value = 1;
Requiere fases 1 y 3 y el SQL de generar_aislamiento aplicados. Deja en la copia: sin
CK_Entidad_UnaFila, entidad 2, un usuario de prueba en el rol y las políticas activas.
Salida: 0 sin fugas, 1 con fugas o falta de fase 3, 2 si no se pudo probar nada.
"""

import os
import sys
from collections.abc import Sequence
from typing import Any

from sqlalchemy import URL, Connection, create_engine, event, text
from sqlalchemy.exc import DBAPIError

from scripts.generar_aislamiento import ESQUEMA, ROL_APP
from scripts.verificar_aislamiento import _PREDICADOS_SQL, TABLAS_SQL, revisar

SUFIJO = "_desechable"
USUARIO = "multientidad_prueba_fuga"
BLOQUEADO, FK, SIN_PERMISO = "(33504)", "(547)", "(229)"


def es_desechable(nombre: str, marca: object) -> bool:
    return nombre.lower().endswith(SUFIJO) and str(marca) == "1"


def veredicto(error: str | None, esperado: str) -> str:
    """Solo el error esperado cuenta como protección; otro error no prueba nada."""
    if error is None:
        return "fuga"
    if esperado in error:
        return "ok"
    return "sin permiso" if SIN_PERMISO in error else "no concluyente"


def _contexto(conn: Connection, entidad: int | None) -> None:
    conn.execute(
        text("EXEC sys.sp_set_session_context @key=N'IdEntidad', @value=:v"),
        {"v": entidad},
    )


def _intento(conn: Connection, entidad: int, sql: str, parametros: Any = None) -> Any:
    """Ejecuta y revierte. Devuelve (filas afectadas, error)."""
    _contexto(conn, entidad)
    conn.commit()
    try:
        return conn.execute(text(sql), parametros or {}).rowcount, None
    except DBAPIError as exc:
        return 0, str(exc.orig)
    finally:
        conn.rollback()
        # El error puede haber cerrado la transacción: se asegura el usuario de prueba
        if conn.scalar(text("SELECT USER_NAME()")) != USUARIO:
            conn.execute(text(f"EXECUTE AS USER = N'{USUARIO}'"))
        conn.commit()


def _preparar(conn: Connection) -> None:
    conn.execute(
        text(
            "IF OBJECT_ID(N'Organizacion.CK_Entidad_UnaFila') IS NOT NULL "
            "ALTER TABLE Organizacion.Entidad DROP CONSTRAINT CK_Entidad_UnaFila"
        )
    )
    columnas = _columnas(conn, "Organizacion", "Entidad")
    otras = [c for c in columnas if c not in ("[IdEntidad]", "[IdOrganizacionWorkOS]")]
    conn.execute(
        text(
            "IF NOT EXISTS (SELECT 1 FROM Organizacion.Entidad WHERE IdEntidad = 2) "
            f"INSERT INTO Organizacion.Entidad ({', '.join(['[IdEntidad]', *otras])}) "
            f"SELECT {', '.join(['2', *otras])} FROM Organizacion.Entidad "
            "WHERE IdEntidad = 1"
        )
    )
    conn.execute(
        text(
            f"IF DATABASE_PRINCIPAL_ID(N'{USUARIO}') IS NULL "
            f"CREATE USER {USUARIO} WITHOUT LOGIN"
        )
    )
    conn.execute(text(f"ALTER ROLE {ROL_APP} ADD MEMBER {USUARIO}"))
    for politica in conn.scalars(
        text(
            "SELECT QUOTENAME(name) FROM sys.security_policies "
            f"WHERE schema_id = SCHEMA_ID(N'{ESQUEMA}')"
        )
    ).all():
        conn.execute(
            text(f"ALTER SECURITY POLICY {ESQUEMA}.{politica} WITH (STATE = ON)")
        )
    conn.commit()


def _columnas(conn: Connection, esquema: str, tabla: str) -> list[str]:
    """Columnas que admiten un INSERT explícito (sin identidad, calculadas ni rowversion)."""
    return list(
        conn.scalars(
            text(
                "SELECT QUOTENAME(name) FROM sys.columns WHERE object_id = OBJECT_ID(:t) "
                "AND is_identity = 0 AND is_computed = 0 AND system_type_id <> 189 "
                "AND generated_always_type = 0 ORDER BY column_id"
            ),
            {"t": f"[{esquema}].[{tabla}]"},
        )
    )


def _foraneas(conn: Connection) -> dict[tuple[str, str], list[tuple[str, bool]]]:
    """FK entre tablas con IdEntidad: (nombre, si la clave incluye IdEntidad)."""
    filas = conn.execute(
        text("""
        SELECT s.name, t.name, f.name,
               MAX(CASE WHEN c.name = N'IdEntidad' THEN 1 ELSE 0 END)
        FROM sys.foreign_keys AS f
        JOIN sys.tables AS t ON t.object_id = f.parent_object_id
        JOIN sys.schemas AS s ON s.schema_id = t.schema_id
        JOIN sys.foreign_key_columns AS k ON k.constraint_object_id = f.object_id
        JOIN sys.columns AS c ON c.object_id = k.parent_object_id
         AND c.column_id = k.parent_column_id
        WHERE COL_LENGTH(OBJECT_SCHEMA_NAME(f.referenced_object_id) + N'.'
              + OBJECT_NAME(f.referenced_object_id), N'IdEntidad') IS NOT NULL
          AND f.referenced_object_id <> OBJECT_ID(N'Organizacion.Entidad')
        GROUP BY s.name, t.name, f.name
    """)
    )
    resultado: dict[tuple[str, str], list[tuple[str, bool]]] = {}
    for esquema, tabla, nombre, compuesta in filas:
        resultado.setdefault((esquema, tabla), []).append((nombre, bool(compuesta)))
    return resultado


def _probar_tabla(
    conn: Connection,
    tabla: str,
    columnas: Sequence[str],
    foraneas: Sequence[tuple[str, bool]],
) -> list[tuple[str, str]]:
    """Devuelve (caso, veredicto) de una tabla Propia, ya como usuario de la aplicación."""

    def contar(entidad: int | None, donde: str = "") -> tuple[int | None, str | None]:
        _contexto(conn, entidad)
        try:
            return conn.scalar(text(f"SELECT COUNT_BIG(*) FROM {tabla}{donde}")), None
        except DBAPIError as exc:
            return None, str(exc.orig)

    casos = []
    sin_contexto, error = contar(None)
    if error:
        return [("lectura", "sin permiso" if SIN_PERMISO in error else error)]
    casos.append(("sin contexto", "ok" if sin_contexto == 0 else "fuga"))
    ajenas, _ = contar(2, " WHERE IdEntidad <> 2")
    casos.append(("lectura cruzada", "ok" if ajenas == 0 else "fuga"))
    propias, _ = contar(1)
    if not propias:
        return [*casos, ("control positivo", "sin datos")]
    casos.append(("control positivo", "ok"))

    for caso, sql in (
        ("actualización cruzada", f"UPDATE {tabla} SET IdEntidad = IdEntidad"),
        ("borrado cruzado", f"DELETE FROM {tabla} WHERE IdEntidad = 1"),
    ):
        afectadas, error = _intento(conn, 2, sql)
        if error is None:
            casos.append((caso, "ok" if afectadas == 0 else "fuga"))
        else:
            casos.append((caso, veredicto(error, BLOQUEADO)))
    _, error = _intento(conn, 1, f"UPDATE TOP (1) {tabla} SET IdEntidad = 2")
    casos.append(("cambio de entidad", veredicto(error, BLOQUEADO)))

    _contexto(conn, 1)
    fila = conn.execute(text(f"SELECT TOP (1) {', '.join(columnas)} FROM {tabla}"))
    valores = {f"p{i}": v for i, v in enumerate(fila.one())}
    insertar = (
        f"INSERT INTO {tabla} ({', '.join(columnas)}) "
        f"VALUES ({', '.join(':' + p for p in valores)})"
    )
    posicion = f"p{[c.lower() for c in columnas].index('[identidad]')}"
    # Contexto 2 escribiendo una fila de la entidad 1
    _, error = _intento(conn, 2, insertar, valores | {posicion: 1})
    casos.append(("inserción cruzada", veredicto(error, BLOQUEADO)))
    # Fila de la entidad 2 que apunta a padres de la entidad 1
    for nombre, compuesta in foraneas:
        if not compuesta:
            casos.append((f"FK {nombre}", "requiere fase 3"))
            continue
        _, error = _intento(conn, 2, insertar, valores | {posicion: 2})
        resultado = veredicto(error, FK)
        if resultado == "ok" and nombre not in str(error):
            resultado = "no concluyente"
        casos.append((f"FK {nombre}", resultado))
    return casos


def probar_pool(url: URL) -> list[tuple[str, str]]:
    """Contrato que debe cumplir la fase 2, con un motor propio (no el de la aplicación)."""
    casos = []
    for limpiar in (False, True):
        motor = create_engine(url, pool_size=1, max_overflow=0)
        if limpiar:

            def al_devolver(dbapi_conn: Any, *_: Any) -> None:
                dbapi_conn.cursor().execute(
                    "EXEC sys.sp_set_session_context @key=N'IdEntidad', @value=NULL"
                )

            event.listen(motor, "reset", al_devolver)
        leer = text("SELECT @@SPID, SESSION_CONTEXT(N'IdEntidad')")
        with motor.connect() as conn:
            _contexto(conn, 1)
            conn.commit()
            sesion = conn.execute(leer).one()[0]
        with motor.connect() as conn:
            misma, valor = conn.execute(leer).one()
        motor.dispose()
        if misma != sesion:
            casos.append(("pool", "no concluyente"))
        elif limpiar:
            casos.append(("pool con limpieza", "ok" if valor is None else "fuga"))
        else:
            # Control negativo: sin limpieza el contexto sobrevive en la conexión
            casos.append(
                ("pool sin limpieza conserva", "ok" if valor else "no concluyente")
            )
    return casos


def main() -> int:
    cadena = os.environ.get("FUGA_ODBC", "")
    if not cadena:
        print("Falta FUGA_ODBC (conexión a una copia desechable).")
        return 2
    url = URL.create("mssql+pyodbc", query={"odbc_connect": cadena})
    motor = create_engine(url, hide_parameters=True)
    with motor.connect() as conn:
        nombre, marca = conn.execute(
            text(
                "SELECT DB_NAME(), (SELECT CONVERT(nvarchar(10), value) "
                "FROM sys.extended_properties "
                "WHERE class = 0 AND name = N'multientidad_desechable')"
            )
        ).one()
        if not es_desechable(nombre, marca):
            print(f"Negado: {nombre} no está marcada como copia desechable.")
            return 2
        tablas = conn.execute(TABLAS_SQL).mappings().all()
        fallos = revisar(tablas, conn.execute(_PREDICADOS_SQL).mappings().all())
        if fallos:
            print("Cobertura incompleta (verificar_aislamiento):", *fallos, sep="\n  ")
            return 1
        _preparar(conn)
        propias = [f for f in tablas if f["grupo"] == "Propia"]
        columnas = {
            (f["esquema"], f["tabla"]): _columnas(conn, f["esquema"], f["tabla"])
            for f in propias
        }
        foraneas = _foraneas(conn)
        conn.commit()

        resultados = []
        conn.execute(text(f"EXECUTE AS USER = N'{USUARIO}'"))
        try:
            for clave, cols in columnas.items():
                tabla = f"[{clave[0]}].[{clave[1]}]"
                resultados += [
                    (tabla, caso, valor)
                    for caso, valor in _probar_tabla(
                        conn, tabla, cols, foraneas.get(clave, [])
                    )
                ]
        finally:
            conn.rollback()
            conn.execute(text("REVERT"))
            _contexto(conn, None)
            conn.commit()
    motor.dispose()
    resultados += [("(pool)", caso, valor) for caso, valor in probar_pool(url)]

    totales: dict[str, int] = {}
    for tabla, caso, valor in resultados:
        totales[valor] = totales.get(valor, 0) + 1
        if valor != "ok":
            print(f"{tabla} · {caso}: {valor}")
    print(f"{nombre}: {totales}")
    if totales.get("fuga") or totales.get("requiere fase 3"):
        return 1
    probadas = any(c == "control positivo" and v == "ok" for _, c, v in resultados)
    return 0 if probadas else 2


if __name__ == "__main__":
    sys.exit(main())
