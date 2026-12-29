"""Genera el SQL de aislamiento por entidad (fase 4). No ejecuta nada.

Desde Backend: python -m scripts.generar_aislamiento --salida <carpeta>
Lee el catálogo de las bases configuradas en Settings (grupo `multientidad` de cada tabla,
rutinas y secuencias) y el código de `app/` para los permisos del rol de aplicación.

Emite por base: la base del aislamiento, una política por esquema (STATE = OFF) con su
reversión, un archivo para activar y otro para desactivar cada esquema, y el rol de
aplicación. El SQL exige la confirmación de base de
scripts/sql/multientidad/confirmar_base.sql. Orden de reversión: políticas, rol, base.
"""

import argparse
import ast
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.core.database.db import get_engine
from app.modules.plataforma.semillas import (
    TABLAS_COOPERATIVA,
    TABLAS_SEGURIDAD,
    TABLAS_SOLO_LEIDAS,
)
from app.modules.productos.programacion import TABLAS

ESQUEMA = "Aislamiento"
ROL_APP = "multientidad_aplicacion"
ROL_LECTURA = "multientidad_lectura_total"
# Usuario solo lector que exporta los respaldos (ver docs/E0-02-respaldos.md)
USUARIO_RESPALDOS = "AdminRespaldos"
# Con RLS, exportar pide DBCC SHOW_STATISTICS, que solo admite dueños o este rol (SELECT no
# basta). El rol trae DDL: la negacion manda sobre el rol. ALTER sobre la base cubre
# esquemas y objetos; el resto son los permisos del rol que ALTER no cubre
ROL_ESTADISTICAS = "db_ddladmin"
NEGADOS_RESPALDOS = (
    "ALTER",
    "ALTER ANY SECURITY POLICY",
    "ALTER LEDGER",
    "ENABLE LEDGER",
    "CHECKPOINT",
    "REFERENCES",
)
# Azure SQL los trae con el rol y SQL Server 2022 no los conoce: se niegan si existen
NEGADOS_SI_EXISTEN = ("ALTER ANY EXTERNAL MODEL", "CREATE EXTERNAL MODEL")

_BACKEND = Path(__file__).resolve().parents[1]
# El ejecutor de migraciones usa otro login; las etiquetas de auditoría no son consultas
_FUERA = {"core/migraciones", "modules/auditoria/tipos_objetivo.py"}
# El corte E201 usa su propio principal y su propio rol
_PRINCIPAL_PROPIO = {"modules/contabilidad/corte_workos.py": "e201"}

_N = r"\[?([A-Za-z_]\w*)\]?\.\[?([A-Za-z_]\w*)\]?"
_REF = re.compile(rf"(?<![\w.@#\]])(?={_N})")
# Con `INTO` van INSERT INTO, MERGE INTO y OUTPUT ... INTO
_INSERT = re.compile(rf"\b(?:INSERT(?:\s+INTO)?|INTO)\s+{_N}", re.IGNORECASE)
_MERGE = re.compile(rf"\bMERGE\s+(?:INTO\s+)?{_N}", re.IGNORECASE)
# Toda sentencia UPDATE o DELETE: su destino tiene que resolverse
_CAMBIO = re.compile(
    r"\b(UPDATE|DELETE)\b(?=\s)(?:\s+TOP\s*\((?:[^()]|\([^()]*\))*\))?(?:\s+FROM\b)?\s*",
    re.IGNORECASE,
)
# No son sentencias: ramas de MERGE, FOR UPDATE y eventos de disparador
_NO_ES_SENTENCIA = re.compile(
    r"(?:\b(?:THEN|FOR|AFTER|INSTEAD\s+OF)|,)\s*$", re.IGNORECASE
)
_COMENTARIO = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)

# Mismo nombre en las dos bases: el código solo lo escribe en CooperativaDB; en SeguridadDB
# es el registro que decide el aislamiento y el rol solo lo lee
_SOLO_LECTURA = {"seguridad": {("organizacion", "entidad")}}

