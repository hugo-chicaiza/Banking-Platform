"""Ensayo de las fases 3 y 4 sobre copias restauradas. SOLO contra un SQL Server local y
desechable: reescribe las bases.

Lo lanza `restaurar-bd.yml` (modo=ensayo), desde Backend: python -m scripts.ensayo_multientidad
Usa Settings (bases `*_desechable` en localhost, login administrativo) y SQL_CONTAINER, el
contenedor cuyo sqlcmd aplica los guiones como se aplican a mano. SQLCMDPASSWORD es la clave.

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
from collections.abc import Iterator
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
BASES: tuple[DbName, ...] = ("cooperativa", "seguridad")
SUFIJO = "_desechable"

MIGRACIONES: dict[str, tuple[str, ...]] = {
    "cooperativa": (
        "202612251200_multientidad_reclasificar",
        "202612251201_multientidad_default_contexto",
    ),
    "seguridad": ("202612251201_multientidad_default_contexto",),
}

# Usuarios de prueba de la copia
DUENO = "ensayo_db_owner"
RESPALDO = "ensayo_respaldo"
# El usuario de respaldos real, con un login del contenedor
ADMIN = "AdminRespaldos"
# Lo que AdminRespaldos tiene en Azure
PERMISOS_ADMIN = {
    "[db_datareader]",
    "CONNECT",
    "VIEW DATABASE STATE",
    "VIEW DEFINITION",
}
# Si con eso no exporta, se prueba cada añadido por separado, del menos al más peligroso:
# (nombre, roles, permisos de base, permiso en cada esquema, permisos denegados)
ALTERNATIVAS = (
    ("ALTER en los esquemas", (), (), "ALTER", ()),
    (
        "db_ddladmin sin ALTER ANY SECURITY POLICY",
        ("db_ddladmin",),
        (),
        "",
        ("ALTER ANY SECURITY POLICY",),
    ),
    ("db_ddladmin", ("db_ddladmin",), (), "", ()),
    ("db_owner", ("db_owner",), (), "", ()),
)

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
        # Lo mismo que confirmar_base.sql, sin `-v` (en Linux sqlcmd puede no admitirlo)
        confirmar = self.trabajo / "confirmar.sql"
        confirmar.write_text(
            "EXEC sys.sp_set_session_context @key = N'migration_database', "
            f"@value = N'{nombre}';\nGO\n",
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
        self, base: str, tablas: list[str], entidad: int | None, usuario: str = ""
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
                t: cursor.execute(f"SELECT COUNT_BIG(*) FROM {t}").fetchval()  # nosec B608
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
            "    OR UNICODE(N'\u00fa') <> 250\n"
            "    THROW 57952, N'sqlcmd no confirma la base o no lee UTF-8.', 1;\n",
            encoding="utf-8-sig",
        )
        for base in BASES:
            self.aplicar(base, sonda)
        if verificar_multientidad.main([]):
            raise FalloEnsayo("El respaldo no tiene la fase 1 completa (ver arriba).")

    def migraciones(self, sentido: str) -> None:
        for base in BASES:
            nombres = MIGRACIONES[base]
            if sentido == "down":
                nombres = nombres[::-1]
            carpeta = _BACKEND / "migrations" / base
            self.aplicar(base, *(carpeta / f"{n}.{sentido}.sql" for n in nombres))

    def fase3(self, carpeta: Path, sentido: str) -> None:
        for base in BASES:
            self.aplicar(base, carpeta / f"fase3_{base}.{sentido}.sql")

    def generar_fase4(self, carpeta: Path) -> None:
        if generar_aislamiento.main(["--salida", str(carpeta)]):
            raise FalloEnsayo("No se pudo generar la fase 4 (ver arriba).")

    def fase4(self, carpeta: Path, *patrones: str) -> None:
        for base in BASES:
            for patron in patrones:
                self.aplicar(base, *sorted((carpeta / base).glob(patron)))

    def aislamiento(self, reales: dict[str, dict[str, int]]) -> None:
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
                    (2, "entidad 2", None),
                    (1, "entidad 1", reales[base]),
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
                    for sql in (
                        "DECLARE @e smallint = 1; " + contexto + "@e",
                        f"SELECT TOP (1) {columnas} INTO #muestra FROM {tabla}",  # nosec B608
                        "DECLARE @e smallint = 2; " + contexto + "@e",
                        "BEGIN TRANSACTION",
                        f"INSERT INTO {tabla} ({columnas}) SELECT {columnas} FROM #muestra",  # nosec B608
                    ):
                        cursor.execute(sql)
                        while cursor.nextset():
                            pass
                    quedan = cursor.execute(
                        f"SELECT COUNT_BIG(*) FROM {tabla} WHERE IdEntidad = 2"  # nosec B608
                    ).fetchval()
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

    def usuarios_respaldo(self, base: str) -> list[tuple[str, str, str]]:
        """(usuario, login, clave): uno con exactamente lo que tiene AdminRespaldos en
        Azure y, si está en la copia, el propio AdminRespaldos."""
        login = f"{RESPALDO}_{base}"
        usuarios = [(RESPALDO, login, self._login(base, login))]
        self.orden(
            base,
            f"CREATE USER {RESPALDO} FOR LOGIN {login}",
            f"ALTER ROLE db_datareader ADD MEMBER {RESPALDO}",
            f"GRANT VIEW DATABASE STATE TO {RESPALDO}",
            f"GRANT VIEW DEFINITION TO {RESPALDO}",
        )
        try:
            admin = self._admin_de_la_copia(base)
        except Exception as exc:  # noqa: BLE001 - ensayo_respaldo sigue valiendo
            self.fallo(f"{base}: no se pudo preparar {ADMIN}: {describir(exc)}")
            return usuarios
        # Sin ver el login del otro, sqlpackage falla con SQL71501 al validar
        logins = [u[1] for u in usuarios + admin]
        self.orden(
            base,
            *(
                f"GRANT VIEW DEFINITION ON LOGIN::{otro} TO {login}"
                for login in logins
                for otro in logins
                if otro != login
            ),
            nombre="master",
        )
        return usuarios + admin

    def _admin_de_la_copia(self, base: str) -> list[tuple[str, str, str]]:
        """El AdminRespaldos restaurado, con un login del contenedor, si está."""
        if self.filas(base, f"SELECT DATABASE_PRINCIPAL_ID(N'{ADMIN}')")[0][0] is None:
            return []
        quien = f"DATABASE_PRINCIPAL_ID(N'{ADMIN}')"
        roles = [
            f[0]
            for f in self.filas(
                base,
                "SELECT QUOTENAME(r.name) FROM sys.database_role_members AS m "
                "JOIN sys.database_principals AS r "
                "ON r.principal_id = m.role_principal_id "
                f"WHERE m.member_principal_id = {quien}",  # nosec B608
            )
        ]
        permisos = [
            f[0]
            for f in self.filas(
                base,
                "SELECT permission_name FROM sys.database_permissions WHERE class = 0 "
                f"AND state IN ('G', 'W') AND grantee_principal_id = {quien}",  # nosec B608
            )
        ]
        distintos = len(PERMISOS_ADMIN ^ set(roles + permisos))
        if distintos:
            self.aviso(f"{base}: {ADMIN} difiere de lo esperado ({distintos})")
        else:
            print(f"   {base} · {ADMIN} coincide con lo esperado")
        login = f"ensayo_admin_{base}"
        clave = self._login(base, login)
        try:
            self.orden(base, f"ALTER USER {ADMIN} WITH LOGIN = {login}")
        except pyodbc.Error:
            # Un usuario contenido o sin login no se reasigna: se rehace igual
            self.orden(
                base,
                f"DROP USER {ADMIN}",
                f"CREATE USER {ADMIN} FOR LOGIN {login}",
                *(f"ALTER ROLE {r} ADD MEMBER {ADMIN}" for r in roles),
                *(f"GRANT {p} TO {ADMIN}" for p in permisos),
            )
        return [(ADMIN, login, clave)]

    def _sqlpackage(self, *argumentos: str) -> str:
        """Vacío si terminó bien; si no, lo publicable del error."""
        codigo, salida = self._ejecutar(["sqlpackage", *argumentos])
        if not codigo:
            return ""
        return f"salida {codigo}; {mensajes(salida)}"

    def exportar(
        self, base: DbName, login: str, clave: str, archivo: Path, *opciones: str
    ) -> str:
        cadena = (
            f"Server=localhost,1433;Database={self.nombres[base]};Encrypt=False;"
            f"TrustServerCertificate=True;User ID={login};Password={clave}"
        )
        return self._sqlpackage(
            "/Action:Export",
            f"/TargetFile:{archivo}",
            f"/SourceConnectionString:{cadena}",
            *opciones,
        )

    def exportar_todos(
        self, base: DbName, usuarios: list[tuple[str, str, str]], momento: str
    ) -> list[str]:
        """Exporta con cada usuario; devuelve los que no pudieron."""
        malos = []
        for usuario, login, clave in usuarios:
            with self.paso(f"respaldo {base} {momento}: exportar con {usuario}"):
                archivo = self.trabajo / f"{base}_{usuario}.bacpac"
                error = self.exportar(base, login, clave, archivo)
                if error:
                    self.fallo(f"respaldo {base} {momento}, {usuario}: {error}")
                    malos.append(usuario)
        return malos

    def _cambiar(
        self,
        base: str,
        roles: tuple[str, ...],
        permisos: tuple[str, ...],
        en_esquemas: str,
        negados: tuple[str, ...],
        dar: bool,
    ) -> None:
        verbo, hacia = ("GRANT", "TO") if dar else ("REVOKE", "FROM")
        accion = "ADD" if dar else "DROP"
        sentencias = [f"ALTER ROLE {r} {accion} MEMBER {RESPALDO}" for r in roles]
        sentencias += [f"{verbo} {p} {hacia} {RESPALDO}" for p in permisos]
        # Un DENY se quita con REVOKE
        sentencias += [
            f"{'DENY' if dar else 'REVOKE'} {p} {hacia} {RESPALDO}" for p in negados
        ]
        if en_esquemas:
            sentencias += [
                f"{verbo} {en_esquemas} ON SCHEMA::{f[0]} {hacia} {RESPALDO}"
                for f in self.filas(
                    base,
                    "SELECT DISTINCT QUOTENAME(SCHEMA_NAME(schema_id)) FROM sys.tables",
                )
            ]
        self.orden(base, *sentencias)

    def buscar_permiso(self, base: DbName, login: str, clave: str) -> Path | None:
        """Cómo exporta el usuario con las políticas activas: sin permisos nuevos o con
        el menor añadido."""
        archivo = self.trabajo / f"{base}_{RESPALDO}.bacpac"
        # DacFx lee las estadísticas para trocear tablas; sin paralelismo quizá no
        with self.paso(f"respaldo {base}: exportar con /MaxParallelism:1"):
            error = self.exportar(base, login, clave, archivo, "/MaxParallelism:1")
            if not error:
                self.fallo(
                    f"respaldo {base}: exporta sin permisos nuevos con "
                    "/MaxParallelism:1; añadirlo a respaldo-bd.yml antes de aplicar "
                    "las políticas"
                )
                return archivo
            self.aviso(f"respaldo {base} con /MaxParallelism:1: {error}")
        for nombre, roles, permisos, en_esquemas, negados in ALTERNATIVAS:
            with self.paso(f"respaldo {base}: exportar con {nombre}"):
                self._cambiar(base, roles, permisos, en_esquemas, negados, True)
                error = self.exportar(base, login, clave, archivo)
                if not error:
                    apaga = "SÍ" if self.puede_apagar(base) else "no"
                    self.fallo(
                        f"respaldo {base}: exporta solo añadiendo {nombre} (con eso "
                        f"{apaga} puede apagar las políticas); decidirlo antes de "
                        "aplicarlas"
                    )
                else:
                    self.aviso(f"respaldo {base} con {nombre}: {error}")
                self._cambiar(base, roles, permisos, en_esquemas, negados, False)
                if not error:
                    return archivo
        self.fallo(f"respaldo {base}: ningún añadido permite exportar")
        return None

    def puede_apagar(self, base: str) -> bool:
        """Si el usuario de respaldo apaga una política (se deshace)."""
        politica = self.filas(
            base,
            "SELECT TOP 1 QUOTENAME(SCHEMA_NAME(schema_id)) + '.' + QUOTENAME(name) "
            "FROM sys.security_policies WHERE is_enabled = 1",
        )[0][0]
        with self.conexion(base) as cursor:
            cursor.execute("BEGIN TRANSACTION")
            try:
                cursor.execute(f"EXECUTE AS USER = N'{RESPALDO}'")
                try:
                    cursor.execute(
                        f"ALTER SECURITY POLICY {politica} WITH (STATE = OFF)"
                    )
                    return True
                except pyodbc.Error:
                    return False
                finally:
                    cursor.execute("REVERT")
            finally:
                cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK")

    def respaldar(
        self,
        base: DbName,
        usuarios: list[tuple[str, str, str]],
        reales: dict[str, int],
    ) -> None:
        """Con las políticas activas: exporta, importa en otra base el BACPAC (el de
        AdminRespaldos, si salió) y compara filas."""
        # La exención, probada aunque sqlpackage falle
        vistas = self.contar(base, list(reales), None, RESPALDO)
        malas = [t for t, n in vistas.items() if n != reales[t]]
        print(f"   {base} · {RESPALDO}: {len(malas)} tablas con filas de menos")
        if malas:
            self.fallo(f"{base} · {RESPALDO} no ve todo: {', '.join(malas[:20])}")
        origen = self.particiones(base)
        malos = self.exportar_todos(base, usuarios, "con políticas activas")
        quien = RESPALDO
        if any(u == ADMIN for u, _, _ in usuarios) and ADMIN not in malos:
            quien = ADMIN
        archivo = self.trabajo / f"{base}_{quien}.bacpac"
        if quien in malos:
            _, login, clave = usuarios[0]
            encontrado = self.buscar_permiso(base, login, clave)
            if encontrado is None:
                return
            archivo = encontrado
        print(f"   {base}: se reimporta el respaldo de {archivo.stem}")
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

    def correr(self) -> None:
        with self.paso("preparar y comprobar la fase 1"):
            self.preparar()
        inicial = {b: self.esquema(b) for b in BASES}
        filas = {b: self.particiones(b) for b in BASES}

        for sentido in ("up", "down", "up"):
            with self.paso(f"migraciones: {sentido}"):
                self.migraciones(sentido)

        fase3 = self.trabajo / "fase3"
        with self.paso("fase 3: generar"):
            multientidad_fase3.main(["--salida", str(fase3)])
        sin_fase3 = {b: self.esquema(b) for b in BASES}
        for vuelta, sentido in enumerate(("up", "down", "up")):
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

        reales = {b: self.contar(b, self.propias(b), None) for b in BASES}
        # Tres momentos para el respaldo: sin políticas (debe ir como en Azure), con las
        # políticas creadas y apagadas, y activas
        usuarios: dict[str, list[tuple[str, str, str]]] = {}
        for base in BASES:
            try:
                usuarios[base] = self.usuarios_respaldo(base)
                self.exportar_todos(base, usuarios[base], "sin políticas")
            except Exception as exc:  # noqa: BLE001 - que siga el resto
                self.fallo(f"respaldo {base} sin políticas: {describir(exc)}")
        fase4 = self.trabajo / "fase4"
        with self.paso("fase 4: generar y aplicar"):
            self.generar_fase4(fase4)
            self.fase4(fase4, "00_base.up.sql", "10_politica_*.up.sql", "20_rol.up.sql")
        for base in BASES:
            try:
                # AdminRespaldos ya lo agrega 00_base
                self.orden(
                    base,
                    f"ALTER ROLE {generar_aislamiento.ROL_LECTURA} ADD MEMBER {RESPALDO}",
                )
                self.exportar_todos(base, usuarios[base], "con políticas apagadas")
            except Exception as exc:  # noqa: BLE001 - que siga el resto
                self.fallo(f"respaldo {base} con políticas apagadas: {describir(exc)}")
        with self.paso("fase 4: activar"):
            self.fase4(fase4, "activar_*.sql")
            self.verificar("verificar_aislamiento", verificar_aislamiento.main)
        with self.paso("fase 4: filas por contexto y usuario"):
            self.aislamiento(reales)
        with self.paso("fase 4: INSERT sin IdEntidad con contexto 2"):
            for base in BASES:
                self.insercion(base, reales[base])
        for base in BASES:
            try:
                self.respaldar(base, usuarios[base], reales[base])
            except Exception as exc:  # noqa: BLE001 - que sigan fuga y reversión
                self.fallo(f"respaldo {base}: {describir(exc)}")
        for base in BASES:
            with self.paso(f"probar_fuga {base}"):
                self.fuga(base)
        with self.paso("fase 4: desactivar y bajar"):
            self.fase4(
                fase4,
                "desactivar_*.sql",
                "10_politica_*.down.sql",
                "20_rol.down.sql",
                "00_base.down.sql",
            )
        with self.paso("fase 3: down"):
            self.fase3(fase3, "down")
        with self.paso("migraciones: down"):
            self.migraciones("down")
        for base in BASES:
            for cambio in diferencias(inicial[base], self.esquema(base)):
                self.fallo(f"reversión completa, {base}: {cambio}")
            despues = self.particiones(base)
            for tabla, n in filas[base].items():
                # probar_fuga agrega la segunda entidad al registro
                if despues.get(tabla) != n and tabla != "Organizacion.Entidad":
                    self.fallo(f"{base}: {tabla} pasó de {n} a {despues.get(tabla)}")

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
