"""Prueba de fuga entre dos entidades. SOLO contra una copia desechable: escribe en ella.

Desde Backend, una vez por base:  FUGA_ODBC="<cadena ODBC>" python -m scripts.probar_fuga
La cadena es de un administrador de la copia (no usa Settings). Se niega si la base no se
llama `*_desechable` o no tiene la propiedad extendida de base `multientidad_desechable`=1:
    EXEC sys.sp_addextendedproperty @name = N'multientidad_desechable', @value = 1;
Requiere fases 1 y 3 y el SQL de generar_aislamiento aplicados. Si la entidad 2 ya tiene
datos (mismas claves naturales que la 1), las pruebas de escritura quitan sus filas dentro
de la transacción que revierten. Deja en la copia: sin
CK_Entidad_UnaFila, entidad 2, dos usuarios de prueba y las políticas activas.
Salida: 0 todo comprobado, 1 con fugas o falta de fase 3, 2 si algo quedó sin probar.
"""

import os
import re
import sys
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import URL, Connection, create_engine, event, text
from sqlalchemy.exc import DBAPIError

from scripts.generar_aislamiento import ESQUEMA, ROL_APP, _c
from scripts.verificar_aislamiento import _PREDICADOS_SQL, TABLAS_SQL, revisar

SUFIJO = "_desechable"
USUARIO = "multientidad_prueba_fuga"
# Para las tablas que el rol de aplicación no puede leer o escribir: el predicado se
# comprueba igual con un principal que sí tiene el permiso y no está exento
ESCRITOR = "multientidad_prueba_escritura"
BLOQUEADO, FK, SIN_PERMISO = "(33504)", "(547)", "(229)"
CATEGORIAS = (
    "lectura cruzada",
    "actualización cruzada",
    "inserción cruzada",
    "cambio de entidad",
    "FK",
    "pool con limpieza",
)


_NUMERO = re.compile(r"\((\d{3,6})\)(?=\s*\(SQL|; \[)")


def es_desechable(nombre: str, marca: object) -> bool:
    return nombre.lower().endswith(SUFIJO) and str(marca) == "1"


def veredicto(error: str | None, esperado: str) -> str:
    """Solo el error esperado cuenta como protección; otro error no prueba nada."""
    if error is None:
        return "fuga"
    if esperado in error:
        return "ok"
    if SIN_PERMISO in error:
        return "sin permiso"
    # Solo el número del motor: el texto puede llevar datos
    numeros = ", ".join(dict.fromkeys(_NUMERO.findall(error)))
    return f"no concluyente (error {numeros})" if numeros else "no concluyente"


def resolver(resultados: Sequence[tuple[str, str, str]]) -> tuple[int, list[str]]:
    """Código de salida y lo que quedó sin probar, a partir de (tabla, caso, veredicto)."""
    if any(v in ("fuga", "requiere fase 3") for _, _, v in resultados):
        return 1, []
    faltan = [f"{t} · {c}: {v}" for t, c, v in resultados if v != "ok"]
    logrados = {
        "FK" if c.startswith("FK ") else c for _, c, v in resultados if v == "ok"
    }
    faltan += [f"sin ningún caso de {c}" for c in CATEGORIAS if c not in logrados]
    con_datos = {t for t, c, v in resultados if c == "control positivo" and v == "ok"}
    bloqueadas = {
        t
        for t, c, v in resultados
        if c in ("inserción cruzada", "cambio de entidad") and v == "ok"
    }
    faltan += [f"{t}: sin bloqueo comprobado" for t in sorted(con_datos - bloqueadas)]
    return (2 if faltan else 0), faltan


def _contexto(conn: Connection, entidad: int | None) -> None:
    # sql_variant: el driver no deduce el tipo, ni de un NULL ni de un valor
    if entidad is None:
        conn.execute(
            text("EXEC sys.sp_set_session_context @key=N'IdEntidad', @value=NULL")
        )
        return
    conn.execute(
        text(
            "DECLARE @e smallint = :v; "
            "EXEC sys.sp_set_session_context @key=N'IdEntidad', @value=@e"
        ),
        {"v": entidad},
    )


def _como(conn: Connection, usuario: str) -> None:
    conn.execute(text("REVERT"))
    conn.execute(text(f"EXECUTE AS USER = N'{usuario}'"))


