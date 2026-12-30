"""Control de revisión del filtro por entidad sobre el código fuente. No usa bases.

Desde Backend: python -m scripts.revisar_filtro_entidad
Sale con código 1 si `app/` abre un motor o una conexión SQL fuera de `get_engine` sin una
excepción justificada, o según el estado que declaran las migraciones de cada base,
evaluadas en orden (los `.down.sql` son reversiones y no cuentan): una tabla sin grupo
`multientidad`; una Propia sin decisión de siembra; una Propia nueva sin columna o política de entidad; una nueva de otro
grupo sin motivo en `NO_PROPIAS`; o una sentencia que retira la columna, el DEFAULT, un
predicado o una política sin reponerlos. El estado de una base lo comprueban
`verificar_multientidad` y `verificar_aislamiento`.
"""

import ast
import re
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

from app.core.migraciones.archivos import descubrir
from app.modules.plataforma import semillas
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
        elif isinstance(nodo, ast.ImportFrom):
            # `from . import db` no trae módulo: se conservan los puntos
            modulo = "." * nodo.level + (nodo.module or "")
            for a in nodo.names:
                if a.name != "*":
                    alias[a.asname or a.name] = f"{modulo}.{a.name}"
                    continue
                # `import *` puede traer cualquiera de las aperturas
                nombres = set(_APERTURAS)
                nombres |= {d.split(".")[1] for d in _DRIVERS if d.startswith(modulo)}
                for nombre in nombres:
                    alias.setdefault(nombre, f"{modulo}.{nombre}")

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
# Políticas que se eliminan porque sus predicados pasan a la del esquema, en el mismo
# guion (las tablas se siguen exigiendo con FILTER y BLOCK) -> motivo
# Política -> la tabla que cubría: al eliminarla pierde FILTER y BLOCK y la del esquema
# tiene que reponerlos
POLITICAS_TRASLADADAS: dict[str, tuple[str, str]] = {
    "entidad_homologacionciiu": ("catalogo", "homologacionciiu"),
}
# Creada desde entonces fuera del grupo Propia -> motivo
NO_PROPIAS: dict[tuple[str, str], str] = {
    (
        "Clientes",
        "FinalidadConsentimiento",
    ): "avisos comunes del DEMO sin datos de clientes",
    ("Organizacion", "LimiteSegmento"): "límites que fija la norma para todo el sector",
    ("Catalogo", "Canton"): "códigos oficiales INEC comunes a todas las entidades",
    ("Catalogo", "Parroquia"): "códigos oficiales INEC comunes a todas las entidades",
    (
        "Catalogo",
        "EdicionOficial",
    ): "ediciones oficiales comunes publicadas por plataforma",
    ("Catalogo", "ValorOficial"): "códigos oficiales comunes publicados por plataforma",
    ("Contabilidad", "FeriadoNacional"): (
        "feriados nacionales comunes: los registra plataforma"
    ),
    ("Parametros", "SerieOficial"): (
        "índices oficiales comunes: los publica plataforma"
    ),
    ("Parametros", "SerieOficialValor"): (
        "índices oficiales comunes: los publica plataforma"
    ),
    ("Organizacion", "Entidad"): "registro de entidades: se lee para resolverla",
    ("Organizacion", "EntidadModulo"): "módulos contratados, parte del registro",
    ("Seguridad", "AdministradorPlataforma"): (
        "administra el registro, por encima de las entidades"
    ),
    ("Auditoria", "AccesoSinEntidad"): (
        "bitácora de plataforma: accesos sin cooperativa resuelta"
    ),
}