# El único módulo que interpola el nombre de la tabla (sale de su propio `TABLAS`)
_INTERPOLADO = "modules/productos/programacion.py"

Objeto = tuple[str, str]


def _resolver(sql: str, desde: int, alias: str) -> Objeto | None:
    """Tabla detrás de un alias o de una expresión común (`UPDATE alias SET`)."""
    directo = re.compile(
        rf"\b(?:FROM|JOIN)\s+{_N}(?:\s+AS)?\s+{alias}\b", re.IGNORECASE
    ).search(sql, desde) or re.search(
        rf"\b{alias}\s+AS\s*\(.*?\bFROM\s+{_N}", sql, re.IGNORECASE | re.DOTALL
    )
    return (directo[1], directo[2]) if directo else None


def analizar(
    sql: str, interpoladas: bool = False
) -> tuple[set[Objeto], set[tuple[str, str, str]]]:
    """Referencias `Esquema.Objeto` y escrituras (acción, esquema, tabla) de un texto.

    `interpoladas`: admite `UPDATE {tabla}`, cuyos nombres se declaran aparte.
    """
    sql = _COMENTARIO.sub(" ", sql)
    refs = {(m[1], m[2]) for m in _REF.finditer(sql)}
    escrituras = {("INSERT", m[1], m[2]) for m in _INSERT.finditer(sql)}
    for m in _MERGE.finditer(sql):
        for accion in ("INSERT", "UPDATE", "DELETE"):
            if re.search(rf"\bTHEN\s+{accion}\b", sql, re.IGNORECASE):
                escrituras.add((accion, m[1], m[2]))
    for m in _CAMBIO.finditer(sql):
        if _NO_ES_SENTENCIA.search(sql, 0, m.start()):
            continue
        resto = sql[m.end() :]
        # Variables de tabla y temporales no llevan permisos
        if resto.startswith(("@", "#")) or (interpoladas and resto.startswith("{")):
            continue
        if nombre := re.match(_N, resto):
            destino = (nombre[1], nombre[2])
        else:
            alias = re.match(r"\w+", resto)
            destino = _resolver(sql, m.end(), alias[0]) if alias else None
        if destino is None:
            raise ValueError(f"destino sin resolver: {sql[m.start() :][:80]!r}")
        escrituras.add((m[1].upper(), destino[0], destino[1]))
    return refs, escrituras


def _textos(fuente: str) -> tuple[list[str], set[Objeto]]:
    """Cadenas de un módulo (sin docstrings) y tablas declaradas con `table()`."""
    arbol = ast.parse(fuente)
    sueltas = {id(n.value) for n in ast.walk(arbol) if isinstance(n, ast.Expr)}
    textos, declaradas = [], set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.JoinedStr):
            partes = [v for v in nodo.values if isinstance(v, ast.Constant)]
            sueltas |= {id(v) for v in partes}
            textos.append(
                "".join(
                    str(v.value) if isinstance(v, ast.Constant) else "{}"
                    for v in nodo.values
                )
            )
        elif isinstance(nodo, ast.Constant) and isinstance(nodo.value, str):
            if id(nodo) not in sueltas:
                textos.append(nodo.value)
        elif isinstance(nodo, ast.Call) and getattr(nodo.func, "id", None) == "table":
            esquema = [k.value for k in nodo.keywords if k.arg == "schema"]
            # El catálogo del sistema solo se lee: no es una tabla que se escriba
            if esquema and ast.literal_eval(esquema[0]) != "sys":
                declaradas.add(
                    (ast.literal_eval(esquema[0]), ast.literal_eval(nodo.args[0]))
                )
    return textos, declaradas