def _intento(
    conn: Connection,
    entidad: int | None,
    sql: str,
    parametros: Any = None,
    leer: bool = False,
    antes: Sequence[str] = (),
    muestra: str = "",
) -> tuple[Any, str | None]:
    """Ejecuta y revierte. Devuelve (filas afectadas, o la primera fila si `leer`; error).

    Va con el usuario de la aplicación y, solo si le falta el permiso, con el de escritura.
    `antes` lo ejecuta el administrador y `muestra` el usuario con el contexto de la
    entidad 1, todo en la transacción que se revierte.
    """
    valor, error = None, None
    for usuario in (USUARIO, ESCRITOR):
        try:
            conn.execute(text("REVERT"))
            for previa in antes:
                conn.execute(text(previa))
            conn.execute(text(f"EXECUTE AS USER = N'{usuario}'"))
            if muestra:
                _contexto(conn, 1)
                conn.execute(text(muestra))
            _contexto(conn, entidad)
            resultado = conn.execute(text(sql), parametros or {})
            valor = resultado.first() if leer else resultado.rowcount
            error = None
        except DBAPIError as exc:
            valor, error = None, str(exc.orig)
        finally:
            conn.rollback()
        if error is None or SIN_PERMISO not in error:
            break
    _como(conn, USUARIO)
    conn.commit()
    return valor, error


_CONTEXTO_B = (
    "DECLARE @e smallint = 2; "
    "EXEC sys.sp_set_session_context @key=N'IdEntidad', @value=@e"
)


def _sin_filas_de_b(tabla: str, referidas: Sequence[str]) -> list[str]:
    """Sentencias previas de un intento: quitan las filas de la entidad 2 para que sus
    claves naturales, iguales a las de la 1, no tapen lo que se prueba."""
    return [
        _CONTEXTO_B,
        *referidas,
        f"DISABLE TRIGGER ALL ON {tabla}",
        f"DELETE FROM {tabla} WHERE IdEntidad = 2",  # nosec B608
    ]


_OTRO_RUC = "STUFF([RUC], 1, 1, CASE WHEN LEFT([RUC], 1) = '9' THEN '8' ELSE '9' END)"


# Los `nosec B608`: los identificadores salen del catálogo, con QUOTENAME o `_c`; el resto
# son constantes del módulo y los valores van como parámetros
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
            "IF NOT EXISTS (SELECT 1 FROM Organizacion.Entidad WHERE IdEntidad = 2) "  # nosec B608
            f"INSERT INTO Organizacion.Entidad ({', '.join(['[IdEntidad]', *otras])}) "
            # RUC es único: la copia necesita otro valor
            f"SELECT {', '.join(['2', *(_OTRO_RUC if c == '[RUC]' else c for c in otras)])} "
            "FROM Organizacion.Entidad "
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
    conn.execute(
        text(
            f"IF DATABASE_PRINCIPAL_ID(N'{ESCRITOR}') IS NULL "
            f"CREATE USER {ESCRITOR} WITHOUT LOGIN"
        )
    )
    for rol in ("db_datareader", "db_datawriter"):
        conn.execute(text(f"ALTER ROLE {rol} ADD MEMBER {ESCRITOR}"))
    for politica in conn.scalars(
        text(
            "SELECT QUOTENAME(name) FROM sys.security_policies "  # nosec B608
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
            {"t": f"{_c(esquema)}.{_c(tabla)}"},
        )
    )


Foranea = tuple[str, list[str], tuple[str, str]]


def _foraneas(conn: Connection) -> dict[tuple[str, str], list[Foranea]]:
    """FK entre tablas con IdEntidad: (nombre, columnas, tabla referida), con IdEntidad
    entre las columnas si es compuesta."""
    filas = conn.execute(
        text("""
        SELECT s.name, t.name, f.name, QUOTENAME(c.name),
               OBJECT_SCHEMA_NAME(f.referenced_object_id),
               OBJECT_NAME(f.referenced_object_id)
        FROM sys.foreign_keys AS f
        JOIN sys.tables AS t ON t.object_id = f.parent_object_id
        JOIN sys.schemas AS s ON s.schema_id = t.schema_id
        JOIN sys.foreign_key_columns AS k ON k.constraint_object_id = f.object_id
        JOIN sys.columns AS c ON c.object_id = k.parent_object_id
         AND c.column_id = k.parent_column_id
        WHERE COL_LENGTH(OBJECT_SCHEMA_NAME(f.referenced_object_id) + N'.'
              + OBJECT_NAME(f.referenced_object_id), N'IdEntidad') IS NOT NULL
          AND f.referenced_object_id <> OBJECT_ID(N'Organizacion.Entidad')
        ORDER BY s.name, t.name, f.name, k.constraint_column_id
    """)
    )
    claves: dict[tuple[str, str], dict[str, tuple[list[str], tuple[str, str]]]] = {}
    for esquema, tabla, nombre, columna, ref_esquema, ref_tabla in filas:
        propias = claves.setdefault((esquema, tabla), {})
        propias.setdefault(nombre, ([], (ref_esquema, ref_tabla)))[0].append(columna)
    return {
        tabla: [(nombre, *datos) for nombre, datos in fks.items()]
        for tabla, fks in claves.items()
    }


