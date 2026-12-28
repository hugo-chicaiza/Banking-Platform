"""Ensayo de las fases 3 y 4 sobre copias restauradas. SOLO contra un SQL Server local y
desechable: reescribe las bases.

Lo lanza `restaurar-bd.yml` (modo=ensayo), desde Backend: python -m scripts.ensayo_multientidad
Usa Settings (bases `*_desechable` en localhost, login administrativo) y SQL_CONTAINER, el
contenedor cuyo sqlcmd aplica los guiones como se aplican a mano. SQLCMDPASSWORD es la clave.

La copia puede venir limpia (solo la fase 1) o con las migraciones y las fases 3 y 4 ya
aplicadas. Se detecta por base: la fase 4 que traiga se retira antes de empezar, las
migraciones que ya traiga no se revierten y, pase lo que pase, termina en probar_fuga.

Los logs del repositorio son públicos: de cada error solo sale el número, los nombres de
objetos y el paso. Nunca el texto del motor, que puede llevar valores de filas.
"""

import contextlib
import io
import logging
import os
import re
import secrets
import subprocess  # nosec B404 - docker y sqlpackage, con argumentos en lista
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pyodbc

from app.core.config.settings import get_settings
from app.core.database.db import DbName, get_engine
from scripts import (
    generar_aislamiento,
    multientidad_fase3,
    probar_fuga,
    verificar_aislamiento,
    verificar_multientidad,
)

_BACKEND = Path(__file__).resolve().parents[1]
CONFIRMAR = _BACKEND / "scripts" / "sql" / "multientidad" / "confirmar_base.sql"
BASES: tuple[DbName, ...] = ("cooperativa", "seguridad")
SUFIJO = "_desechable"

MIGRACIONES: dict[str, tuple[str, ...]] = {
    "cooperativa": (
        "202612251200_multientidad_reclasificar",
        "202612251201_multientidad_default_contexto",
        "202612281000_multientidad_entidad_varias_filas",
    ),
    "seguridad": (
        "202612251201_multientidad_default_contexto",
        "202612251430_multientidad_tarea_entidad",
        "202612281100_plataforma_alta_eventos",
        "202612281200_sesion_actividad_entidad",
        "202612281201_acceso_sin_entidad",
    ),
}

# Las posteriores a la multientidad: una copia puede traer las demás y no estas. 1 si ya
# la trae; si no, se ensaya también su reversión
YA_APLICADA = {
    "202612281000_multientidad_entidad_varias_filas": (
        "SELECT CASE WHEN EXISTS (SELECT 1 FROM sys.check_constraints "
        "WHERE name = N'CK_Entidad_UnaFila') THEN 0 ELSE 1 END"
    ),
    "202612281100_plataforma_alta_eventos": (
        "SELECT CASE WHEN EXISTS (SELECT 1 FROM Auditoria.TipoEvento "
        "WHERE CodigoEvento = 'PLATAFORMA_ENTIDAD_SEMBRADA' AND Estado = 'A') "
        "THEN 1 ELSE 0 END"
    ),
    "202612281200_sesion_actividad_entidad": (
        "SELECT CASE WHEN COL_LENGTH(N'Seguridad.SesionActividad', N'IdEntidad') "
        "IS NULL THEN 0 ELSE 1 END"
    ),
    "202612281201_acceso_sin_entidad": (
        "SELECT CASE WHEN OBJECT_ID(N'Auditoria.AccesoSinEntidad') IS NULL "
        "THEN 0 ELSE 1 END"
    ),
}

# Usuario de prueba de la copia
DUENO = "ensayo_db_owner"
# El usuario de respaldos real, con un login del contenedor
ADMIN = generar_aislamiento.USUARIO_RESPALDOS
# Lo que AdminRespaldos tiene en Azure antes de la fase 4
PERMISOS_ADMIN = {
    "[db_datareader]",
    "G CONNECT",
    "G VIEW DATABASE STATE",
    "G VIEW DEFINITION",
}
# Tabla de prueba: vive dentro de una transacción que siempre se revierte
SONDA = "dbo.ensayo_sonda"
# Lo que AdminRespaldos no puede hacer aunque tenga db_ddladmin; `{p}` es una política
PROHIBIDO = (
    "CREATE TABLE dbo.ensayo_nueva (x int)",
    "CREATE VIEW dbo.ensayo_vista AS SELECT 1 AS x",
    "CREATE PROCEDURE dbo.ensayo_proc AS SELECT 1",
    "CREATE SCHEMA ensayo_esquema",
    f"ALTER TABLE {SONDA} ADD y int",
    f"INSERT INTO {SONDA} DEFAULT VALUES",
    f"TRUNCATE TABLE {SONDA}",
    f"DROP TABLE {SONDA}",
    "ALTER SECURITY POLICY {p} WITH (STATE = OFF)",
    "DROP SECURITY POLICY {p}",
)
# db_ddladmin lo permite por pertenencia al rol, sin permiso que negar: se informa
TOLERADO = (f"DBCC CHECKIDENT (N'{SONDA}', RESEED, 100)",)

_MSG = re.compile(
    r"\bMsg (\d{1,6}), Level (\d{1,3}), State \d{1,3}[^\n]{0,200}?Line (\d{1,7})"
)
# Los THROW propios (57950-57999) llevan textos fijos
_PROPIO = re.compile(r"\bMsg (579[5-9]\d),[^\n]*\n([^\n]*)")
_CODIGO = re.compile(r"\bSQL\d{5}\b|\((\d{3,6})\)(?=\s*\(SQL|; \[)")
_OBJETO = re.compile(
    r"\b(?:constraint|index name|index|object name|object|table|column name|column)\s+"
    r"['\"]([\w.$]+)['\"]",
    re.IGNORECASE,
)
# Errores del propio sqlcmd (opción no admitida): no llevan datos
_CLIENTE = re.compile(r"^Sqlcmd: '-[^\n]*", re.MULTILINE)
_LARGO_CLAVE = re.compile(r"^Warning! The maximum key length[^\n]*", re.MULTILINE)