def uso_del_codigo(
    raiz: Path = _BACKEND / "app",
) -> tuple[set[Objeto], set[tuple[str, str, str]]]:
    """Lo que el backend referencia y escribe con su propia conexión."""
    refs: set[Objeto] = set()
    escrituras: set[tuple[str, str, str]] = set()
    for ruta in sorted(raiz.rglob("*")):
        relativa = ruta.relative_to(raiz).as_posix()
        if ruta.suffix not in (".py", ".sql") or any(
            relativa == f or relativa.startswith(f + "/") for f in _FUERA
        ):
            continue
        fuente = ruta.read_text(encoding="utf-8")
        textos, declaradas = (
            _textos(fuente) if ruta.suffix == ".py" else ([fuente], set())
        )
        propios, escritos = set(declaradas), set()
        escritos |= {(a, *t) for t in declaradas for a in ("INSERT", "UPDATE")}
        for sql in textos:
            r, e = analizar(sql, relativa == _INTERPOLADO)
            propios |= r
            escritos |= e
        if esquema := _PRINCIPAL_PROPIO.get(relativa):
            propios = {o for o in propios if o[0].lower() != esquema}
            escritos = {x for x in escritos if x[1].lower() != esquema}
        refs |= propios
        escrituras |= escritos
    # La siembra por entidad arma su SQL desde estas listas
    for spec in (*TABLAS_COOPERATIVA, *TABLAS_SEGURIDAD):
        refs.add(spec.clave)
        escrituras.add(("INSERT", *spec.clave))
    refs.update(TABLAS_SOLO_LEIDAS)
    # Las únicas sentencias con el nombre de tabla interpolado
    escrituras |= {("UPDATE", *t[0].split(".")) for t in TABLAS.values()}
    return refs, escrituras


def uso_dinamico(definiciones: Iterable[str]) -> set[Objeto]:
    """El SQL dinámico rompe el encadenamiento de propiedad: exige permiso directo."""
    refs: set[Objeto] = set()
    for definicion in definiciones:
        for literal in re.findall(r"\bN'((?:[^']|'')*)'", definicion):
            refs |= analizar(literal.replace("''", "'"))[0]
    return refs


def padres_de_semillas(foraneas: Iterable[Mapping[Any, Any]]) -> set[Objeto]:
    """Tablas referidas por las sembradas: la siembra lee sus metadatos, y sin
    permiso sobre ellas no las ve."""
    sembradas = {
        (s.esquema.lower(), s.tabla.lower())
        for s in (*TABLAS_COOPERATIVA, *TABLAS_SEGURIDAD)
    }
    return {
        (f["ref_esquema"], f["ref_tabla"])
        for f in foraneas
        if (f["esquema"].lower(), f["tabla"].lower()) in sembradas
    }


def _cabecera(que: str) -> str:
    return f"""/* {que}
   Generado por scripts/generar_aislamiento.py: no editar. */
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET QUOTED_IDENTIFIER ON;
SET ANSI_NULLS ON;
IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()
    THROW 57950, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;
"""


def _lote(que: str, sentencias: Iterable[str]) -> str:
    # Un solo lote: si la guarda falla no se ejecuta nada, con o sin `sqlcmd -b`
    cuerpo = "\n".join(sentencias)
    return f"{_cabecera(que)}BEGIN TRANSACTION;\n{cuerpo}\nCOMMIT TRANSACTION;\n"


def _exec(sql: str) -> str:
    return "EXEC(N'" + sql.replace("'", "''") + "');"


def _c(nombre: str) -> str:
    return "[" + nombre.replace("]", "]]") + "]"


def _funcion(nombre: str, exencion: str = "") -> str:
    return _exec(
        f"CREATE FUNCTION {ESQUEMA}.{nombre}(@IdEntidad smallint)\n"
        "RETURNS TABLE WITH SCHEMABINDING AS\n"
        "RETURN SELECT 1 AS Permitido\n"
        "WHERE @IdEntidad = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))"
        f"{exencion};"
    )


def _crear_rol(rol: str) -> str:
    return f"IF DATABASE_PRINCIPAL_ID(N'{rol}') IS NULL CREATE ROLE {rol};"