def _referencias(conn: Connection) -> dict[tuple[str, str], list[str]]:
    """Por tabla referida, cómo apagar las FK que le apuntan."""
    filas = conn.execute(
        text("""
        SELECT rs.name, rt.name,
               N'ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name)
               + N' NOCHECK CONSTRAINT ' + QUOTENAME(f.name)
        FROM sys.foreign_keys AS f
        JOIN sys.tables AS t ON t.object_id = f.parent_object_id
        JOIN sys.schemas AS s ON s.schema_id = t.schema_id
        JOIN sys.tables AS rt ON rt.object_id = f.referenced_object_id
        JOIN sys.schemas AS rs ON rs.schema_id = rt.schema_id
    """)
    )
    apagar: dict[tuple[str, str], list[str]] = {}
    for esquema, tabla, sentencia in filas:
        apagar.setdefault((esquema, tabla), []).append(sentencia)
    return apagar


def _probar_tabla(
    conn: Connection,
    tabla: str,
    columnas: Sequence[str],
    foraneas: Sequence[Foranea],
    referidas: Sequence[str] = (),
    apagar: Mapping[tuple[str, str], Sequence[str]] | None = None,
) -> list[tuple[str, str]]:
    """Devuelve (caso, veredicto) de una tabla Propia.

    Para que lo que rechace sea la política y no otra cosa (FK compuestas, únicos,
    disparadores de inmutabilidad), los casos de escritura apagan restricciones y
    disparadores dentro de la transacción que se revierte, y copian filas en el propio
    motor. `referidas` apaga las FK que apuntan a la tabla.
    """

    def contar(entidad: int | None, donde: str = "") -> tuple[Any, str | None]:
        sql = f"SELECT COUNT_BIG(*) FROM {tabla}{donde}"  # nosec B608
        fila, error = _intento(conn, entidad, sql, leer=True)
        return (None if fila is None else fila[0]), error

    casos = []
    sin_contexto, error = contar(None)
    if error:
        # Sin el texto del error: puede llevar datos y la salida va a logs públicos
        return [("lectura", veredicto(error, BLOQUEADO))]
    casos.append(("sin contexto", "ok" if sin_contexto == 0 else "fuga"))
    ajenas, _ = contar(2, " WHERE IdEntidad <> 2")
    casos.append(("lectura cruzada", "ok" if ajenas == 0 else "fuga"))
    propias, _ = contar(1)
    if not propias:
        return [*casos, ("control positivo", "sin datos")]
    casos.append(("control positivo", "ok"))
    de_b, _ = contar(2)
    if de_b:
        ajenas_a, _ = contar(1, " WHERE IdEntidad <> 1")
        casos.append(("lectura cruzada desde A", "ok" if ajenas_a == 0 else "fuga"))
    vaciar = _sin_filas_de_b(tabla, referidas) if de_b else []

    aislar = [
        f"ALTER TABLE {tabla} NOCHECK CONSTRAINT ALL",
        f"DISABLE TRIGGER ALL ON {tabla}",
    ]
    for caso, sql in (
        (
            "actualización cruzada",
            f"UPDATE {tabla} SET IdEntidad = IdEntidad WHERE IdEntidad <> 2",  # nosec B608
        ),
        ("borrado cruzado", f"DELETE FROM {tabla} WHERE IdEntidad = 1"),  # nosec B608
    ):
        afectadas, error = _intento(conn, 2, sql, antes=aislar)
        if error is None:
            casos.append((caso, "ok" if afectadas == 0 else "fuga"))
        else:
            casos.append((caso, veredicto(error, BLOQUEADO)))
    cambio = f"UPDATE TOP (1) {tabla} SET IdEntidad = 2"  # nosec B608
    _, error = _intento(conn, 1, cambio, antes=[*aislar, *referidas, *vaciar])
    casos.append(("cambio de entidad", veredicto(error, BLOQUEADO)))

    lista = ", ".join(columnas)
    # La misma fila, como de la entidad 2
    ajena = ", ".join("2" if c.lower() == "[identidad]" else c for c in columnas)
    # Contexto 1 escribiendo una fila de la entidad 2
    insertar = f"INSERT INTO {tabla} ({lista}) SELECT TOP (1) {ajena} FROM {tabla}"  # nosec B608
    _, error = _intento(conn, 1, insertar, antes=[*aislar, *vaciar])
    casos.append(("inserción cruzada", veredicto(error, BLOQUEADO)))
    # Fila de la entidad 2 que apunta a padres de la entidad 1
    for nombre, claves, padre in foraneas:
        propias_fk = [c for c in claves if c.lower() != "[identidad]"]
        if len(propias_fk) == len(claves):
            casos.append((f"FK {nombre}", "requiere fase 3"))
            continue
        # Con un NULL en la clave SQL Server no la comprueba: no serviría de muestra
        donde = " WHERE " + " AND ".join(f"{c} IS NOT NULL" for c in propias_fk)
        con_clave, _ = contar(1, donde)
        if not con_clave:
            casos.append((f"FK {nombre}", "sin datos"))
            continue
        referida = f"{_c(padre[0])}.{_c(padre[1])}"
        vaciar_padre: list[str] = []
        if referida != tabla:
            del_padre, _ = _intento(
                conn,
                2,
                f"SELECT COUNT_BIG(*) FROM {referida} WHERE IdEntidad = 2",  # nosec B608
                leer=True,
            )
            if del_padre is not None and del_padre[0]:
                vaciar_padre = _sin_filas_de_b(referida, (apagar or {}).get(padre, []))
        _, error = _intento(
            conn,
            2,
            f"INSERT INTO {tabla} ({lista}) SELECT {ajena} FROM #muestra",  # nosec B608
            antes=[
                *aislar,
                *vaciar,
                *vaciar_padre,
                f"ALTER TABLE {tabla} CHECK CONSTRAINT {_c(nombre)}",
            ],
            muestra=f"SELECT TOP (1) {lista} INTO #muestra FROM {tabla}{donde}",  # nosec B608
        )
        resultado = veredicto(error, FK)
        if resultado == "ok" and nombre not in str(error):
            resultado = "no concluyente"
        casos.append((f"FK {nombre}", resultado))
    return casos