_COMENTARIO = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
# Identificador simple, entre corchetes o entre comillas
_ID = r"""(?:\[[^\]]+\]|"[^"]+"|\w+)"""
_NOMBRE = rf"(?:({_ID})\s*\.\s*)?({_ID})"
# Sin las tablas temporales ni las variables de tabla
_TABLA = rf"""(?![#@\["]*[#@]){_NOMBRE}"""
_CREATE = re.compile(rf"\bCREATE\s+TABLE\s+{_TABLA}", re.IGNORECASE)
_INTO = re.compile(rf"\bINTO\s+{_TABLA}", re.IGNORECASE)
# Quién usa un `INTO`: solo con SELECT crea la tabla
_VERBO = re.compile(r"\b(SELECT|INSERT|MERGE|OUTPUT|FETCH)\b", re.IGNORECASE)
_DROP_TABLE = re.compile(
    rf"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?({_NOMBRE}(?:\s*,\s*{_NOMBRE})*)",
    re.IGNORECASE,
)
_ITEM = rf"(?:(?:CONSTRAINT|COLUMN)\s+(?:IF\s+EXISTS\s+)?)?{_ID}"
_ALTER_DROP = re.compile(
    rf"\bALTER\s+TABLE\s+{_NOMBRE}\s+DROP\s+({_ITEM}(?:\s*,\s*{_ITEM})*)",
    re.IGNORECASE,
)
# Hasta el fin de la sentencia, que puede no llevar `;`
_ALTER_ADD = re.compile(
    rf"\bALTER\s+TABLE\s+{_NOMBRE}\s+(?:WITH\s+(?:NO)?CHECK\s+)?ADD\b(.*?)"
    r"(?=;|\b(?:ALTER|CREATE|DROP|EXEC|UPDATE|INSERT|DELETE|IF|GO)\b|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_POLITICA = re.compile(
    rf"\b(CREATE|ALTER|DROP)\s+SECURITY\s+POLICY\s+(?:IF\s+EXISTS\s+)?{_NOMBRE}",
    re.IGNORECASE,
)
_ESTADO = re.compile(r"\bSTATE\s*=\s*(ON|OFF)\b", re.IGNORECASE)
_PONE = re.compile(
    rf"\b(ADD|ALTER)\s+(FILTER|BLOCK)\s+PREDICATE\s+{_NOMBRE}"
    rf"\s*\(\s*([^)]*?)\s*\)\s*ON\s+{_NOMBRE}"
    # Limitado a una operación (`AFTER INSERT`), no cubre la tabla
    r"(\s+(?:AFTER|BEFORE)\s+(?:INSERT|UPDATE|DELETE)\b)?",
    re.IGNORECASE,
)
_QUITA = re.compile(
    rf"\bDROP\s+(FILTER|BLOCK)\s+PREDICATE\s+ON\s+{_NOMBRE}", re.IGNORECASE
)
_COLUMNA = re.compile(
    r"""(?<!\w)[\["]?IdEntidad[\]"]?\s+[\["]?smallint[\]"]?\s+NOT\s+NULL\b""",
    re.IGNORECASE,
)
_CONTEXTO = (
    r"DEFAULT\s*\(\s*(?:ISNULL\s*\(\s*)?"
    r"CONVERT\s*\(\s*smallint\s*,\s*SESSION_CONTEXT\s*\("
)
_FUNCIONES = {"FILTER": "fn_filtro", "BLOCK": "fn_bloqueo"}
_REQUERIDO = {
    "columna": "IdEntidad smallint NOT NULL",
    "defecto": "DEFAULT del contexto en IdEntidad",
    "FILTER": "predicado FILTER de entidad",
    "BLOCK": "predicado BLOCK de entidad",
}

Clave = tuple[str, str]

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


def _limpio(identificador: str | None) -> str:
    return (identificador or "dbo").strip('[]"')


def _clave(esquema: str | None, tabla: str) -> Clave:
    # SQL Server no distingue mayúsculas en los nombres
    return _limpio(esquema).casefold(), _limpio(tabla).casefold()


def _claves(mapa: Mapping[Clave, str]) -> dict[Clave, str]:
    return {_clave(*k): v for k, v in mapa.items()}


def _cuerpo(sql: str, desde: int) -> str:
    """El paréntesis de un CREATE TABLE, con los anidados."""
    abre = re.compile(r"\s*\(").match(sql, desde)
    if not abre:
        return ""
    nivel = 0
    for i in range(abre.end() - 1, len(sql)):
        nivel += {"(": 1, ")": -1}.get(sql[i], 0)
        if not nivel:
            return sql[abre.end() : i]
    return sql[abre.end() :]