def _borrar_rol(rol: str) -> str:
    return f"""IF DATABASE_PRINCIPAL_ID(N'{rol}') IS NOT NULL
BEGIN
    DECLARE @m_{rol} nvarchar(max) = (SELECT STRING_AGG(CONVERT(nvarchar(max),
        N'ALTER ROLE {rol} DROP MEMBER ' + QUOTENAME(u.name) + N';'), N'')
        FROM sys.database_role_members AS m
        JOIN sys.database_principals AS u ON u.principal_id = m.member_principal_id
        WHERE m.role_principal_id = DATABASE_PRINCIPAL_ID(N'{rol}'));
    EXEC (@m_{rol});
    DROP ROLE {rol};
END;"""  # nosec B608


def _si_hay_respaldos(sentencias: Iterable[str]) -> str:
    cuerpo = "".join(f"\n    {s};" for s in sentencias)
    return (
        f"IF DATABASE_PRINCIPAL_ID(N'{USUARIO_RESPALDOS}') IS NOT NULL\n"
        f"BEGIN{cuerpo}\nEND;"
    )


def _si_existe(permiso: str, sentencia: str) -> str:
    return (
        "IF EXISTS (SELECT 1 FROM sys.fn_builtin_permissions(N'DATABASE') "
        f"WHERE permission_name = N'{permiso}') {_exec(sentencia)}"  # nosec B608
    )


def _base() -> dict[str, str]:
    lectura = f"\n   OR IS_ROLEMEMBER(N'{ROL_LECTURA}') = 1"
    return {
        "00_base.up.sql": _lote(
            "Esquema, funciones de predicado y rol de lectura para respaldos.",
            [
                f"IF SCHEMA_ID(N'{ESQUEMA}') IS NULL {_exec(f'CREATE SCHEMA {ESQUEMA};')}",
                _crear_rol(ROL_LECTURA),
                _si_hay_respaldos(
                    [
                        f"ALTER ROLE {ROL_LECTURA} ADD MEMBER {USUARIO_RESPALDOS}",
                        # Primero las negaciones: el rol nunca queda sin ellas
                        *(
                            f"DENY {p} TO {USUARIO_RESPALDOS}"
                            for p in NEGADOS_RESPALDOS
                        ),
                        *(
                            _si_existe(p, f"DENY {p} TO {USUARIO_RESPALDOS};")
                            for p in NEGADOS_SI_EXISTEN
                        ),
                        f"ALTER ROLE {ROL_ESTADISTICAS} ADD MEMBER {USUARIO_RESPALDOS}",
                    ]
                ),
                f"IF OBJECT_ID(N'{ESQUEMA}.fn_Filtro') IS NULL",
                _funcion("fn_Filtro", lectura),
                f"IF OBJECT_ID(N'{ESQUEMA}.fn_Bloqueo') IS NULL",
                _funcion("fn_Bloqueo"),
            ],
        ),
        "00_base.down.sql": _lote(
            "Retira la base del aislamiento. Antes: politicas y rol de aplicacion.",
            [
                f"DROP FUNCTION IF EXISTS {ESQUEMA}.fn_Filtro, {ESQUEMA}.fn_Bloqueo;",
                _si_hay_respaldos(
                    [
                        f"ALTER ROLE {ROL_ESTADISTICAS} DROP MEMBER {USUARIO_RESPALDOS}",
                        # REVOKE quita la negación
                        *(
                            f"REVOKE {p} FROM {USUARIO_RESPALDOS}"
                            for p in NEGADOS_RESPALDOS
                        ),
                        *(
                            _si_existe(p, f"REVOKE {p} FROM {USUARIO_RESPALDOS};")
                            for p in NEGADOS_SI_EXISTEN
                        ),
                    ]
                ),
                _borrar_rol(ROL_LECTURA),
                f"IF SCHEMA_ID(N'{ESQUEMA}') IS NOT NULL DROP SCHEMA {ESQUEMA};",
            ],
        ),
    }