def _control_sin_filtro(conn: Connection, tabla: str, politica: str) -> str:
    """Control negativo: al quitar el FILTER de la tabla, la lectura cruzada tiene que ver
    filas. El `DROP` se revierte con la transacción. Sin esto, la batería no prueba que
    detectaría la falta de un filtro."""
    fila, error = _intento(
        conn,
        2,
        f"SELECT COUNT_BIG(*) FROM {tabla} WHERE IdEntidad <> 2",  # nosec B608
        leer=True,
        antes=[f"ALTER SECURITY POLICY {politica} DROP FILTER PREDICATE ON {tabla}"],
    )
    return "ok" if error is None and fila[0] > 0 else "no concluyente"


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
        # pyodbc no lee sql_variant
        leer = text("SELECT @@SPID, CONVERT(int, SESSION_CONTEXT(N'IdEntidad'))")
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
        predicados = conn.execute(_PREDICADOS_SQL).mappings().all()
        fallos = revisar(tablas, predicados)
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
        referidas = _referencias(conn)
        filtros = {
            (p["esquema"], p["tabla"]): f"{ESQUEMA}.{_c(p['politica'])}"
            for p in predicados
            if p["clase"] == "FILTER"
        }
        conn.commit()

        resultados = []
        conn.execute(text(f"EXECUTE AS USER = N'{USUARIO}'"))
        try:
            for clave, cols in columnas.items():
                tabla = f"{_c(clave[0])}.{_c(clave[1])}"
                casos = _probar_tabla(
                    conn,
                    tabla,
                    cols,
                    foraneas.get(clave, []),
                    referidas.get(clave, []),
                    referidas,
                )
                if ("control positivo", "ok") in casos:
                    valor = _control_sin_filtro(conn, tabla, filtros[clave])
                    casos.append(("control sin filtro", valor))
                resultados += [(tabla, caso, valor) for caso, valor in casos]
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
    codigo, faltan = resolver(resultados)
    for falta in faltan:
        print(f"sin probar: {falta}")
    return codigo


if __name__ == "__main__":
    sys.exit(main())