class _Estado:
    """Lo que dejan las migraciones de una base, aplicadas en orden."""

    def __init__(self, previas: Mapping[Clave, str]) -> None:
        self.grupos = _claves(previas)
        # clave -> (nombre tal como se creó, migración que la creó)
        self.creadas: dict[Clave, tuple[str, str]] = {}
        self.tiene: dict[Clave, set[str]] = {}
        # clave -> lo retirado y no repuesto -> migración que lo retiró
        self.quitado: dict[Clave, dict[str, str]] = {}
        self.degradadas: dict[Clave, str] = {}
        self.apagadas: dict[str, str] = {}

    def pone(self, clave: Clave, *cosas: str) -> None:
        self.tiene.setdefault(clave, set()).update(cosas)
        for cosa in cosas:
            self.quitado.get(clave, {}).pop(cosa, None)

    def quita(self, clave: Clave, origen: str, *cosas: str) -> None:
        self.tiene.setdefault(clave, set()).difference_update(cosas)
        self.quitado.setdefault(clave, {}).update(dict.fromkeys(cosas, origen))

    def crear(self, origen: str, m: re.Match[str], cuerpo: str) -> None:
        clave = _clave(m[1], m[2])
        # Un segundo CREATE sin DROP es el patrón repetible: no cambia el origen
        nombre = f"{_limpio(m[1])}.{_limpio(m[2])}"
        self.creadas.setdefault(clave, (nombre, origen))
        self.definir(clave, cuerpo)

    def definir(self, clave: Clave, texto: str) -> None:
        """Lo que añade un CREATE TABLE o un ALTER TABLE ... ADD."""
        restriccion = rf"""CONSTRAINT\s+[\["]?DF_{clave[1]}_IdEntidad[\]"]?\s+"""
        if _COLUMNA.search(texto):
            self.pone(clave, "columna")
        if re.search(
            rf"{_COLUMNA.pattern}\s+{restriccion}{_CONTEXTO}", texto, re.IGNORECASE
        ) or re.search(
            rf"{restriccion}{_CONTEXTO}.{{0,80}}?\bFOR\s+\[?IdEntidad\b",
            texto,
            re.IGNORECASE | re.DOTALL,
        ):
            self.pone(clave, "defecto")

    def borrar(self, clave: Clave) -> None:
        for mapa in (self.creadas, self.tiene, self.quitado, self.grupos):
            mapa.pop(clave, None)
        self.degradadas.pop(clave, None)

    def clasificar(self, origen: str, nuevos: Mapping[Clave, str]) -> None:
        for clave, grupo in _claves(nuevos).items():
            if grupo == "Propia":
                self.degradadas.pop(clave, None)
            elif self.grupos.get(clave) == "Propia":
                self.degradadas[clave] = origen
            self.grupos[clave] = grupo

    def aplicar(self, origen: str, sql: str) -> None:
        """Las sentencias de un archivo (sin comentarios), por su posición."""
        hechos = []
        for tipo, patron in (
            ("crear", _CREATE),
            ("select", _INTO),
            ("borrar", _DROP_TABLE),
            ("retirar", _ALTER_DROP),
            ("agregar", _ALTER_ADD),
            ("politica", _POLITICA),
            ("estado", _ESTADO),
            ("pone", _PONE),
            ("quita", _QUITA),
        ):
            hechos += [(m.start(), tipo, m) for m in patron.finditer(sql)]
        politica = ""
        for posicion, tipo, m in sorted(hechos, key=lambda h: h[0]):
            if tipo == "crear":
                self.crear(origen, m, _cuerpo(sql, m.end()))
            elif tipo == "select":
                verbos = _VERBO.findall(sql, 0, posicion)
                if verbos and verbos[-1].upper() == "SELECT":
                    self.crear(origen, m, "")
            elif tipo == "borrar":
                for esquema, tabla in re.findall(_NOMBRE, m[1]):
                    self.borrar(_clave(esquema, tabla))
            elif tipo == "retirar":
                self._retirar(origen, _clave(m[1], m[2]), m[3])
            elif tipo == "agregar":
                self.definir(_clave(m[1], m[2]), m[3])
            elif tipo == "politica":
                politica = _limpio(m[3])
                self._politica(origen, m[1].upper(), politica)
            elif tipo == "estado" and politica:
                if m[1].upper() == "OFF":
                    self.apagadas[politica] = origen
                else:
                    self.apagadas.pop(politica, None)
            elif tipo == "pone":
                clase, clave = m[2].upper(), _clave(m[6], m[7])
                correcta = (
                    _clave(m[3], m[4]) == ("aislamiento", _FUNCIONES[clase])
                    and _limpio(m[5]).casefold() == "identidad"
                    and not m[8]
                )
                if correcta:
                    self.pone(clave, clase)
                elif m[1].upper() == "ALTER":
                    self.quita(clave, origen, clase)
            elif tipo == "quita":
                self.quita(_clave(m[2], m[3]), origen, m[1].upper())

    def _retirar(self, origen: str, clave: Clave, lista: str) -> None:
        nombres = {_limpio(n).casefold() for n in re.findall(_ID, lista)}
        if "identidad" in nombres:
            self.quita(clave, origen, "columna")
        if f"df_{clave[1]}_identidad" in nombres:
            self.quita(clave, origen, "defecto")

    def _politica(self, origen: str, verbo: str, politica: str) -> None:
        if verbo == "CREATE":
            self.apagadas.pop(politica, None)
        elif verbo == "DROP":
            trasladada = POLITICAS_TRASLADADAS.get(politica.casefold())
            if trasladada:
                self.quita(trasladada, origen, "FILTER", "BLOCK")
                return
            self.apagadas[politica] = origen
            # `Entidad_<Esquema>`, la que emite el generador: cubre todo su esquema
            esquema = politica.casefold().removeprefix("entidad_")
            for clave in set(self.grupos) | set(self.tiene):
                if clave[0] == esquema:
                    self.quita(clave, origen, "FILTER", "BLOCK")