def politicas(tablas: Iterable[Mapping[Any, Any]]) -> dict[str, str]:
    """`tablas`: filas con esquema, tabla, grupo y tipo de IdEntidad (nulo si no hay)."""
    por_esquema: dict[str, list[str]] = {}
    for f in sorted(tablas, key=lambda f: (f["esquema"], f["tabla"])):
        if f["grupo"] != "Propia":
            continue
        if f["tipo"] != "smallint":
            raise ValueError(f"{f['esquema']}.{f['tabla']}: Propia sin IdEntidad")
        por_esquema.setdefault(f["esquema"], []).append(f["tabla"])

    archivos = {}
    for esquema, nombres in por_esquema.items():
        # Va además en literales, comentarios y nombres de archivo: solo identificadores
        if not re.fullmatch(r"\w+", esquema):
            raise ValueError(f"nombre de esquema no admitido: {esquema!r}")
        politica = f"{ESQUEMA}.{_c('Entidad_' + esquema)}"
        predicados = ",\n".join(
            f"ADD {tipo} PREDICATE {ESQUEMA}.fn_{fn}(IdEntidad) ON {_c(esquema)}.{_c(t)}"
            for t in nombres
            for tipo, fn in (("FILTER", "Filtro"), ("BLOCK", "Bloqueo"))
        )
        existe = f"SELECT 1 FROM sys.security_policies WHERE object_id = OBJECT_ID(N'{politica}')"  # nosec B608
        archivos[f"10_politica_{esquema}.up.sql"] = _lote(
            f"Politica del esquema {esquema}, desactivada. Se activa aparte.",
            [
                (
                    f"IF EXISTS ({existe} AND is_enabled = 1)\n    THROW 57950, "
                    "N'La politica esta activa: desactivela antes de recrearla.', 1;"
                ),
                f"DROP SECURITY POLICY IF EXISTS {politica};",
                _exec(
                    f"CREATE SECURITY POLICY {politica}\n{predicados}\n"
                    "WITH (STATE = OFF, SCHEMABINDING = ON);"
                ),
            ],
        )
        archivos[f"10_politica_{esquema}.down.sql"] = _lote(
            f"Retira la politica del esquema {esquema}, activa o no.",
            [f"DROP SECURITY POLICY IF EXISTS {politica};"],
        )
        for verbo, estado in (("activar", "ON"), ("desactivar", "OFF")):
            archivos[f"{verbo}_{esquema}.sql"] = _lote(
                f"{verbo.capitalize()} el aislamiento del esquema {esquema}.",
                [f"ALTER SECURITY POLICY {politica} WITH (STATE = {estado});"],
            )
    return archivos


def permisos(
    objetos: Iterable[Mapping[Any, Any]],
    refs: set[Objeto],
    escrituras: set[tuple[str, str, str]],
    base: str,
) -> list[str]:
    """GRANT por objeto: lo que el código usa y existe en esta base.

    `objetos`: filas con esquema, nombre y tipo de sys.objects (U, V, IF, TF, FN, P, SO).
    """
    catalogo = {
        (f["esquema"].lower(), f["nombre"].lower()): (
            f["esquema"],
            f["nombre"],
            f["tipo"].strip(),
        )
        for f in objetos
    }
    concedidos: set[tuple[str, str, str]] = set()
    for esquema, nombre in refs:
        if objeto := catalogo.get((esquema.lower(), nombre.lower())):
            accion = {"FN": "EXECUTE", "P": "EXECUTE", "SO": "UPDATE"}
            concedidos.add((objeto[0], objeto[1], accion.get(objeto[2], "SELECT")))
    for accion, esquema, nombre in escrituras:
        if (esquema.lower(), nombre.lower()) in _SOLO_LECTURA.get(base, set()):
            continue
        if objeto := catalogo.get((esquema.lower(), nombre.lower())):
            concedidos.add((objeto[0], objeto[1], accion))
    return [
        f"GRANT {accion} ON OBJECT::{_c(e)}.{_c(n)} TO {ROL_APP};"
        for e, n, accion in sorted(concedidos)
    ]


