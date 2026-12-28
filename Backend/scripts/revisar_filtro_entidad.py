"""Control de revisión del filtro por entidad sobre el código fuente. No usa bases.

Desde Backend: python -m scripts.revisar_filtro_entidad
Sale con código 1 si `app/` abre un motor o una conexión SQL fuera de `get_engine` sin una
excepción justificada, o si una migración crea una tabla sin grupo `multientidad` o, siendo
Propia y nueva, sin columna o política de entidad. Lo ya aplicado en una base lo
comprueban `verificar_multientidad` y `verificar_aislamiento`.
"""

import ast
import re
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

from app.core.migraciones.archivos import descubrir
from scripts.verificar_multientidad import EXENTAS, GRUPOS

_BACKEND = Path(__file__).resolve().parents[1]

# --- Motores -----------------------------------------------------------------------

_APERTURAS = {"create_engine", "create_async_engine"}
_APERTURAS |= {"engine_from_config", "async_engine_from_config"}
_DRIVERS = {"pyodbc.connect", "aioodbc.connect", "aioodbc.create_pool"}

# La función que abre el motor de la aplicación
_REGLA = ("core/database/db.py", "get_engine")
# (archivo, función) -> motivo. Cada entrada nueva se justifica en la revisión
EXCEPCIONES: dict[tuple[str, str], str] = {
    ("core/database/entidad.py", "_leer_registro"): (
        "lee el registro de entidades mientras se presta otra conexión"
    ),
    ("core/migraciones/__main__.py", "ConexionSql.__init__"): (
        "comando de migraciones, con su conexión propia; el ejecutor fija la entidad"
    ),
    ("modules/contabilidad/corte_workos.py", "motor_corte"): (
        "principal propio del corte contable; instala el contexto de entidad"
    ),
    ("smoke_test.py", "_db_ok"): "solo ejecuta SELECT 1, sin leer tablas",
}
# Excepciones cuyo motor también debe fijar la entidad
CON_CONTEXTO = {("modules/contabilidad/corte_workos.py", "motor_corte")}


def _nombre(nodo: ast.expr, alias: Mapping[str, str]) -> str:
    if isinstance(nodo, ast.Name):
        return alias.get(nodo.id, "")
    if isinstance(nodo, ast.Attribute):
        base = _nombre(nodo.value, alias)
        return f"{base}.{nodo.attr}" if base else ""
    return ""


def _es_apertura(nombre: str) -> bool:
    # Por el último nombre: también si llega reexportada por un módulo propio
    return nombre in _DRIVERS or nombre.rsplit(".", 1)[-1] in _APERTURAS