def _evaluar(
    archivos: list[tuple[str, str]], previas: Mapping[Clave, str] | None = None
) -> _Estado:
    estado = _Estado(previas or {})
    for nombre, sql in archivos:
        limpio = _COMENTARIO.sub(" ", sql)
        estado.aplicar(nombre, limpio)
        estado.clasificar(nombre, clasificacion(limpio))
    return estado


def _es_nueva(origen: str) -> bool:
    # Los guiones sueltos fechan solo con el día; sin fecha cuenta como nueva
    fecha = re.match(r"\d*", origen)[0]  # type: ignore[index]
    return not fecha or fecha[:12].ljust(12, "0") >= DESDE


def revisar_tablas(
    archivos: list[tuple[str, str]],
    previas: Mapping[Clave, str] | None = None,
    sin_politica: Mapping[Clave, str] = SIN_POLITICA,
    no_propias: Mapping[Clave, str] = NO_PROPIAS,
) -> list[str]:
    """`archivos`: (nombre, SQL) en orden de aplicación, de una base. La clasificación
    se acumula: puede llegar en una migración posterior y vale la última."""
    estado = _evaluar(archivos, previas)
    sin_politica, no_propias = _claves(sin_politica), _claves(no_propias)
    exentas = {_clave(*t) for t in EXENTAS}
    fallos = []
    for clave, (nombre, origen) in estado.creadas.items():
        if clave in exentas:
            continue
        donde = f"{origen}: {nombre}"
        grupo = estado.grupos.get(clave)
        if grupo not in GRUPOS:
            fallos.append(f"{donde} sin grupo multientidad válido")
        elif not _es_nueva(origen):
            continue
        elif grupo != "Propia":
            if not no_propias.get(clave, "").strip():
                fallos.append(f"{donde} es {grupo} y no tiene motivo en NO_PROPIAS")
        else:
            requerido = ["columna", "defecto"]
            if not sin_politica.get(clave, "").strip():
                requerido += ["FILTER", "BLOCK"]
            # Lo retirado se informa abajo, con la migración que lo retira
            fallos += [
                f"{donde} sin {_REQUERIDO[cosa]}"
                for cosa in requerido
                if cosa not in estado.tiene.get(clave, set())
                and cosa not in estado.quitado.get(clave, {})
            ]
    for clave, cosas in estado.quitado.items():
        if estado.grupos.get(clave) == "Propia":
            fallos += [
                f"{origen}: retira de {'.'.join(clave)} el {_REQUERIDO[cosa]}"
                for cosa, origen in cosas.items()
            ]
    fallos += [
        f"{origen}: {'.'.join(clave)} deja de ser Propia"
        for clave, origen in estado.degradadas.items()
        if not no_propias.get(clave, "").strip()
    ]
    fallos += [
        f"{origen}: elimina o apaga la política {politica}"
        for politica, origen in estado.apagadas.items()
    ]
    return fallos