def rol(concesiones: list[str]) -> dict[str, str]:
    return {
        "20_rol.up.sql": _lote(
            "Rol de aplicacion sin db_owner. El usuario se agrega fuera del repositorio.",
            [_crear_rol(ROL_APP), *concesiones],
        ),
        "20_rol.down.sql": _lote(
            "Retira el rol de aplicacion y sus permisos.", [_borrar_rol(ROL_APP)]
        ),
    }


TABLAS_SQL = text("""
    SELECT s.name AS esquema, t.name AS tabla,
           CONVERT(nvarchar(40), p.value) AS grupo,
           TYPE_NAME(c.system_type_id) AS tipo
    FROM sys.tables AS t
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.major_id = t.object_id AND p.minor_id = 0
       AND p.name = N'multientidad'
    LEFT JOIN sys.columns AS c ON c.object_id = t.object_id AND c.name = N'IdEntidad'
    WHERE t.is_ms_shipped = 0
    ORDER BY s.name, t.name
""")
_OBJETOS_SQL = text("""
    SELECT s.name AS esquema, o.name AS nombre, RTRIM(o.type) AS tipo
    FROM sys.objects AS o JOIN sys.schemas AS s ON s.schema_id = o.schema_id
    WHERE o.is_ms_shipped = 0 AND o.type IN ('U', 'V', 'IF', 'TF', 'FN', 'P', 'SO')
""")
_FORANEAS_SQL = text("""
    SELECT OBJECT_SCHEMA_NAME(parent_object_id) AS esquema,
           OBJECT_NAME(parent_object_id) AS tabla,
           OBJECT_SCHEMA_NAME(referenced_object_id) AS ref_esquema,
           OBJECT_NAME(referenced_object_id) AS ref_tabla
    FROM sys.foreign_keys
""")
_DINAMICOS_SQL = text("""
    SELECT definition FROM sys.sql_modules
    WHERE definition LIKE N'%sp_executesql%'
""")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SQL de aislamiento por entidad")
    parser.add_argument("--salida", type=Path, required=True)
    salida: Path = parser.parse_args(argv).salida.resolve()
    if salida.is_relative_to(_BACKEND.parent):
        parser.error("la salida no puede estar dentro del repositorio")

    refs, escrituras = uso_del_codigo()
    vistos: set[Objeto] = set()
    for base in ("cooperativa", "seguridad"):
        with get_engine(base).connect() as conn:
            tablas = conn.execute(TABLAS_SQL).mappings().all()
            objetos = conn.execute(_OBJETOS_SQL).mappings().all()
            dinamicos = conn.execute(_DINAMICOS_SQL).scalars().all()
            foraneas = conn.execute(_FORANEAS_SQL).mappings().all()
        sin_grupo = [f"{f['esquema']}.{f['tabla']}" for f in tablas if not f["grupo"]]
        sin_grupo = [t for t in sin_grupo if t != "Migracion.Bitacora"]
        if not tablas or sin_grupo:
            print(f"{base}: tablas sin clasificar o no visibles: {sin_grupo}")
            return 1
        vistos |= {(f["esquema"].lower(), f["nombre"].lower()) for f in objetos}
        usados = refs | uso_dinamico(dinamicos) | padres_de_semillas(foraneas)
        concesiones = permisos(objetos, usados, escrituras, base)
        archivos = _base() | politicas(tablas) | rol(concesiones)
        destino = salida / base
        destino.mkdir(parents=True, exist_ok=True)
        for nombre, sql in archivos.items():
            (destino / nombre).write_text(sql, encoding="ascii", newline="\n")
        print(f"{base}: {len(archivos)} archivos en {destino}")
    esquemas = {e for e, _ in vistos}
    usados = refs | {(e, n) for _, e, n in escrituras}
    for esquema, nombre in sorted(usados):
        clave = (esquema.lower(), nombre.lower())
        if clave[0] in esquemas and clave not in vistos:
            print(f"sin permiso, no existe en ninguna base: {esquema}.{nombre}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