def aperturas(fuente: str) -> Iterator[tuple[str, int, bool]]:
    """(función, línea, instala contexto) de cada uso de una apertura de conexión."""
    arbol = ast.parse(fuente)
    alias: dict[str, str] = {}
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            for a in nodo.names:
                raiz = a.name.split(".")[0]
                alias[a.asname or raiz] = a.name if a.asname else raiz
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            for a in nodo.names:
                alias[a.asname or a.name] = f"{nodo.module}.{a.name}"

    def visitar(nodo: ast.AST, ruta: tuple[str, ...], contexto: bool):
        if isinstance(nodo, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            ruta = (*ruta, nodo.name)
            contexto = any(
                isinstance(n, ast.Call)
                and getattr(n.func, "id", getattr(n.func, "attr", ""))
                == "instalar_contexto"
                for n in ast.walk(nodo)
            )
        if isinstance(nodo, ast.Name | ast.Attribute) and _es_apertura(
            _nombre(nodo, alias)
        ):
            yield ".".join(ruta), nodo.lineno, contexto
            return
        for hijo in ast.iter_child_nodes(nodo):
            yield from visitar(hijo, ruta, contexto)

    yield from visitar(arbol, (), False)


def revisar_motores(
    app: Path = _BACKEND / "app",
    excepciones: Mapping[tuple[str, str], str] = EXCEPCIONES,
) -> list[str]:
    fallos, usadas = [], set()
    for ruta in sorted(app.rglob("*.py")):
        relativa = ruta.relative_to(app).as_posix()
        for funcion, linea, contexto in aperturas(ruta.read_text(encoding="utf-8-sig")):
            clave = (relativa, funcion)
            donde = f"app/{relativa}:{linea}"
            if clave == _REGLA:
                continue
            if not excepciones.get(clave, "").strip():
                fallos.append(f"{donde}: abre una conexión SQL fuera de get_engine")
                continue
            usadas.add(clave)
            if clave in CON_CONTEXTO and not contexto:
                fallos.append(f"{donde}: el motor no instala el contexto de entidad")
    fallos += [
        f"excepción sin uso: {a} · {f}" for a, f in sorted(set(excepciones) - usadas)
    ]
    return fallos


# --- Migraciones -------------------------------------------------------------------

# Desde esta migración hay entidad: una tabla Propia nueva trae su columna y su política
DESDE = "202612241300"
# Propia creada desde entonces sin política en su migración -> motivo
SIN_POLITICA: dict[tuple[str, str], str] = {
    ("Sistema", "TareaEntidad"): (
        "su política la emite scripts.generar_aislamiento a partir del catálogo"
    ),
}

_COMENTARIO = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_CREATE = re.compile(
    r"\bCREATE\s+TABLE\s+(?![#@\[]*[#@])(?:\[?(\w+)\]?\.)?\[?(\w+)\]?", re.IGNORECASE
)
# Las comillas van dobladas dentro de un EXEC(N'...')
_TEXTO = r"N'{1,2}[^']*'{1,2}"
_VALOR = rf"(?:{_TEXTO}(?:\s*\+\s*(?:NCHAR\(\d+\)|{_TEXTO}))*|@\w+)"
_DIRECTA = re.compile(
    r"sp_(?:add|update)extendedproperty\s+@name\s*=\s*N'{1,2}multientidad'{1,2}\s*,"
    rf"\s*@value\s*=\s*({_VALOR})\s*,"
    r"\s*@level0type\s*=\s*N'{1,2}SCHEMA'{1,2}\s*,"
    r"\s*@level0name\s*=\s*N'{1,2}(\w+)'{1,2}\s*,"
    r"\s*@level1type\s*=\s*N'{1,2}TABLE'{1,2}\s*,"
    r"\s*@level1name\s*=\s*N'{1,2}(\w+)'{1,2}",
    re.IGNORECASE,
)
# Filas (tabla, grupo) de una variable de tabla; su esquema es el literal del archivo
_FILA = re.compile(rf"\(\s*N'(\w+)'\s*,\s*({_VALOR})\s*\)")
_ESQUEMA = re.compile(r"@level0name\s*=\s*N'{1,2}(\w+)'{1,2}", re.IGNORECASE)


def _grupo(valor: str, sql: str) -> str:
    if valor.startswith("@"):
        asignado = re.search(rf"{valor}\s+nvarchar\(\d+\)\s*=\s*({_VALOR})", sql)
        if not asignado:
            return ""
        valor = asignado[1]
    return "".join(
        chr(int(codigo)) if codigo else texto
        for texto, codigo in re.findall(r"N'{1,2}([^']*)'{1,2}|NCHAR\((\d+)\)", valor)
    )


def clasificacion(sql: str) -> dict[tuple[str, str], str]:
    """Grupo que un archivo (sin comentarios) asigna a cada `(esquema, tabla)`."""
    grupos = {(m[2], m[3]): _grupo(m[1], sql) for m in _DIRECTA.finditer(sql)}
    esquemas = set(_ESQUEMA.findall(sql))
    if len(esquemas) == 1 and "multientidad" in sql:
        esquema = esquemas.pop()
        grupos |= {(esquema, m[1]): _grupo(m[2], sql) for m in _FILA.finditer(sql)}
    return grupos


def _predicado(clase: str, funcion: str, esquema: str, tabla: str) -> str:
    return (
        rf"ADD\s+{clase}\s+PREDICATE\s+Aislamiento\.{funcion}\s*\(\s*IdEntidad\s*\)"
        rf"\s+ON\s+\[?{esquema}\]?\.\[?{tabla}\]?(?!\w)"
    )


def revisar_tablas(
    archivos: list[tuple[str, str]],
    previas: Mapping[tuple[str, str], str] | None = None,
) -> list[str]:
    """`archivos`: (nombre, SQL) en orden de aplicación, de una base. La clasificación
    se acumula: puede llegar en una migración posterior y vale la última."""
    grupos = dict(previas or {})
    creadas: dict[tuple[str, str], str] = {}
    limpios = [(nombre, _COMENTARIO.sub(" ", sql)) for nombre, sql in archivos]
    for nombre, sql in limpios:
        for m in _CREATE.finditer(sql):
            creadas.setdefault((m[1] or "dbo", m[2]), nombre)
        grupos |= clasificacion(sql)
    todo = "\n".join(sql for _, sql in limpios)

    fallos = []
    for (esquema, tabla), origen in creadas.items():
        if (esquema, tabla) in EXENTAS:
            continue
        donde = f"{origen}: {esquema}.{tabla}"
        grupo = grupos.get((esquema, tabla))
        if grupo not in GRUPOS:
            fallos.append(f"{donde} sin grupo multientidad válido")
        elif grupo == "Propia" and origen[:12] >= DESDE and origen[:12].isdigit():
            columna = (
                r"\bIdEntidad\s+smallint\s+NOT\s+NULL\s+CONSTRAINT\s+"
                rf"\[?DF_{tabla}_IdEntidad\]?\s+DEFAULT\s*\(\s*(?:ISNULL\s*\(\s*)?"
                r"CONVERT\s*\(\s*smallint\s*,\s*SESSION_CONTEXT\s*\("
            )
            if not re.search(columna, todo, re.IGNORECASE):
                fallos.append(
                    f"{donde} sin IdEntidad smallint NOT NULL con DEFAULT del contexto"
                )
            if (esquema, tabla) in SIN_POLITICA:
                continue
            fallos += [
                f"{donde} sin predicado {clase} de entidad"
                for clase in _faltan(todo, esquema, tabla)
            ]
    return fallos


def _faltan(sql: str, esquema: str, tabla: str) -> list[str]:
    return [
        clase
        for clase, funcion in (("FILTER", "fn_Filtro"), ("BLOCK", "fn_Bloqueo"))
        if not re.search(_predicado(clase, funcion, esquema, tabla), sql, re.IGNORECASE)
    ]


def excepciones_obsoletas(
    archivos: list[tuple[str, str]],
    excepciones: Mapping[tuple[str, str], str] = SIN_POLITICA,
) -> list[str]:
    """Excepciones de `SIN_POLITICA` que no corresponden a una tabla Propia nueva a la
    que le falte algún predicado."""
    grupos: dict[tuple[str, str], str] = {}
    nuevas: set[tuple[str, str]] = set()
    limpios = [(nombre, _COMENTARIO.sub(" ", sql)) for nombre, sql in archivos]
    for nombre, sql in limpios:
        if nombre[:12] >= DESDE:
            nuevas |= {(m[1] or "dbo", m[2]) for m in _CREATE.finditer(sql)}
        grupos |= clasificacion(sql)
    todo = "\n".join(sql for _, sql in limpios)
    return [
        f"excepción sin uso: {e}.{t}"
        for e, t in sorted(excepciones)
        if (e, t) not in nuevas
        or grupos.get((e, t)) != "Propia"
        or not _faltan(todo, e, t)
    ]


def revisar_migraciones(carpeta: Path = _BACKEND / "migrations") -> list[str]:
    fallos: list[str] = []
    clasificadas: dict[tuple[str, str], str] = {}
    versionadas: list[tuple[str, str]] = []
    for base in ("cooperativa", "seguridad"):
        archivos = [(m.archivo, m.contenido) for m in descubrir(carpeta / base)]
        fallos += revisar_tablas(archivos)
        versionadas += archivos
        for _, sql in archivos:
            clasificadas |= clasificacion(_COMENTARIO.sub(" ", sql))
    # Guiones anteriores al ejecutor, sueltos en la raíz: su grupo está en una base
    sueltos = [
        (r.name, r.read_text(encoding="utf-8-sig"))
        for r in sorted(carpeta.glob("*"))
        if r.suffix in (".sql", ".tsql") and ".down." not in r.name
    ]
    fallos += revisar_tablas(sueltos, clasificadas)
    return fallos + excepciones_obsoletas(sorted(versionadas))


def main() -> int:
    fallos = revisar_motores() + revisar_migraciones()
    for fallo in fallos:
        print(fallo)
    print(f"filtro por entidad: {len(fallos)} fallos")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