def excepciones_obsoletas(
    bases: list[list[tuple[str, str]]],
    sin_politica: Mapping[Clave, str] = SIN_POLITICA,
    no_propias: Mapping[Clave, str] = NO_PROPIAS,
) -> list[str]:
    """Entradas de `SIN_POLITICA` o `NO_PROPIAS` que ninguna base necesita."""
    sin_usar = {_clave(*k): f"{k[0]}.{k[1]}" for k in sin_politica}
    otras = {_clave(*k): f"{k[0]}.{k[1]}" for k in no_propias}
    for archivos in bases:
        estado = _evaluar(archivos)
        for clave in estado.degradadas:
            otras.pop(clave, None)
        for clave, (_, origen) in estado.creadas.items():
            if not _es_nueva(origen):
                continue
            if estado.grupos.get(clave) != "Propia":
                otras.pop(clave, None)
            elif {"FILTER", "BLOCK"} - estado.tiene.get(clave, set()):
                sin_usar.pop(clave, None)
    return [
        f"excepción sin uso: {nombre}"
        for nombre in sorted([*sin_usar.values(), *otras.values()])
    ]


def revisar_migraciones(
    carpeta: Path = _BACKEND / "migrations",
    sin_politica: Mapping[Clave, str] = SIN_POLITICA,
    no_propias: Mapping[Clave, str] = NO_PROPIAS,
) -> list[str]:
    fallos: list[str] = []
    clasificadas: dict[Clave, str] = {}
    bases = []
    for base in ("cooperativa", "seguridad"):
        archivos = [(m.archivo, m.contenido) for m in descubrir(carpeta / base)]
        fallos += revisar_tablas(
            archivos, sin_politica=sin_politica, no_propias=no_propias
        )
        bases.append(archivos)
        for _, sql in archivos:
            clasificadas |= clasificacion(_COMENTARIO.sub(" ", sql))
    # Guiones anteriores al ejecutor, sueltos en la raíz: su grupo está en una base
    sueltos = [
        (r.name, r.read_text(encoding="utf-8-sig"))
        for r in sorted(carpeta.glob("*"))
        if r.suffix in (".sql", ".tsql") and ".down." not in r.name
    ]
    fallos += revisar_tablas(sueltos, clasificadas, sin_politica, no_propias)
    return fallos + excepciones_obsoletas([*bases, sueltos], sin_politica, no_propias)


# --- Siembra -----------------------------------------------------------------------


def _decisiones(base: str) -> list[Clave]:
    """Cada tabla con decisión de siembra en la base, repetidas incluidas."""
    specs = (
        semillas.TABLAS_COOPERATIVA
        if base == "cooperativa"
        else semillas.TABLAS_SEGURIDAD
    )
    nombres = [s.clave for s in specs]
    nombres += [
        (esquema, tabla)
        for esquema, tablas in semillas.SIN_SIEMBRA[base].items()  # type: ignore[index]
        for tabla in tablas.split()
    ]
    return [_clave(*n) for n in nombres]


def revisar_siembra(carpeta: Path = _BACKEND / "migrations") -> list[str]:
    """Toda tabla Propia se siembra, se excluye o se declara en `SIN_SIEMBRA`."""
    excluidas = {_clave(*n.split(".")) for n in semillas.EXCLUIDAS}
    excluidas |= {_clave(*t) for t in semillas.TABLAS_SOLO_LEIDAS}
    fallos, vistas = [], set()
    for base in ("cooperativa", "seguridad"):
        archivos = [(m.archivo, m.contenido) for m in descubrir(carpeta / base)]
        estado = _evaluar(archivos)
        propias = {c for c, grupo in estado.grupos.items() if grupo == "Propia"}
        vistas |= propias
        decididas = _decisiones(base)
        unicas = set(decididas)
        fallos += [
            f"{base}: {'.'.join(c)} es Propia y no tiene decisión de siembra"
            for c in sorted(propias - unicas - excluidas)
        ]
        fallos += [
            f"{base}: {'.'.join(c)} tiene decisión de siembra y no es Propia"
            for c in sorted(unicas - propias)
        ]
        fallos += [
            f"{base}: {'.'.join(c)} tiene dos decisiones de siembra"
            for c in sorted(unicas)
            if decididas.count(c) + (c in excluidas) > 1
        ]
    fallos += [
        f"exclusión de siembra sin uso: {'.'.join(c)}"
        for c in sorted(excluidas - vistas)
    ]
    return fallos


def main() -> int:
    fallos = revisar_motores() + revisar_migraciones() + revisar_siembra()
    for fallo in fallos:
        print(fallo)
    print(f"filtro por entidad: {len(fallos)} fallos")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