# De sqlpackage solo se publican códigos y estas plantillas, que han de coincidir con el
# mensaje entero: su salida trae texto libre con datos de filas
_NOMBRE = r"\[[\w$]{1,128}\]"
_PLANTILLAS = (
    (
        re.compile(
            r"User '[\w$]{1,128}' does not have permission to run DBCC SHOW_STATISTICS "
            rf"for object '({_NOMBRE}\.{_NOMBRE})'\."
        ),
        "sin permiso de SHOW_STATISTICS sobre {}",
    ),
    (
        re.compile(
            rf"Error validating element ({_NOMBRE}): User: {_NOMBRE} has an unresolved "
            rf"reference to Login ({_NOMBRE})\."
        ),
        "el usuario {} referencia sin resolver al login {}",
    ),
)
_AVISO_RLS = re.compile(
    r"The row-level security policies of this database restrict some users. ability to "
    r"access data in these tables: '[^'\n]*'\. Please verify that the credentials "
    r"you.re using have sufficient privileges to access all the data in these tables\."
)
# Lo que sqlpackage antepone a un mensaje
_PREFIJO = re.compile(
    r"(?:\*\*\* (?:Error \w{1,20} database:)?|(?:Error|Warning) SQL\d{5}: |"
    r"One or more errors occurred\. )"
)
_CODIGO_PAQUETE = re.compile(r"\bSQL\d{5}\b|\bMsg \d{1,5}\b")
OMITIDA = "línea omitida"


class FalloEnsayo(Exception):
    """El ensayo no puede seguir. El mensaje es apto para un log público."""


def resumir(salida: str) -> str:
    """Lo publicable de una salida o error del motor: números y nombres de objetos."""
    partes = [f"Msg {m[1]} nivel {m[2]} línea {m[3]}" for m in _MSG.finditer(salida)]
    partes += [f"{m[1]}: {m[2].strip()}" for m in _PROPIO.finditer(salida)]
    partes += [f"código {m[1] or m[0]}" for m in _CODIGO.finditer(salida)]
    partes += [f"objeto {m[1]}" for m in _OBJETO.finditer(salida)]
    partes += _CLIENTE.findall(salida)
    return "; ".join(dict.fromkeys(partes)) or "sin detalle publicable"


def _hallazgos(linea: str) -> list[tuple[int, str]]:
    """(orden, texto publicable) de una línea de sqlpackage."""
    codigos = list(dict.fromkeys(_CODIGO_PAQUETE.findall(linea)))
    resto = linea.strip()
    while prefijo := _PREFIJO.match(resto):
        resto = resto[prefijo.end() :]
    # Varios errores juntos llegan como «(uno) (otro)»
    juntos = resto.startswith("(") and resto.endswith(")")
    hallados = []
    for parte in resto[1:-1].split(") (") if juntos else [resto]:
        if _AVISO_RLS.fullmatch(parte):
            hallados.append((2, "aviso de RLS (tablas omitidas)"))
        for patron, texto in _PLANTILLAS:
            if m := patron.fullmatch(parte):
                hallados.append((0, " ".join([*codigos, texto.format(*m.groups())])))
    if not hallados:
        hallados = [(1, ", ".join(codigos)) if codigos else (3, OMITIDA)]
    return hallados


def mensajes(salida: str) -> str:
    """Lo publicable de un fallo de sqlpackage, primero la causa. Lista de permitidos."""
    hallados = [h for x in salida.splitlines() if x.strip() for h in _hallazgos(x)]
    textos = list(dict.fromkeys(t for _, t in sorted(hallados, key=lambda h: h[0])))
    if len(textos) > 12:
        textos = [*textos[:12], f"y {len(textos) - 12} más"]
    return " | ".join(textos) or "sin salida"


def describir(exc: BaseException) -> str:
    """Una excepción sin datos. Las propias (nombres de objetos) se muestran enteras."""
    if isinstance(exc, FalloEnsayo | ValueError) and not hasattr(exc, "orig"):
        return f"{type(exc).__name__}: {exc}"
    original = getattr(exc, "orig", exc)
    argumentos = getattr(original, "args", ())
    estado = str(argumentos[0]) if len(argumentos) > 1 else ""
    estado = f" {estado}" if re.fullmatch(r"\w{5}", estado) else ""
    return f"{type(exc).__name__}{estado}: {resumir(str(original))}"


def exigir_desechable(servidores: list[str], nombres: list[str]) -> None:
    if any(s not in {"localhost", "127.0.0.1"} for s in servidores) or any(
        not n.endswith(SUFIJO) for n in nombres
    ):
        raise FalloEnsayo(f"Solo corre contra bases *{SUFIJO} en localhost.")


def normalizar_modulo(definicion: str) -> str:
    """El motor guarda `CREATE OR ALTER` como `CREATE`: se comparan sin esa diferencia."""
    texto = re.sub(
        r"\bCREATE(\s+OR\s+ALTER)?\s+",
        "CREATE ",
        definicion.replace("\r\n", "\n"),
        count=1,
        flags=re.IGNORECASE,
    )
    return texto.strip()


def diferencias(antes: dict[str, set], despues: dict[str, set]) -> list[str]:
    """Qué cambió en el esquema, por nombre."""
    salida = []
    for parte, valores in antes.items():
        for signo, cambios in (
            ("falta", valores - despues[parte]),
            ("sobra", despues[parte] - valores),
        ):
            salida += sorted(f"{parte} {signo}: {v[0]}" for v in cambios)
    return salida


def trae_migraciones(propias: int, con_contexto: int) -> bool:
    """La copia ya trae las migraciones de multientidad: la mayoría de las tablas Propia
    toman su DEFAULT del contexto. Una tabla creada así de origen no basta."""
    return con_contexto * 2 > propias


def fase3_completa(catalogo: multientidad_fase3.Catalogo) -> bool:
    """A la fase 3 no le queda nada que cambiar."""
    claves, foraneas = multientidad_fase3.transformar(catalogo)
    return (
        claves == catalogo.claves
        and foraneas == catalogo.foraneas
        and not multientidad_fase3.parchear(catalogo)
    )


def solo_sin_datos(salida: str) -> bool:
    """Salida 2 de probar_fuga admisible: lo único sin probar son tablas vacías. Sin líneas
    (mala configuración), sin ningún caso de una categoría o sin bloqueo comprobado, no."""
    faltan = [x for x in salida.splitlines() if x.startswith("sin probar: ")]
    return bool(faltan) and all(x.endswith(": sin datos") for x in faltan)


class Ensayo:
    def __init__(self, trabajo: Path) -> None:
        self.trabajo = trabajo
        self._carpeta = ""
        self.fallos: list[str] = []
        self.avisos: list[str] = []
        self.tiempos: list[tuple[str, float]] = []
        self.ajustes = get_settings()
        self.nombres = {b: getattr(self.ajustes, f"{b}_db_name") for b in BASES}
        self.contenedor = os.environ["SQL_CONTAINER"]
        self._sqlcmd = ""
        self.fase4_puesta = False

    # --- utilidades -------------------------------------------------------------------

    @contextmanager
    def paso(self, nombre: str) -> Iterator[None]:
        print(f"== {nombre}", flush=True)
        inicio = time.monotonic()
        try:
            yield
        finally:
            self.tiempos.append((nombre, time.monotonic() - inicio))
            print(f"   {self.tiempos[-1][1]:.1f} s", flush=True)

    def fallo(self, texto: str) -> None:
        self.fallos.append(texto)
        print(f"FALLO {texto}", flush=True)

    def aviso(self, texto: str) -> None:
        self.avisos.append(texto)
        print(f"aviso {texto}", flush=True)

    def _ejecutar(self, orden: list[str]) -> tuple[int, str]:
        r = subprocess.run(  # nosec B603
            orden, capture_output=True, encoding="utf-8", errors="replace", check=False
        )
        return r.returncode, r.stdout + r.stderr

    def _docker(self, *argumentos: str) -> str:
        codigo, salida = self._ejecutar(["docker", *argumentos])
        if codigo:
            raise FalloEnsayo(f"docker {argumentos[0]} falló")
        return salida

    def aplicar(self, base: str, *archivos: Path) -> None:
        """Cada guion con sqlcmd, en la misma sesión que la confirmación de base."""
        if not self._sqlcmd:
            self._sqlcmd = self._docker(
                "exec",
                self.contenedor,
                "sh",
                "-c",
                "ls /opt/mssql-tools18/bin/sqlcmd /opt/mssql-tools/bin/sqlcmd 2>/dev/null | head -n 1",
            ).strip()
            # Como tempfile.mkdtemp, pero dentro del contenedor
            self._carpeta = self._docker(
                "exec", self.contenedor, "mktemp", "-d"
            ).strip()
        nombre = self.nombres[base]
        # El archivo real, sin `-v` (en Linux sqlcmd puede no admitirlo)
        confirmar = self.trabajo / "confirmar.sql"
        confirmar.write_text(
            CONFIRMAR.read_text(encoding="ascii").replace("$(BaseDestino)", nombre),
            encoding="ascii",
        )
        self._docker("cp", str(confirmar), f"{self.contenedor}:{self._carpeta}/")
        for archivo in archivos:
            self._docker(
                "cp", str(archivo), f"{self.contenedor}:{self._carpeta}/guion.sql"
            )
            orden = ["docker", "exec", "-e", "SQLCMDPASSWORD", self.contenedor]
            orden += [self._sqlcmd, "-S", "localhost", "-U", "sa", "-C", "-b", "-I"]
            orden += ["-d", nombre]
            orden += ["-i", f"{self._carpeta}/confirmar.sql,{self._carpeta}/guion.sql"]
            codigo, salida = self._ejecutar(orden)
            for linea in _LARGO_CLAVE.findall(salida):
                self.aviso(f"{archivo.name}: {linea.strip()}")
            if codigo:
                raise FalloEnsayo(f"{base}, {archivo.name}: {resumir(salida)}")

    @contextmanager
    def conexion(self, base: str, nombre: str = "") -> Iterator[Any]:
        """Cursor propio, sin el contexto automático del pool de la aplicación."""
        cadena = self.ajustes.odbc_connection_string(base)  # pyright: ignore[reportArgumentType]
        if nombre:
            cadena = cadena.replace(
                f"DATABASE={self.nombres[base]};", f"DATABASE={nombre};"
            )
        conn = pyodbc.connect(cadena, autocommit=True)
        try:
            yield conn.cursor()
        finally:
            conn.close()

    def filas(self, base: str, sql: str, *params: Any, nombre: str = "") -> list:
        with self.conexion(base, nombre) as cursor:
            return cursor.execute(sql, *params).fetchall()

    def orden(self, base: str, *sentencias: str, nombre: str = "") -> None:
        with self.conexion(base, nombre) as cursor:
            for sql in sentencias:
                cursor.execute(sql)
                while cursor.nextset():
                    pass

    def verificar(self, etiqueta: str, funcion: Any, *args: Any) -> None:
        if funcion(*args):
            self.fallo(f"{etiqueta}: con fallos (ver arriba)")

    # --- esquema y filas --------------------------------------------------------------

    def esquema(self, base: DbName) -> dict[str, set]:
        with get_engine(base).connect() as conn:
            catalogo = multientidad_fase3.leer(conn, base)
        columnas = self.filas(
            base,
            "SELECT CONCAT(s.name, '.', t.name), d.definition FROM sys.columns AS c "
            "JOIN sys.tables AS t ON t.object_id = c.object_id "
            "JOIN sys.schemas AS s ON s.schema_id = t.schema_id "
            "LEFT JOIN sys.default_constraints AS d ON d.object_id = c.default_object_id "
            "WHERE c.name = N'IdEntidad'",
        )
        return {
            "clave": {
                (f"{k.esquema}.{k.tabla}.{k.nombre}", k) for k in catalogo.claves
            },
            "FK": {(f"{f.esquema}.{f.tabla}.{f.nombre}", f) for f in catalogo.foraneas},
            "módulo": {
                (n, normalizar_modulo(d)) for n, d in catalogo.modulos.items() if d
            },
            "IdEntidad": {(c[0], c[1]) for c in columnas},
            "grupo": {(f"{t[0]}.{t[1]}", g) for t, g in catalogo.grupos.items()},
        }

    def particiones(self, base: str, nombre: str = "") -> dict[str, int]:
        """Filas por tabla desde sys.partitions: las políticas no le afectan."""
        return {
            f[0]: f[1]
            for f in self.filas(
                base,
                "SELECT s.name + '.' + t.name, SUM(p.rows) FROM sys.tables AS t "
                "JOIN sys.schemas AS s ON s.schema_id = t.schema_id "
                "JOIN sys.partitions AS p ON p.object_id = t.object_id "
                "AND p.index_id IN (0, 1) GROUP BY s.name, t.name",
                nombre=nombre,
            )
        }

    def propias(self, base: str) -> list[str]:
        return [
            f"[{f[0]}].[{f[1]}]"
            for f in self.filas(
                base,
                "SELECT s.name, t.name FROM sys.tables AS t "
                "JOIN sys.schemas AS s ON s.schema_id = t.schema_id "
                "JOIN sys.extended_properties AS p ON p.class = 1 AND p.minor_id = 0 "
                "AND p.major_id = t.object_id AND p.name = N'multientidad' "
                "WHERE CONVERT(nvarchar(40), p.value) = N'Propia' ORDER BY 1, 2",
            )
        ]

    def contar(
        self,
        base: str,
        tablas: list[str],
        entidad: int | None,
        usuario: str = "",
        donde: str = "",
    ) -> dict[str, int]:
        with self.conexion(base) as cursor:
            if entidad is not None:
                # Con la variable declarada el driver no deduce el sql_variant
                cursor.execute(
                    "DECLARE @e smallint = ?; "
                    "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = @e",
                    entidad,
                )
            if usuario:
                cursor.execute(f"EXECUTE AS USER = N'{usuario}'")
            return {
                t: cursor.execute(f"SELECT COUNT_BIG(*) FROM {t}{donde}").fetchval()  # nosec B608
                for t in tablas
            }

    # --- pasos ------------------------------------------------------------------------

    def preparar(self) -> None:
        for base in BASES:
            self.orden(
                base,
                "IF NOT EXISTS (SELECT 1 FROM sys.extended_properties WHERE class = 0 "
                "AND name = N'multientidad_desechable') EXEC sys.sp_addextendedproperty "
                "@name = N'multientidad_desechable', @value = 1;",
            )
        # Los guiones llegan en UTF-8 (tildes de los módulos) y con la base confirmada
        sonda = self.trabajo / "sonda.sql"
        sonda.write_text(
            "IF CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')) <> DB_NAME()\n"
            "    OR ISNULL(CONVERT(int, SESSION_CONTEXT(N'IdEntidad')), 0) <> 1\n"
            "    OR UNICODE(N'\u00fa') <> 250\n"
            "    THROW 57952, N'sqlcmd no confirma base y entidad o no lee UTF-8.', 1;\n",
            encoding="utf-8-sig",
        )
        for base in BASES:
            self.aplicar(base, sonda)
        if verificar_multientidad.main([]):
            raise FalloEnsayo("El respaldo no tiene la fase 1 completa (ver arriba).")

    # --- estado de partida ------------------------------------------------------------

    def politicas(self, base: str) -> list[tuple[str, bool]]:
        return [
            (f[0], bool(f[1]))
            for f in self.filas(
                base,
                "SELECT QUOTENAME(SCHEMA_NAME(schema_id)) + '.' + QUOTENAME(name), "
                "is_enabled FROM sys.security_policies",
            )
        ]

    def estado(self, base: str) -> tuple[bool, bool]:
        """(trae migraciones, trae algo de la fase 4). Solo lee el catálogo."""
        propias, con_contexto = self.filas(
            base,
            "SELECT COUNT(*), ISNULL(SUM(CASE WHEN LOWER(d.definition) "
            "LIKE N'%session[_]context%' THEN 1 ELSE 0 END), 0) FROM sys.tables AS t "
            "JOIN sys.extended_properties AS p ON p.class = 1 AND p.minor_id = 0 "
            "AND p.major_id = t.object_id AND p.name = N'multientidad' "
            "JOIN sys.columns AS c ON c.object_id = t.object_id AND c.name = N'IdEntidad' "
            "LEFT JOIN sys.default_constraints AS d ON d.object_id = c.default_object_id "
            "WHERE CONVERT(nvarchar(40), p.value) = N'Propia'",
        )[0]
        politicas = self.politicas(base)
        esquema = self.filas(
            base, f"SELECT SCHEMA_ID(N'{generar_aislamiento.ESQUEMA}')"
        )[0][0]
        previas = trae_migraciones(propias, con_contexto)
        print(
            f"   {base}: {con_contexto} de {propias} tablas Propia con DEFAULT por "
            f"contexto, {len(politicas)} políticas "
            f"({sum(activa for _, activa in politicas)} activas)"
        )
        return previas, bool(politicas) or esquema is not None

    def retirar_fase4(self, bases: list[DbName]) -> None:
        """Deja la copia sin políticas, como antes de la fase 4, con sus propios guiones.
        Las guardas de las reversiones exigen verlo todo."""
        carpeta = self.trabajo / "fase4_previa"
        self.generar_fase4(carpeta)
        self.fase4(carpeta, "10_politica_*.down.sql", bases=bases)
        for base in bases:
            # Las de un esquema que el generador ya no emite
            for politica, _ in self.politicas(base):
                self.aviso(f"{base}: política sin guion propio, retirada: {politica}")
                self.orden(base, f"DROP SECURITY POLICY {politica}")
        self.fase4(carpeta, "20_rol.down.sql", "00_base.down.sql", bases=bases)

    def pendientes(self, base: DbName) -> list[str]:
        """Las de `YA_APLICADA` que la copia todavía no trae."""
        return [
            n
            for n in MIGRACIONES[base]
            if n in YA_APLICADA and not self.filas(base, YA_APLICADA[n])[0][0]
        ]

    def migraciones(
        self,
        sentido: str,
        bases: Sequence[DbName] = BASES,
        solo: dict[DbName, list[str]] | None = None,
    ) -> None:
        for base in bases:
            nombres = MIGRACIONES[base] if solo is None else solo[base]
            if sentido == "down":
                nombres = nombres[::-1]
            carpeta = _BACKEND / "migrations" / base
            self.aplicar(base, *(carpeta / f"{n}.{sentido}.sql" for n in nombres))

    def fase3_ya_aplicada(self, base: DbName) -> bool:
        with get_engine(base).connect() as conn:
            return fase3_completa(multientidad_fase3.leer(conn, base))

    def generar_fase3(self, carpeta: Path) -> None:
        multientidad_fase3.main(["--salida", str(carpeta)])

    def fase3(self, carpeta: Path, sentido: str) -> None:
        for base in BASES:
            self.aplicar(base, carpeta / f"fase3_{base}.{sentido}.sql")

    def generar_fase4(self, carpeta: Path) -> None:
        if generar_aislamiento.main(["--salida", str(carpeta)]):
            raise FalloEnsayo("No se pudo generar la fase 4 (ver arriba).")

    def fase4(
        self, carpeta: Path, *patrones: str, bases: Sequence[DbName] = BASES
    ) -> None:
        for base in bases:
            for patron in patrones:
                self.aplicar(base, *sorted((carpeta / base).glob(patron)))

    def aislamiento(
        self,
        reales: dict[str, dict[str, int]],
        por_entidad: dict[str, dict[int, dict[str, int]]],
    ) -> None:
        """Criterio 4: dbo y db_owner sin filas ajenas; el usuario de respaldo, todas."""
        for base in BASES:
            tablas = list(reales[base])
            con_datos = sum(1 for n in reales[base].values() if n)
            self.orden(
                base,
                f"CREATE USER {DUENO} WITHOUT LOGIN",
                f"ALTER ROLE db_owner ADD MEMBER {DUENO}",
            )
            for usuario, quien in (("", "dbo"), (DUENO, "miembro de db_owner")):
                for entidad, caso, esperadas in (
                    (None, "sin contexto", None),
                    (2, "entidad 2", por_entidad[base][2]),
                    (1, "entidad 1", por_entidad[base][1]),
                ):
                    vistas = self.contar(base, tablas, entidad, usuario)
                    malas = [
                        t
                        for t, n in vistas.items()
                        if n != (esperadas[t] if esperadas else 0)
                    ]
                    print(
                        f"   {base} · {quien} · {caso}: {len(tablas)} tablas Propia "
                        f"({con_datos} con datos), {len(malas)} distintas de lo esperado"
                    )
                    if malas:
                        self.fallo(
                            f"{base} · {quien} · {caso}: {', '.join(malas[:20])}"
                        )
            existe = self.filas(
                base, "SELECT DATABASE_PRINCIPAL_ID(N'AdminRespaldos')"
            )[0][0]
            if existe is None:
                self.aviso(f"{base}: AdminRespaldos no existe como usuario en la copia")
                continue
            try:
                vistas = self.contar(base, tablas, None, "AdminRespaldos")
            except pyodbc.Error as exc:
                self.fallo(f"{base}: AdminRespaldos no pudo contar: {describir(exc)}")
                continue
            malas = [t for t, n in vistas.items() if n != reales[base][t]]
            print(f"   {base} · AdminRespaldos: {len(malas)} tablas con filas de menos")
            if malas:
                self.fallo(
                    f"{base} · AdminRespaldos no ve todo: {', '.join(malas[:20])}"
                )

    def insercion(self, base: str, reales: dict[str, int]) -> None:
        """Un INSERT sin IdEntidad con contexto 2 queda en la entidad 2. Copia una fila de
        una tabla Propia sin FK a otra Propia, con las políticas activas, y la revierte."""
        candidatas = self.filas(
            base,
            "SELECT QUOTENAME(s.name) + '.' + QUOTENAME(t.name), "
            "STRING_AGG(CONVERT(nvarchar(max), QUOTENAME(c.name)), ', ') "
            "FROM sys.tables AS t "
            "JOIN sys.schemas AS s ON s.schema_id = t.schema_id "
            "JOIN sys.columns AS c ON c.object_id = t.object_id "
            "WHERE c.name <> N'IdEntidad' AND c.is_identity = 0 AND c.is_computed = 0 "
            "AND c.system_type_id <> 189 AND c.generated_always_type = 0 "
            "AND NOT EXISTS (SELECT 1 FROM sys.foreign_keys AS f "
            "JOIN sys.extended_properties AS p ON p.class = 1 AND p.minor_id = 0 "
            "AND p.major_id = f.referenced_object_id AND p.name = N'multientidad' "
            "WHERE f.parent_object_id = t.object_id "
            "AND CONVERT(nvarchar(40), p.value) = N'Propia') "
            "GROUP BY s.name, t.name ORDER BY 1",
        )
        contexto = "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = "
        ultimo = "ninguna tabla candidata con datos"
        for tabla, columnas in candidatas:
            if not reales.get(tabla):
                continue
            try:
                with self.conexion(base) as cursor:
                    ajenas = f"SELECT COUNT_BIG(*) FROM {tabla} WHERE IdEntidad = 2"  # nosec B608
                    for sql in (
                        "DECLARE @e smallint = 1; " + contexto + "@e",
                        f"SELECT TOP (1) {columnas} INTO #muestra FROM {tabla}",  # nosec B608
                        "DECLARE @e smallint = 2; " + contexto + "@e",
                        "BEGIN TRANSACTION",
                    ):
                        cursor.execute(sql)
                        while cursor.nextset():
                            pass

                    def contar(consulta: str = ajenas) -> int:
                        return cursor.execute(consulta).fetchval()

                    antes = contar()
                    for sql in (
                        f"INSERT INTO {tabla} ({columnas}) SELECT {columnas} FROM #muestra",  # nosec B608
                    ):
                        cursor.execute(sql)
                        while cursor.nextset():
                            pass
                    quedan = contar() - antes
                    cursor.execute("ROLLBACK TRANSACTION")
            except pyodbc.Error as exc:
                # Únicos, disparadores o FK de esa tabla: se prueba con otra
                ultimo = f"{tabla}: {describir(exc)}"
                continue
            if quedan == 1:
                print(
                    f"   {base}: INSERT sin IdEntidad en {tabla} queda en la entidad 2"
                )
                return
            ultimo = f"{tabla}: {quedan} filas en la entidad 2"
        self.fallo(f"{base}: sin probar el INSERT con contexto 2 ({ultimo})")

    def _login(self, base: str, login: str) -> str:
        clave = f"Aa1!{secrets.token_hex(16)}"
        self.orden(
            base,
            f"CREATE LOGIN {login} WITH PASSWORD = N'{clave}', CHECK_POLICY = OFF",
        )
        return clave

    def permisos_de(self, base: str) -> set[str]:
        """Roles, permisos y negaciones de base de AdminRespaldos."""
        quien = f"DATABASE_PRINCIPAL_ID(N'{ADMIN}')"
        return {
            f[0]
            for f in self.filas(
                base,
                "SELECT QUOTENAME(r.name) FROM sys.database_role_members AS m "  # nosec B608
                "JOIN sys.database_principals AS r "
                "ON r.principal_id = m.role_principal_id "
                f"WHERE m.member_principal_id = {quien} "
                "UNION ALL SELECT CONCAT(state, ' ', permission_name) "
                "COLLATE DATABASE_DEFAULT FROM sys.database_permissions "
                f"WHERE class = 0 AND grantee_principal_id = {quien}",
            )
        }

    def efectivos(self, base: str) -> set[str]:
        """Permisos de base que AdminRespaldos tiene de hecho."""
        with self.conexion(base) as cursor:
            cursor.execute(f"EXECUTE AS USER = N'{ADMIN}'")
            return {
                f[0]
                for f in cursor.execute(
                    "SELECT permission_name FROM sys.fn_my_permissions(NULL, 'DATABASE')"
                ).fetchall()
            }

    def admin_de_la_copia(self, base: str) -> tuple[str, str]:
        """(login, clave) del contenedor para el AdminRespaldos restaurado."""
        if self.filas(base, f"SELECT DATABASE_PRINCIPAL_ID(N'{ADMIN}')")[0][0] is None:
            raise FalloEnsayo(f"{ADMIN} no existe como usuario en la copia")
        antes = self.permisos_de(base)
        distintos = len(PERMISOS_ADMIN ^ antes)
        if distintos:
            self.aviso(f"{base}: {ADMIN} difiere de lo esperado ({distintos})")
        else:
            print(f"   {base} · {ADMIN} coincide con lo esperado")
        login = f"ensayo_admin_{base}"
        clave = f"Aa1!{secrets.token_hex(16)}"
        self.orden(
            base,
            f"CREATE LOGIN {login} WITH PASSWORD = N'{clave}', CHECK_POLICY = OFF",
        )
        try:
            self.orden(base, f"ALTER USER {ADMIN} WITH LOGIN = {login}")
        except pyodbc.Error:
            # Un usuario contenido o sin login no se reasigna: se rehace igual
            roles = [p for p in antes if p.startswith("[")]
            self.orden(
                base,
                f"DROP USER {ADMIN}",
                f"CREATE USER {ADMIN} FOR LOGIN {login}",
                *(f"ALTER ROLE {r} ADD MEMBER {ADMIN}" for r in roles),
                *(f"GRANT {p[2:]} TO {ADMIN}" for p in antes if p.startswith("G ")),
            )
        return login, clave

    def _sqlpackage(self, *argumentos: str) -> str:
        """Vacío si terminó bien; si no, lo publicable del error."""
        codigo, salida = self._ejecutar(["sqlpackage", *argumentos])
        if not codigo:
            return ""
        return f"salida {codigo}; {mensajes(salida)}"

    def exportar(self, base: DbName, login: str, clave: str, archivo: Path) -> str:
        cadena = (
            f"Server=localhost,1433;Database={self.nombres[base]};Encrypt=False;"
            f"TrustServerCertificate=True;User ID={login};Password={clave}"
        )
        return self._sqlpackage(
            "/Action:Export",
            f"/TargetFile:{archivo}",
            f"/SourceConnectionString:{cadena}",
        )

    def exportar_admin(
        self, base: DbName, credencial: tuple[str, str], momento: str
    ) -> Path | None:
        with self.paso(f"respaldo {base} {momento}: exportar con {ADMIN}"):
            archivo = self.trabajo / f"{base}.bacpac"
            error = self.exportar(base, *credencial, archivo)
        if error:
            self.fallo(f"respaldo {base} {momento}: {error}")
            return None
        return archivo

    def sin_el_rol(self, base: DbName, credencial: tuple[str, str]) -> None:
        """Control: sin db_ddladmin la exportación con políticas tiene que fallar."""
        rol = generar_aislamiento.ROL_ESTADISTICAS
        self.orden(base, f"ALTER ROLE {rol} DROP MEMBER {ADMIN}")
        try:
            with self.paso(f"respaldo {base}: control sin {rol}"):
                error = self.exportar(
                    base, *credencial, self.trabajo / "control.bacpac"
                )
        finally:
            self.orden(base, f"ALTER ROLE {rol} ADD MEMBER {ADMIN}")
        if "SHOW_STATISTICS" in error:
            print(f"   {base}: sin {rol} no exporta (DBCC SHOW_STATISTICS)")
        else:
            self.aviso(f"respaldo {base} sin {rol}: {error or 'exporta igual'}")

    def intentar(self, base: str, sql: str, usuario: str = "") -> str:
        """Número de error de una sentencia, o vacío si pasa. Siempre se revierte."""
        with self.conexion(base) as cursor:
            cursor.execute("BEGIN TRANSACTION")
            try:
                cursor.execute(f"CREATE TABLE {SONDA} (x int IDENTITY)")
                if usuario:
                    cursor.execute(f"EXECUTE AS USER = N'{usuario}'")
                try:
                    cursor.execute(sql)
                    while cursor.nextset():
                        pass
                    return ""
                except pyodbc.Error as exc:
                    numero = re.search(r"\((\d+)\) \(SQL", str(exc))
                    return numero[1] if numero else "sin número"
                finally:
                    if usuario:
                        cursor.execute("REVERT")
            finally:
                cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK")

    def negaciones(self, base: str) -> None:
        """AdminRespaldos no cambia esquema, datos ni políticas. Cada sentencia pasa como
        dbo: si le falla a él, es por permisos."""
        politica = self.filas(
            base,
            "SELECT TOP 1 QUOTENAME(SCHEMA_NAME(schema_id)) + '.' + QUOTENAME(name) "
            "FROM sys.security_policies WHERE is_enabled = 1",
        )[0][0]
        for plantilla in PROHIBIDO + TOLERADO:
            sql = plantilla.replace("{p}", politica)
            que = plantilla.replace(" {p}", "")
            control = self.intentar(base, sql)
            if control:
                self.fallo(f"{base}: {que} falla también como dbo ({control})")
                continue
            error = self.intentar(base, sql, ADMIN)
            print(
                f"   {base} · {ADMIN} · {que}: {'error ' + error if error else 'PASA'}"
            )
            if error:
                continue
            if plantilla in TOLERADO:
                self.aviso(f"{base}: {ADMIN} puede ejecutar {que}")
            else:
                self.fallo(f"{base}: {ADMIN} puede ejecutar {que}")

    def respaldar(self, base: DbName, credencial: tuple[str, str]) -> None:
        """Con las políticas activas: exporta, importa el BACPAC en otra base y compara
        filas."""
        origen = self.particiones(base)
        archivo = self.exportar_admin(base, credencial, "con políticas activas")
        if archivo is None:
            return
        self.sin_el_rol(base, credencial)
        copia = f"{base}_reimport"
        destino = (
            f"Server=localhost,1433;Database={copia};Encrypt=False;"
            "TrustServerCertificate=True;User ID=sa;"
            f"Password={os.environ['SQLCMDPASSWORD']}"
        )
        with self.paso(f"respaldo {base}: importar"):
            error = self._sqlpackage(
                "/Action:Import",
                f"/SourceFile:{archivo}",
                f"/TargetConnectionString:{destino}",
            )
        if error:
            self.fallo(f"respaldo {base}, importar: {error}")
            return
        restaurado = self.particiones(base, copia)
        malas = sorted(t for t, n in origen.items() if restaurado.get(t) != n)
        print(
            f"   {base}: {len(origen)} tablas, {sum(origen.values())} filas en la copia, "
            f"{sum(restaurado.values())} en el respaldo reimportado"
        )
        if malas:
            self.fallo(f"respaldo {base} incompleto: {', '.join(malas[:20])}")

    def fuga(self, base: DbName) -> None:
        os.environ["FUGA_ODBC"] = self.ajustes.odbc_connection_string(base)
        salida = io.StringIO()
        try:
            with contextlib.redirect_stdout(salida):
                codigo = probar_fuga.main()
        except Exception as exc:  # noqa: BLE001 - que sigan la bajada y la reversión
            self.fallo(f"probar_fuga {base}: {describir(exc)}")
            return
        finally:
            print(salida.getvalue(), end="")
        if codigo == 2 and solo_sin_datos(salida.getvalue()):
            self.aviso(f"probar_fuga {base}: tablas sin datos quedan sin probar")
        elif codigo:
            self.fallo(f"probar_fuga {base}: salida {codigo}")

    def fugas(self) -> None:
        for base in BASES:
            with self.paso(f"probar_fuga {base}"):
                self.fuga(base)

    def reponer_fase4(self) -> None:
        """Tras un fallo, para que la prueba de fuga encuentre las políticas."""
        try:
            with self.paso("reponer la fase 4 antes de la prueba de fuga"):
                carpeta = self.trabajo / "fase4_reposicion"
                self.generar_fase4(carpeta)
                # Pudo quedar alguna activa: los guiones de subida no la recrean
                self.fase4(carpeta, "10_politica_*.down.sql")
                self.fase4(
                    carpeta, "00_base.up.sql", "10_politica_*.up.sql", "20_rol.up.sql"
                )
                self.fase4(carpeta, "activar_*.sql")
        except Exception as exc:  # noqa: BLE001 - la prueba de fuga corre igual
            self.fallo(f"no se pudo reponer la fase 4: {describir(exc)}")

    def correr(self) -> None:
        """La prueba de fuga corre siempre; las reversiones finales, solo si lo previo
        terminó."""
        try:
            revertir = self.ensayar()
        except Exception as exc:  # noqa: BLE001 - la prueba de fuga corre igual
            self.fallo(f"interrumpido: {describir(exc)}")
            if not self.fase4_puesta:
                self.reponer_fase4()
            self.fugas()
            return
        self.fugas()
        revertir()

    def ensayar(self) -> Callable[[], None]:
        """Subidas y comprobaciones. Devuelve las reversiones, para después de la fuga."""
        with self.paso("preparar y comprobar la fase 1"):
            self.preparar()
        with self.paso("estado de partida de la copia"):
            estados = {b: self.estado(b) for b in BASES}
        previas: list[DbName] = [b for b in BASES if estados[b][0]]
        nuevas: list[DbName] = [b for b in BASES if b not in previas]
        aisladas: list[DbName] = [b for b in BASES if estados[b][1]]
        if aisladas:
            with self.paso("retirar la fase 4 que trae la copia"):
                self.retirar_fase4(aisladas)
        inicial = {b: self.esquema(b) for b in BASES}
        filas = {b: self.particiones(b) for b in BASES}

        for base in previas:
            self.aviso(
                f"{base}: la copia ya trae las migraciones; no se ensaya su reversión"
            )
        sin_aplicar: dict[DbName, list[str]] = {
            b: nombres for b in previas if (nombres := self.pendientes(b))
        }
        with self.paso("migraciones: up"):
            self.migraciones("up")
        if nuevas:
            for sentido in ("down", "up"):
                with self.paso(f"migraciones: {sentido}"):
                    self.migraciones(sentido, nuevas)
        elif previas:
            with self.paso("migraciones: up repetido"):
                self.migraciones("up")
        # En una copia que ya trae las demás, las pendientes se bajan y vuelven a subir
        for sentido in ("down", "up") if sin_aplicar else ():
            with self.paso(f"migraciones pendientes: {sentido}"):
                self.migraciones(sentido, list(sin_aplicar), sin_aplicar)

        # Sin políticas, dbo ve todas las filas
        propias = {b: self.propias(b) for b in BASES}
        reales = {b: self.contar(b, propias[b], None) for b in BASES}
        por_entidad = {
            b: {
                e: self.contar(b, propias[b], None, donde=f" WHERE IdEntidad = {e}")
                for e in (1, 2)
            }
            for b in BASES
        }
        ajenas = [b for b in BASES if reales[b] != por_entidad[b][1]]
        for base in ajenas:
            self.aviso(
                f"{base}: la copia tiene filas de otra entidad; no se ensaya la reversión "
                "de la fase 3"
            )

        fase3 = self.trabajo / "fase3"
        with self.paso("fase 3: generar"):
            for base in BASES:
                if self.fase3_ya_aplicada(base):
                    self.aviso(
                        f"{base}: la copia ya trae la fase 3; no se ensaya su subida "
                        "ni su reversión"
                    )
            self.generar_fase3(fase3)
        sin_fase3 = {b: self.esquema(b) for b in BASES}
        # Lo que la copia ya traía no se revierte: su punto de comparación es este
        for base in previas:
            inicial[base] = sin_fase3[base]
        for vuelta, sentido in enumerate(("up",) if ajenas else ("up", "down", "up")):
            with self.paso(f"fase 3: {sentido}"):
                self.fase3(fase3, sentido)
            if sentido == "up":
                with self.paso(f"verificar --claves ({vuelta // 2 + 1})"):
                    self.verificar(
                        "verificar --claves", verificar_multientidad.main, ["--claves"]
                    )
            else:
                for base in BASES:
                    for cambio in diferencias(sin_fase3[base], self.esquema(base)):
                        self.fallo(f"fase 3 down, {base}: {cambio}")

        # Tres momentos para el respaldo: sin políticas (debe ir como en Azure), con las
        # políticas creadas y apagadas, y activas
        credenciales: dict[DbName, tuple[str, str]] = {}
        iniciales: dict[DbName, tuple[set[str], set[str]]] = {}
        for base in BASES:
            try:
                credenciales[base] = self.admin_de_la_copia(base)
                iniciales[base] = (self.permisos_de(base), self.efectivos(base))
                self.exportar_admin(base, credenciales[base], "sin políticas")
            except Exception as exc:  # noqa: BLE001 - que siga el resto
                self.fallo(f"respaldo {base} sin políticas: {describir(exc)}")
        fase4 = self.trabajo / "fase4"
        with self.paso("fase 4: generar y aplicar"):
            self.generar_fase4(fase4)
            self.fase4(fase4, "00_base.up.sql", "10_politica_*.up.sql", "20_rol.up.sql")
        for base, credencial in credenciales.items():
            try:
                nuevos = self.efectivos(base) - iniciales[base][1]
                print(
                    f"   {base} · {ADMIN} gana: {', '.join(sorted(nuevos)) or 'nada'}"
                )
                if nuevos:
                    self.fallo(f"{base}: {ADMIN} gana permisos efectivos")
                self.exportar_admin(base, credencial, "con políticas apagadas")
            except Exception as exc:  # noqa: BLE001 - que siga el resto
                self.fallo(f"respaldo {base} con políticas apagadas: {describir(exc)}")
        with self.paso("fase 4: activar"):
            self.fase4(fase4, "activar_*.sql")
            self.fase4_puesta = True
            self.verificar("verificar_aislamiento", verificar_aislamiento.main)
        with self.paso("fase 4: filas por contexto y usuario"):
            self.aislamiento(reales, por_entidad)
        with self.paso("fase 4: INSERT sin IdEntidad con contexto 2"):
            for base in BASES:
                self.insercion(base, por_entidad[base][1])
        for base, credencial in credenciales.items():
            try:
                with self.paso(f"{ADMIN} sin DDL en {base}"):
                    self.negaciones(base)
                self.respaldar(base, credencial)
            except Exception as exc:  # noqa: BLE001 - que sigan fuga y reversión
                self.fallo(f"respaldo {base}: {describir(exc)}")

        def revertir() -> None:
            with self.paso("fase 4: desactivar y bajar"):
                self.fase4(
                    fase4,
                    "desactivar_*.sql",
                    "10_politica_*.down.sql",
                    "20_rol.down.sql",
                    "00_base.down.sql",
                )
            if not ajenas:
                with self.paso("fase 3: down"):
                    self.fase3(fase3, "down")
            if nuevas and not ajenas:
                with self.paso("migraciones: down"):
                    self.migraciones("down", nuevas)
            for base, (permisos, _) in iniciales.items():
                if self.permisos_de(base) != permisos:
                    self.fallo(f"reversión completa, {base}: permisos de {ADMIN}")
            for base in BASES:
                if not ajenas:
                    for cambio in diferencias(inicial[base], self.esquema(base)):
                        self.fallo(f"reversión completa, {base}: {cambio}")
                despues = self.particiones(base)
                for tabla, n in filas[base].items():
                    # probar_fuga agrega la segunda entidad al registro
                    if despues.get(tabla) != n and tabla != "Organizacion.Entidad":
                        self.fallo(
                            f"{base}: {tabla} pasó de {n} a {despues.get(tabla)}"
                        )

        return revertir

    def resumen(self) -> str:
        return "\n".join(
            [
                "### Ensayo multientidad: "
                + ("CON FALLOS" if self.fallos else "correcto"),
                "",
                "| Paso | Segundos |",
                "|---|---|",
                *(f"| {paso} | {segundos:.1f} |" for paso, segundos in self.tiempos),
                "",
                *(f"- FALLO {f}" for f in self.fallos),
                *(f"- aviso {a}" for a in self.avisos),
                "",
            ]
        )


def main() -> int:
    # Las bibliotecas registran errores con su texto completo
    logging.disable(logging.CRITICAL)
    # Sin pool de ODBC: una conexión cerrada no conserva usuario ni contexto
    pyodbc.pooling = False
    ensayo = None
    try:
        ajustes = get_settings()
        exigir_desechable(
            [getattr(ajustes, f"{b}_db_server") for b in BASES],
            [getattr(ajustes, f"{b}_db_name") for b in BASES],
        )
        with tempfile.TemporaryDirectory() as trabajo:
            ensayo = Ensayo(Path(trabajo))
            ensayo.correr()
    except Exception as exc:  # noqa: BLE001 - la traza podría publicar datos
        texto = f"interrumpido: {describir(exc)}"
        if ensayo is None:
            print(texto)
            return 1
        ensayo.fallo(texto)
    resumen = ensayo.resumen()
    print(resumen)
    if ruta := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(ruta, "a", encoding="utf-8") as destino:
            destino.write(resumen)
    return 1 if ensayo.fallos else 0


if __name__ == "__main__":
    sys.exit(main())
