"""Exporta y restaura los datos de una sola entidad (AIS-I07.4): tablas y documentos.

Desde Backend:
    python -m scripts.datos_entidad exportar --entidad N --archivo <fuera del repo>
    python -m scripts.datos_entidad importar --archivo <ruta> \
        --confirmar-base-cooperativa <base> --confirmar-base-seguridad <base>

Exporta las tablas del grupo `Propia` (propiedad extendida `multientidad`) de las dos
bases, el perfil de la entidad en CooperativaDB, sus módulos y sus documentos.

Las variables `DATOS_ENTIDAD_{COOPERATIVA,SEGURIDAD}_ODBC` y
`DATOS_ENTIDAD_MONGO_{URI,DB}` van todas o ninguna (sin ninguna, solo para exportar,
vale la configuración de la aplicación). Reglas de la restauración:

- Destino explícito y desechable: bases `*_desechable` marcadas y base de documentos
  `*_desechable`. Servidor y nombre de cada una se escriben en la orden, igual que la
  entidad. Nunca toma la configuración de la aplicación.
- La entidad debe existir en el registro del destino y estar sin datos; con
  `--reemplazar` se borran antes los de ESA entidad.
- Una transacción por base; se confirman solo cuando las dos están verificadas. Los
  documentos solo se insertan, nunca se sobrescriben. Si la confirmación queda a
  medias, repetir la orden: la base que ya coincide con el archivo no se toca.
- Cada tabla se concilia (filas, sumas y huella); las demás entidades no deben cambiar.

El archivo contiene datos personales sin cifrar: guardarlo y borrarlo como tal. No
incluye los sobres de PIN ni las tablas que no son `Propia`.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import heapq
import json
import os
import sys
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import (
    URL,
    BigInteger,
    Boolean,
    Column,
    Connection,
    Engine,
    Float,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Table,
    Unicode,
    cast,
    create_engine,
    delete,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.pool import NullPool

from app.core.config.settings import get_settings
from app.core.documentos.almacen import COLECCION
from scripts.ensayo_multientidad import resumir
from scripts.probar_fuga import SUFIJO, es_desechable
from scripts.verificar_multientidad import EXENTAS, GRUPOS

BASES = ("cooperativa", "seguridad")
PROPIA = "Propia"
REGISTRO = "Registro de entidades"
ENT = "IdEntidad"
FORMATO = 3
LOTE = 500

_RAIZ_REPO = Path(__file__).resolve().parents[2]

_ENTEROS = frozenset({"tinyint", "smallint", "int", "bigint"})
_DECIMALES = frozenset({"decimal", "numeric", "money", "smallmoney"})
_FLOTANTES = frozenset({"float", "real"})
_BINARIOS = frozenset({"binary", "varbinary", "image"})
_FECHAS_NATIVAS = frozenset({"datetime", "smalldatetime"})
# Se leen como texto: `datetime` de Python pierde el séptimo decimal
_FECHAS_TEXTO = frozenset({"date", "time", "datetime2", "datetimeoffset"})
# Sin esto el dialecto enlaza como VARCHAR y se pierden caracteres
_UNICODE = frozenset({"nchar", "nvarchar", "ntext", "xml"})
_CADENAS = _UNICODE | {"char", "varchar", "text", "uniqueidentifier"}
_SOPORTADOS = (
    _ENTEROS
    | _DECIMALES
    | _FLOTANTES
    | _BINARIOS
    | _FECHAS_NATIVAS
    | _FECHAS_TEXTO
    | _CADENAS
    | {"bit"}
)

Tabla = tuple[str, str]
_TABLA_ENTIDAD: Tabla = ("Organizacion", "Entidad")
# Del grupo registro, lo que sí es de la cooperativa. El registro de SeguridadDB no se
# restaura: decide a qué entidad entra cada organización
_PERFIL: dict[str, Tabla] = {
    "cooperativa": _TABLA_ENTIDAD,
    "seguridad": ("Organizacion", "EntidadModulo"),
}
_SQL = ("DATOS_ENTIDAD_COOPERATIVA_ODBC", "DATOS_ENTIDAD_SEGURIDAD_ODBC")
_MONGO = ("DATOS_ENTIDAD_MONGO_URI", "DATOS_ENTIDAD_MONGO_DB")


class ErrorDatos(RuntimeError):
    """Negativa o fallo propio. El mensaje solo lleva nombres de objetos."""


@dataclass(frozen=True)
class Columna:
    nombre: str
    tipo: str
    longitud: int = 0
    precision: int = 0
    escala: int = 0
    nula: bool = False
    identidad: bool = False


@dataclass(frozen=True)
class Foranea:
    nombre: str
    hija: Tabla
    padre: Tabla
    por_entidad: bool = True
    deshabilitada: bool = False
    no_confiable: bool = False
    al_borrar: str = "NO_ACTION"


@dataclass
class Catalogo:
    grupos: dict[Tabla, str | None]
    columnas: dict[Tabla, tuple[Columna, ...]]
    foraneas: list[Foranea] = field(default_factory=list)
    # Solo los habilitados
    disparadores: dict[Tabla, list[str]] = field(default_factory=dict)
    # nombre (esquema, secuencia) -> (último valor, incremento)
    secuencias: dict[Tabla, tuple[int, int]] = field(default_factory=dict)

    def propias(self) -> list[Tabla]:
        sueltas = [
            _n(t)
            for t, grupo in self.grupos.items()
            if grupo not in GRUPOS and t not in EXENTAS
        ]
        if sueltas:
            raise ErrorDatos(f"Tablas sin clasificar: {', '.join(sorted(sueltas))}")
        propias = sorted(t for t, g in self.grupos.items() if g == PROPIA)
        for tabla in propias:
            columnas = self.columnas.get(tabla, ())
            if not any(c.nombre == ENT for c in columnas):
                raise ErrorDatos(f"Tabla propia sin {ENT}: {_n(tabla)}")
        for tabla in sorted(self.columnas):
            for c in self.columnas[tabla]:
                if tabla in propias and c.tipo not in _SOPORTADOS:
                    raise ErrorDatos(f"Tipo no soportado: {_n(tabla)}.{c.nombre}")
        return propias


def _n(tabla: Tabla) -> str:
    return f"{tabla[0]}.{tabla[1]}"


# --- Motor SQL Server ------------------------------------------------------------------

_TABLAS = text("""
    SELECT s.name AS esquema, t.name AS tabla, CONVERT(nvarchar(40), p.value) AS grupo
    FROM sys.tables AS t
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    LEFT JOIN sys.extended_properties AS p
        ON p.class = 1 AND p.major_id = t.object_id AND p.minor_id = 0
       AND p.name = N'multientidad'
    WHERE t.is_ms_shipped = 0
""")

# Sin calculadas, generadas ni rowversion (189): el motor las vuelve a crear
_COLUMNAS = text("""
    SELECT s.name AS esquema, t.name AS tabla, c.name AS columna,
           TYPE_NAME(c.system_type_id) AS tipo, c.max_length AS longitud,
           c.precision AS precision_, c.scale AS escala, c.is_nullable AS nula,
           c.is_identity AS identidad
    FROM sys.columns AS c
    JOIN sys.tables AS t ON t.object_id = c.object_id
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    WHERE t.is_ms_shipped = 0 AND c.is_computed = 0 AND c.system_type_id <> 189
      AND c.generated_always_type = 0
    ORDER BY s.name, t.name, c.column_id
""")

_FORANEAS = text("""
    SELECT f.name AS nombre, s.name AS esquema, t.name AS tabla,
           rs.name AS ref_esquema, rt.name AS ref_tabla,
           f.is_disabled AS deshabilitada, f.is_not_trusted AS no_confiable,
           f.delete_referential_action_desc AS al_borrar,
           CASE WHEN EXISTS (
               SELECT 1 FROM sys.foreign_key_columns AS k
               JOIN sys.columns AS c ON c.object_id = k.parent_object_id
                   AND c.column_id = k.parent_column_id
               JOIN sys.columns AS rc ON rc.object_id = k.referenced_object_id
                   AND rc.column_id = k.referenced_column_id
               WHERE k.constraint_object_id = f.object_id
                 AND c.name = N'IdEntidad' AND rc.name = N'IdEntidad'
           ) THEN 1 ELSE 0 END AS por_entidad
    FROM sys.foreign_keys AS f
    JOIN sys.tables AS t ON t.object_id = f.parent_object_id
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    JOIN sys.tables AS rt ON rt.object_id = f.referenced_object_id
    JOIN sys.schemas AS rs ON rs.schema_id = rt.schema_id
""")

_DISPARADORES = text("""
    SELECT s.name AS esquema, t.name AS tabla, tr.name AS nombre
    FROM sys.triggers AS tr
    JOIN sys.tables AS t ON t.object_id = tr.parent_id
    JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    WHERE tr.is_disabled = 0
""")

_SECUENCIAS = text("""
    SELECT s.name AS esquema, q.name AS nombre,
           CONVERT(bigint, q.current_value) AS actual,
           CONVERT(bigint, q.increment) AS incremento
    FROM sys.sequences AS q
    JOIN sys.schemas AS s ON s.schema_id = q.schema_id
""")

# El DDL se arma en el servidor con QUOTENAME a partir del propio catálogo
_DESACTIVAR_DISPARADOR = text("""
    SET NOCOUNT ON;
    DECLARE @sql nvarchar(max) = (
        SELECT N'ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name)
             + N' DISABLE TRIGGER ' + QUOTENAME(tr.name)
        FROM sys.triggers AS tr
        JOIN sys.tables AS t ON t.object_id = tr.parent_id
        JOIN sys.schemas AS s ON s.schema_id = t.schema_id
        WHERE s.name = :esquema AND t.name = :tabla AND tr.name = :nombre);
    IF @sql IS NULL THROW 50001, N'Disparador inexistente.', 1;
    EXEC sys.sp_executesql @sql;
""")

_ACTIVAR_DISPARADOR = text("""
    SET NOCOUNT ON;
    DECLARE @sql nvarchar(max) = (
        SELECT N'ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name)
             + N' ENABLE TRIGGER ' + QUOTENAME(tr.name)
        FROM sys.triggers AS tr
        JOIN sys.tables AS t ON t.object_id = tr.parent_id
        JOIN sys.schemas AS s ON s.schema_id = t.schema_id
        WHERE s.name = :esquema AND t.name = :tabla AND tr.name = :nombre);
    IF @sql IS NULL THROW 50001, N'Disparador inexistente.', 1;
    EXEC sys.sp_executesql @sql;
""")

_CAMBIAR_FORANEA = text("""
    SET NOCOUNT ON;
    DECLARE @accion nvarchar(40) = CASE :modo
        WHEN 'quitar' THEN N' NOCHECK CONSTRAINT '
        WHEN 'validar' THEN N' WITH CHECK CHECK CONSTRAINT '
        ELSE N' CHECK CONSTRAINT ' END;
    DECLARE @sql nvarchar(max) = (
        SELECT N'ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name)
             + @accion + QUOTENAME(f.name)
        FROM sys.foreign_keys AS f
        JOIN sys.tables AS t ON t.object_id = f.parent_object_id
        JOIN sys.schemas AS s ON s.schema_id = t.schema_id
        WHERE s.name = :esquema AND t.name = :tabla AND f.name = :nombre);
    IF @sql IS NULL THROW 50001, N'Clave foranea inexistente.', 1;
    EXEC sys.sp_executesql @sql;
""")

_AVANZAR_SECUENCIA = text("""
    SET NOCOUNT ON;
    DECLARE @sql nvarchar(max) = (
        SELECT N'ALTER SEQUENCE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(q.name)
             + N' RESTART WITH ' + CONVERT(nvarchar(20), CONVERT(bigint, :siguiente))
        FROM sys.sequences AS q
        JOIN sys.schemas AS s ON s.schema_id = q.schema_id
        WHERE s.name = :esquema AND q.name = :nombre);
    IF @sql IS NULL THROW 50001, N'Secuencia inexistente.', 1;
    EXEC sys.sp_executesql @sql;
""")

_FIJAR = text(
    "DECLARE @e smallint = :v; "
    "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = @e"
)
_LEER_CONTEXTO = text("SELECT CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))")
_NOMBRE_BASE = text(
    "SELECT CONVERT(nvarchar(128), SERVERPROPERTY('ServerName')), DB_NAME()"
)
# Sin permiso el catálogo oculta tablas y la copia saldría incompleta sin error
_PERMISOS = text("""
    SELECT CASE WHEN
        HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'VIEW DEFINITION') = 1
        AND HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'SELECT') = 1
        AND NOT EXISTS (
            SELECT 1 FROM sys.database_permissions AS p
            JOIN sys.user_token AS u ON u.principal_id = p.grantee_principal_id
            WHERE p.state = 'D'
              AND p.permission_name IN ('SELECT', 'VIEW DEFINITION', 'CONTROL'))
    THEN 1 ELSE 0 END
""")
_MARCA = text(
    "SELECT CONVERT(nvarchar(10), value) FROM sys.extended_properties "
    "WHERE class = 0 AND name = N'multientidad_desechable'"
)
_ENTIDADES = text("SELECT IdEntidad FROM Organizacion.Entidad")
_ENTIDAD = text(
    "SELECT IdOrganizacionWorkOS AS organizacion, RUC AS ruc "
    "FROM Organizacion.Entidad WHERE IdEntidad = :e"
)


class MotorSql:
    """Todo lo propio de SQL Server. Los datos se leen y escriben con SQLAlchemy Core."""

    aislamiento_lectura: str | None = "SNAPSHOT"

    def leer_catalogo(self, conn: Connection) -> Catalogo:
        def filas(sentencia: Any) -> Sequence[Any]:
            return conn.execute(sentencia).mappings().all()

        columnas: dict[Tabla, list[Columna]] = {}
        for f in filas(_COLUMNAS):
            columnas.setdefault((f["esquema"], f["tabla"]), []).append(
                Columna(
                    f["columna"],
                    str(f["tipo"]),
                    int(f["longitud"]),
                    int(f["precision_"]),
                    int(f["escala"]),
                    bool(f["nula"]),
                    bool(f["identidad"]),
                )
            )
        disparadores: dict[Tabla, list[str]] = {}
        for f in filas(_DISPARADORES):
            disparadores.setdefault((f["esquema"], f["tabla"]), []).append(f["nombre"])
        return Catalogo(
            {(f["esquema"], f["tabla"]): f["grupo"] for f in filas(_TABLAS)},
            {t: tuple(c) for t, c in columnas.items()},
            [
                Foranea(
                    f["nombre"],
                    (f["esquema"], f["tabla"]),
                    (f["ref_esquema"], f["ref_tabla"]),
                    bool(f["por_entidad"]),
                    bool(f["deshabilitada"]),
                    bool(f["no_confiable"]),
                    f["al_borrar"],
                )
                for f in filas(_FORANEAS)
            ],
            disparadores,
            {
                (f["esquema"], f["nombre"]): (int(f["actual"]), int(f["incremento"]))
                for f in filas(_SECUENCIAS)
            },
        )

    def fijar_entidad(self, conn: Connection, id_entidad: int) -> None:
        conn.execute(_FIJAR, {"v": id_entidad})
        if conn.execute(_LEER_CONTEXTO).scalar_one() != id_entidad:
            raise ErrorDatos("No se pudo fijar la entidad en la sesión.")

    def base(self, conn: Connection) -> tuple[str, str, bool]:
        """Servidor, base y si está marcada como desechable."""
        servidor, nombre = conn.execute(_NOMBRE_BASE).one()
        marca = conn.execute(_MARCA).scalar()
        return str(servidor), str(nombre), es_desechable(str(nombre), marca)

    def comprobar_permisos(self, conn: Connection) -> None:
        if conn.execute(_PERMISOS).scalar_one() != 1:
            raise ErrorDatos(
                "Permiso insuficiente: se exige SELECT y VIEW DEFINITION sobre toda "
                "la base, sin denegaciones."
            )

    def entidades(self, conn: Connection) -> list[int]:
        return sorted(int(x) for x in conn.execute(_ENTIDADES).scalars())

    def identidad_entidad(
        self, conn: Connection, id_entidad: int
    ) -> dict[str, str | None] | None:
        fila = conn.execute(_ENTIDAD, {"e": id_entidad}).mappings().first()
        return dict(fila) if fila else None

    def disparador(
        self, conn: Connection, tabla: Tabla, nombre: str, activo: bool
    ) -> None:
        conn.execute(
            _ACTIVAR_DISPARADOR if activo else _DESACTIVAR_DISPARADOR,
            {"esquema": tabla[0], "tabla": tabla[1], "nombre": nombre},
        )

    def foranea(self, conn: Connection, fk: Foranea, modo: str) -> None:
        """`modo`: quitar, validar o activar (sin validar lo ya no confiable)."""
        conn.execute(
            _CAMBIAR_FORANEA,
            {
                "modo": modo,
                "esquema": fk.hija[0],
                "tabla": fk.hija[1],
                "nombre": fk.nombre,
            },
        )

    def secuencia_actual(self, conn: Connection, secuencia: Tabla) -> int:
        for f in conn.execute(_SECUENCIAS).mappings():
            if (f["esquema"], f["nombre"]) == secuencia:
                return int(f["actual"])
        raise ErrorDatos(f"Secuencia inexistente: {_n(secuencia)}")

    def avanzar_secuencia(
        self, conn: Connection, secuencia: Tabla, siguiente: int
    ) -> None:
        conn.execute(
            _AVANZAR_SECUENCIA,
            {"esquema": secuencia[0], "nombre": secuencia[1], "siguiente": siguiente},
        )


# --- Filas -----------------------------------------------------------------------------


def _tipo(columna: Columna) -> Any:
    t = columna.tipo
    if t == "bigint":
        return BigInteger()
    if t in _ENTEROS:
        return Integer()
    if t in _DECIMALES:
        return Numeric(columna.precision or 19, columna.escala)
    if t in _FLOTANTES:
        return Float()
    if t in _BINARIOS:
        return LargeBinary()
    if t == "bit":
        return Boolean()
    if t in _FECHAS_NATIVAS:
        # `DateTime` de SQLite rechaza texto; el motor SQL Server recibe un datetime
        return None
    return Unicode() if t in _UNICODE else String()


def tabla_core(tabla: Tabla, columnas: Sequence[Columna]) -> Table:
    """Solo la identidad se declara como clave: así SQLAlchemy activa IDENTITY_INSERT."""
    definiciones = []
    for c in columnas:
        tipo = _tipo(c)
        extra: dict[str, Any] = (
            {"primary_key": True, "autoincrement": True}
            if c.identidad
            else {"autoincrement": False}
        )
        definiciones.append(Column(c.nombre, type_=tipo, **extra))
    return Table(
        tabla[1],
        MetaData(),
        *definiciones,
        schema=tabla[0],
        implicit_returning=False,
    )


def serializar(valor: Any, columna: Columna) -> Any:
    if valor is None:
        return None
    if columna.tipo in _BINARIOS:
        return base64.b64encode(bytes(valor)).decode("ascii")
    if columna.tipo in _DECIMALES:
        return str(Decimal(str(valor)))
    if columna.tipo == "bit":
        return bool(valor)
    if isinstance(valor, datetime):
        return valor.isoformat()
    if columna.tipo in _ENTEROS or columna.tipo in _FLOTANTES:
        return valor
    return str(valor)


def deserializar(valor: Any, columna: Columna) -> Any:
    if valor is None:
        return None
    if columna.tipo in _BINARIOS:
        return base64.b64decode(valor)
    if columna.tipo in _DECIMALES:
        return Decimal(valor)
    if columna.tipo in _FECHAS_NATIVAS:
        return datetime.fromisoformat(valor)
    return valor


def leer_filas(
    conn: Connection,
    tabla: Tabla,
    columnas: Sequence[Columna],
    id_entidad: int | None = None,
) -> list[list[Any]]:
    t = tabla_core(tabla, columnas)
    seleccion = [
        cast(t.c[c.nombre], String(48)).label(c.nombre)
        if c.tipo in _FECHAS_TEXTO
        else t.c[c.nombre]
        for c in columnas
    ]
    consulta = select(*seleccion)
    if id_entidad is not None:
        consulta = consulta.where(t.c[ENT] == id_entidad)
    return [
        [serializar(v, c) for v, c in zip(fila, columnas, strict=True)]
        for fila in conn.execute(consulta)
    ]


def _linea(fila: Sequence[Any]) -> str:
    return json.dumps(list(fila), ensure_ascii=False, separators=(",", ":"))


def huella(
    filas: Sequence[Sequence[Any]], columnas: Sequence[Columna]
) -> dict[str, Any]:
    """Filas, sumas numéricas y SHA-256 del contenido, sin depender del orden."""
    resumen = hashlib.sha256()
    for linea in sorted(_linea(f) for f in filas):
        resumen.update(linea.encode("utf-8") + b"\n")
    sumas = {}
    for i, c in enumerate(columnas):
        if c.nombre != ENT and (c.tipo in _ENTEROS or c.tipo in _DECIMALES):
            total = sum((Decimal(str(f[i])) for f in filas if f[i] is not None), 0)
            sumas[c.nombre] = str(total)
    return {"filas": len(filas), "sumas": sumas, "sha256": resumen.hexdigest()}


def huellas_entidad(
    conn: Connection, cat: Catalogo, tablas: Sequence[Tabla], id_entidad: int
) -> dict[str, dict[str, Any]]:
    return {
        _n(t): huella(leer_filas(conn, t, cat.columnas[t], id_entidad), cat.columnas[t])
        for t in tablas
    }


def _diferencias(esperado: Mapping[str, Any], actual: Mapping[str, Any]) -> list[str]:
    return sorted(
        k for k in set(esperado) | set(actual) if esperado.get(k) != actual.get(k)
    )


def _huellas_comunes(
    conn: Connection, cat: Catalogo, propias: Sequence[Tabla]
) -> dict[str, str]:
    """Catálogos compartidos a los que apuntan las tablas propias. Sin fechas: cada base
    las pone al sembrar."""
    padres = {
        f.padre
        for f in cat.foraneas
        if f.hija in propias
        and f.padre not in propias
        and cat.grupos.get(f.padre) != REGISTRO
    }
    resultado = {}
    for tabla in sorted(padres):
        columnas = [
            c
            for c in cat.columnas[tabla]
            if c.tipo not in _FECHAS_TEXTO | _FECHAS_NATIVAS
        ]
        if any(c.tipo not in _SOPORTADOS for c in columnas):
            raise ErrorDatos(f"Tipo no soportado en catálogo común: {_n(tabla)}")
        resultado[_n(tabla)] = huella(leer_filas(conn, tabla, columnas), columnas)[
            "sha256"
        ]
    return resultado


def ordenar_tablas(
    tablas: Sequence[Tabla], foraneas: Sequence[Foranea]
) -> tuple[list[Tabla], list[Foranea]]:
    """Orden de inserción (padres primero) y las FK que hay que suspender: las
    autorreferencias y las de ciclos."""
    conjunto = set(tablas)
    internas = [f for f in foraneas if f.hija in conjunto and f.padre in conjunto]
    hijos: dict[Tabla, set[Tabla]] = {t: set() for t in conjunto}
    for f in internas:
        if f.hija != f.padre:
            hijos[f.padre].add(f.hija)
    grado = {t: sum(t in h for h in hijos.values()) for t in conjunto}
    cola = [t for t, g in grado.items() if g == 0]
    heapq.heapify(cola)
    orden: list[Tabla] = []
    while cola:
        actual = heapq.heappop(cola)
        orden.append(actual)
        for hija in sorted(hijos[actual]):
            grado[hija] -= 1
            if grado[hija] == 0:
                heapq.heappush(cola, hija)
    restantes = conjunto - set(orden)
    orden.extend(sorted(restantes))
    suspender = [
        f
        for f in internas
        if not f.deshabilitada
        and (f.hija == f.padre or (f.hija in restantes and f.padre in restantes))
    ]
    return orden, suspender


# --- Exportar e importar una base ------------------------------------------------------


@dataclass
class DatosBase:
    meta: dict[str, Any]
    filas: dict[str, list[list[Any]]]


def _perfil(cat: Catalogo, base: str) -> list[Tabla]:
    tabla = _PERFIL[base]
    if tabla not in cat.columnas:
        return []
    if any(c.tipo not in _SOPORTADOS for c in cat.columnas[tabla]):
        raise ErrorDatos(f"Tipo no soportado: {_n(tabla)}")
    return [tabla]


def exportar_base(
    motor: MotorSql, conn: Connection, id_entidad: int, base: str
) -> DatosBase:
    motor.comprobar_permisos(conn)
    cat = motor.leer_catalogo(conn)
    propias = cat.propias()
    tablas = propias + _perfil(cat, base)
    motor.fijar_entidad(conn, id_entidad)
    filas = {_n(t): leer_filas(conn, t, cat.columnas[t], id_entidad) for t in tablas}
    meta = {
        "tablas": {
            _n(t): {
                "columnas": [asdict(c) for c in cat.columnas[t]],
                "huella": huella(filas[_n(t)], cat.columnas[t]),
            }
            for t in tablas
        },
        "comunes": _huellas_comunes(conn, cat, propias),
        "secuencias": {_n(s): list(v) for s, v in cat.secuencias.items()},
        "no_exportadas": sorted(
            _n(t)
            for t, g in cat.grupos.items()
            if g not in (PROPIA, None) and t not in tablas
        ),
    }
    return DatosBase(meta, filas)


def _comprobar_archivo(
    cat: Catalogo, tablas_destino: Sequence[Tabla], datos: DatosBase, id_entidad: int
) -> None:
    tablas = datos.meta["tablas"]
    if distintas := _diferencias(
        {_n(t): [asdict(c) for c in cat.columnas[t]] for t in tablas_destino},
        {nombre: v["columnas"] for nombre, v in tablas.items()},
    ):
        raise ErrorDatos(f"El esquema no coincide: {', '.join(distintas[:10])}")
    for t in tablas_destino:
        columnas, filas = cat.columnas[t], datos.filas[_n(t)]
        posicion = [c.nombre for c in columnas].index(ENT)
        if any(f[posicion] != id_entidad for f in filas):
            raise ErrorDatos(f"Filas de otra entidad en el archivo: {_n(t)}")
        if huella(filas, columnas) != tablas[_n(t)]["huella"]:
            raise ErrorDatos(f"Archivo alterado o dañado: {_n(t)}")


def _insertar(
    conn: Connection,
    modelo: Table,
    columnas: Sequence[Columna],
    filas: Sequence[Sequence[Any]],
) -> None:
    for inicio in range(0, len(filas), LOTE):
        conn.execute(
            insert(modelo),
            [
                {
                    c.nombre: deserializar(v, c)
                    for c, v in zip(columnas, fila, strict=True)
                }
                for fila in filas[inicio : inicio + LOTE]
            ],
        )


def _misma_cooperativa(
    columnas: Sequence[Columna],
    previas: Sequence[Sequence[Any]],
    nuevas: Sequence[Sequence[Any]],
) -> bool:
    """El perfil del destino y el del archivo no pueden contradecirse."""
    for i, c in enumerate(columnas):
        if c.nombre in ("RUC", "IdOrganizacionWorkOS") and previas and nuevas:
            a, b = previas[0][i], nuevas[0][i]
            if a is not None and b is not None and a.strip() != b.strip():
                return False
    return True


def _restaurar_perfil(
    conn: Connection,
    tabla: Tabla,
    columnas: Sequence[Columna],
    filas: Sequence[Sequence[Any]],
    id_entidad: int,
) -> None:
    t = tabla_core(tabla, columnas)
    propia = t.c[ENT] == id_entidad
    if tabla != _TABLA_ENTIDAD:
        conn.execute(delete(t).where(propia))
    elif leer_filas(conn, tabla, columnas, id_entidad):
        # Otras tablas apuntan a la fila: se actualiza, no se borra
        if filas:
            valores = {
                c.nombre: deserializar(v, c)
                for c, v in zip(columnas, filas[0], strict=True)
                if c.nombre != ENT
            }
            conn.execute(update(t).where(propia).values(valores))
        return
    _insertar(conn, t, columnas, filas)


def _revisar_secuencias(
    motor: MotorSql,
    conn: Connection,
    cat: Catalogo,
    datos: DatosBase,
    otras: Sequence[int],
    nombre: str,
) -> list[str]:
    """Las avanza solo si no hay otras entidades; si las hay, avisa."""
    avisos = []
    for secuencia, (_, incremento) in cat.secuencias.items():
        origen = datos.meta["secuencias"].get(_n(secuencia))
        if not origen or incremento <= 0:
            continue
        # Se relee: otros pueden haberla usado desde que se leyó el catálogo
        if motor.secuencia_actual(conn, secuencia) >= origen[0]:
            continue
        if otras:
            # Compartida: reiniciarla podría hacerla retroceder
            avisos.append(
                f"{nombre}: secuencia {_n(secuencia)} atrasada, no se tocó; "
                f"ajustar en ventana de mantenimiento a {origen[0] + incremento}"
            )
        else:
            motor.avanzar_secuencia(conn, secuencia, origen[0] + incremento)
    return avisos


def importar_base(
    motor: MotorSql,
    conn: Connection,
    datos: DatosBase,
    id_entidad: int,
    *,
    base: str,
    otras: Sequence[int],
    confirmar: tuple[str, str],
    reemplazar: bool,
) -> tuple[int | None, list[str]]:
    """Restaura dentro de la transacción de `conn`; quien llama confirma o revierte.

    Devuelve las filas escritas (nulo si la base ya coincidía) y los avisos."""
    servidor, nombre, desechable = motor.base(conn)
    if (confirmar[0].casefold(), confirmar[1]) != (servidor.casefold(), nombre):
        raise ErrorDatos("El servidor o la base confirmados no son los conectados.")
    if not desechable:
        raise ErrorDatos(f"Negado: {nombre} no está marcada como base desechable.")

    motor.comprobar_permisos(conn)
    cat = motor.leer_catalogo(conn)
    propias = cat.propias()
    perfil = _perfil(cat, base)
    tablas = propias + perfil
    for fk in cat.foraneas:
        if fk.padre in propias and fk.hija in propias and not fk.por_entidad:
            raise ErrorDatos(f"Clave foránea sin {ENT}: {fk.nombre}")
        if (
            reemplazar
            and fk.padre in propias
            and fk.hija not in propias
            and fk.al_borrar != "NO_ACTION"
        ):
            raise ErrorDatos(f"Borrado en cascada fuera de la entidad: {fk.nombre}")
    _comprobar_archivo(cat, tablas, datos, id_entidad)
    if distintas := _diferencias(
        datos.meta["comunes"], _huellas_comunes(conn, cat, propias)
    ):
        raise ErrorDatos(f"Catálogos comunes distintos: {', '.join(distintas[:10])}")

    motor.fijar_entidad(conn, id_entidad)
    previas = {t: leer_filas(conn, t, cat.columnas[t], id_entidad) for t in tablas}
    if _TABLA_ENTIDAD in perfil and not _misma_cooperativa(
        cat.columnas[_TABLA_ENTIDAD],
        previas[_TABLA_ENTIDAD],
        datos.filas[_n(_TABLA_ENTIDAD)],
    ):
        raise ErrorDatos(f"El perfil en {nombre} es de otra cooperativa.")
    esperado = {n: v["huella"] for n, v in datos.meta["tablas"].items()}
    actual = {_n(t): huella(previas[t], cat.columnas[t]) for t in tablas}
    distintas = _diferencias(esperado, actual)
    if not distintas:
        # El aviso se repite: el del primer intento se pierde si la confirmación falló
        return None, _revisar_secuencias(motor, conn, cat, datos, otras, nombre)
    ocupadas = [_n(t) for t in tablas if previas[t] and _n(t) in distintas]
    ocupadas += [_n(t) for t in propias if previas[t] and _n(t) not in distintas]
    if ocupadas and not reemplazar:
        raise ErrorDatos(
            f"Negado: la entidad ya tiene datos en {', '.join(ocupadas[:10])}"
        )

    antes = {}
    for otra in otras:
        motor.fijar_entidad(conn, otra)
        antes[otra] = huellas_entidad(conn, cat, tablas, otra)

    motor.fijar_entidad(conn, id_entidad)
    orden, suspender = ordenar_tablas(propias, cat.foraneas)
    modelos = {t: tabla_core(t, cat.columnas[t]) for t in propias}
    apagados = [(t, d) for t in tablas for d in cat.disparadores.get(t, ())]
    for tabla, disparador in apagados:
        motor.disparador(conn, tabla, disparador, False)
    for fk in suspender:
        motor.foranea(conn, fk, "quitar")

    if reemplazar:
        for tabla in reversed(orden):
            t = modelos[tabla]
            conn.execute(delete(t).where(t.c[ENT] == id_entidad))

    total = 0
    # Primero el perfil: hay tablas propias que apuntan a él
    for tabla in perfil:
        if _n(tabla) in distintas:
            filas = datos.filas[_n(tabla)]
            _restaurar_perfil(conn, tabla, cat.columnas[tabla], filas, id_entidad)
            total += len(filas)
    for tabla in orden:
        filas = datos.filas[_n(tabla)]
        _insertar(conn, modelos[tabla], cat.columnas[tabla], filas)
        total += len(filas)

    for fk in suspender:
        motor.foranea(conn, fk, "activar" if fk.no_confiable else "validar")
    for tabla, disparador in apagados:
        motor.disparador(conn, tabla, disparador, True)

    avisos = _revisar_secuencias(motor, conn, cat, datos, otras, nombre)

    if distintas := _diferencias(
        esperado, huellas_entidad(conn, cat, tablas, id_entidad)
    ):
        raise ErrorDatos(f"Conciliación fallida: {', '.join(distintas[:10])}")
    for otra in otras:
        motor.fijar_entidad(conn, otra)
        if distintas := _diferencias(
            antes[otra], huellas_entidad(conn, cat, tablas, otra)
        ):
            raise ErrorDatos(
                f"Cambiaron datos de otra entidad: {', '.join(distintas[:10])}"
            )
    return total, avisos


# --- Documentos ------------------------------------------------------------------------


def filtro_documentos(id_entidad: int) -> dict[str, Any]:
    """Igual que el almacén: los anteriores sin `idEntidad` son de la entidad 1."""
    if id_entidad == 1:
        return {"$or": [{"idEntidad": 1}, {"idEntidad": None}]}
    return {"idEntidad": id_entidad}


def _doc_a_texto(doc: Mapping[str, Any]) -> str:
    from bson import json_util

    return json_util.dumps(
        doc, json_options=json_util.CANONICAL_JSON_OPTIONS, sort_keys=True
    )


def exportar_documentos(coleccion: Any, id_entidad: int) -> list[str]:
    return sorted(
        _doc_a_texto(d) for d in coleccion.find(filtro_documentos(id_entidad))
    )


def insertar_documentos(
    coleccion: Any, lineas: Sequence[str], id_entidad: int, insertados: list[Any]
) -> None:
    """Solo inserta. `insertados` recibe las claves nuevas, para poder compensar."""
    from bson import json_util

    documentos = [json_util.loads(linea) for linea in lineas]
    visibles = (id_entidad, None) if id_entidad == 1 else (id_entidad,)
    if any(d.get("idEntidad") not in visibles for d in documentos):
        raise ErrorDatos("Documentos de otra entidad en el archivo.")
    nuevos = []
    for doc, linea in zip(documentos, lineas, strict=True):
        previo = coleccion.find_one({"_id": doc["_id"]})
        if previo is None:
            nuevos.append(doc)
        elif _doc_a_texto(previo) != linea:
            raise ErrorDatos("Hay un documento distinto con la misma clave.")
    for doc in nuevos:
        coleccion.insert_one(doc)
        insertados.append(doc["_id"])


# --- Archivo ---------------------------------------------------------------------------


def validar_ruta_fuera_repo(ruta: Path, raiz_repo: Path = _RAIZ_REPO) -> Path:
    resuelta = ruta.resolve()
    if resuelta.is_relative_to(raiz_repo.resolve()):
        raise ErrorDatos("El archivo exportado debe ubicarse fuera del repositorio.")
    return resuelta


def _sha(lineas: Sequence[str]) -> str:
    return hashlib.sha256("\n".join(lineas).encode("utf-8")).hexdigest()


def escribir_paquete(
    ruta: Path,
    id_entidad: int,
    identidad: Mapping[str, Any],
    bases: Mapping[str, DatosBase],
    documentos: list[str] | None,
) -> None:
    """Crea el archivo; nunca sobrescribe uno existente."""
    manifiesto = {
        "formato": FORMATO,
        "id_entidad": id_entidad,
        "identidad": dict(identidad),
        "bases": {b: d.meta for b, d in bases.items()},
        "documentos": None
        if documentos is None
        else {"total": len(documentos), "sha256": _sha(documentos)},
    }
    descriptor = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with (
            os.fdopen(descriptor, "wb") as destino,
            zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z,
        ):
            z.writestr("manifiesto.json", json.dumps(manifiesto, ensure_ascii=False))
            for base, datos in bases.items():
                for tabla, filas in datos.filas.items():
                    z.writestr(
                        f"{base}/{tabla}.jsonl", "\n".join(_linea(f) for f in filas)
                    )
            if documentos is not None:
                z.writestr("documentos.jsonl", "\n".join(documentos))
    except BaseException:
        ruta.unlink(missing_ok=True)
        raise


def _lineas(z: zipfile.ZipFile, nombre: str) -> list[str]:
    contenido = z.read(nombre).decode("utf-8")
    # No `splitlines`: parte también por separadores Unicode que van dentro del JSON
    return contenido.split("\n") if contenido else []


def leer_paquete(
    ruta: Path,
) -> tuple[dict[str, Any], dict[str, DatosBase], list[str] | None]:
    with zipfile.ZipFile(ruta) as z:
        manifiesto = json.loads(z.read("manifiesto.json"))
        if manifiesto.get("formato") != FORMATO:
            raise ErrorDatos("Formato de archivo no admitido.")
        bases = {
            base: DatosBase(
                manifiesto["bases"][base],
                {
                    tabla: [json.loads(x) for x in _lineas(z, f"{base}/{tabla}.jsonl")]
                    for tabla in manifiesto["bases"][base]["tablas"]
                },
            )
            for base in BASES
        }
        documentos = None
        if esperado := manifiesto["documentos"]:
            documentos = _lineas(z, "documentos.jsonl")
            if _sha(documentos) != esperado["sha256"]:
                raise ErrorDatos("Archivo alterado o dañado: documentos")
    return manifiesto, bases, documentos


# --- Orquestación ----------------------------------------------------------------------


def exportar(
    motor: MotorSql,
    motores: Mapping[str, Engine],
    archivo: Path,
    id_entidad: int,
    coleccion: Any | None,
) -> dict[str, Any]:
    """`coleccion` nula: sin documentos."""
    destino = validar_ruta_fuera_repo(archivo)
    bases: dict[str, DatosBase] = {}
    identidad = None
    for base in BASES:
        with motores[base].connect() as conn:
            if motor.aislamiento_lectura:
                conn = conn.execution_options(isolation_level=motor.aislamiento_lectura)
            if base == "seguridad":
                identidad = motor.identidad_entidad(conn, id_entidad)
                if identidad is None:
                    raise ErrorDatos("La entidad no está en el registro.")
            bases[base] = exportar_base(motor, conn, id_entidad, base)
            conn.rollback()
    documentos = (
        None if coleccion is None else exportar_documentos(coleccion, id_entidad)
    )
    escribir_paquete(destino, id_entidad, identidad or {}, bases, documentos)
    resumen: dict[str, Any] = {
        b: sum(len(f) for f in datos.filas.values()) for b, datos in bases.items()
    }
    resumen["documentos"] = len(documentos or ())
    resumen["avisos"] = _no_exportadas(bases)
    return resumen


def _no_exportadas(bases: Mapping[str, DatosBase]) -> list[str]:
    return [
        f"{b}: no exportadas: {', '.join(d.meta['no_exportadas']) or 'ninguna'}"
        for b, d in bases.items()
    ]


def importar(
    motor: MotorSql,
    motores: Mapping[str, Engine],
    archivo: Path,
    coleccion: Any | None,
    *,
    id_entidad: int,
    confirmar: Mapping[str, tuple[str, str]],
    reemplazar: bool = False,
    sin_documentos: bool = False,
) -> dict[str, Any]:
    """`confirmar`: (servidor, base) escritos para cada base."""
    manifiesto, bases, documentos = leer_paquete(archivo.resolve())
    if int(manifiesto["id_entidad"]) != id_entidad:
        raise ErrorDatos("El archivo es de otra entidad que la indicada.")
    if sin_documentos:
        documentos = None
    elif documentos is None:
        raise ErrorDatos("El archivo no trae documentos: use --sin-documentos.")
    elif coleccion is None:
        raise ErrorDatos("Falta el destino de documentos (o use --sin-documentos).")

    resumen: dict[str, Any] = {}
    avisos = _no_exportadas(bases)
    insertados: list[Any] = []
    confirmadas: list[str] = []
    confirmando = False
    with _conexiones(motores) as conexiones:
        try:
            seguridad = conexiones["seguridad"]
            identidad = motor.identidad_entidad(seguridad, id_entidad)
            if identidad is None:
                raise ErrorDatos("La entidad no está en el registro del destino.")
            if identidad != manifiesto["identidad"] or (
                id_entidad != 1 and not any(identidad.values())
            ):
                raise ErrorDatos("La entidad del destino no es la misma cooperativa.")
            otras = [e for e in motor.entidades(seguridad) if e != id_entidad]
            for base in BASES:
                total, propios = importar_base(
                    motor,
                    conexiones[base],
                    bases[base],
                    id_entidad,
                    base=base,
                    otras=otras,
                    confirmar=confirmar[base],
                    reemplazar=reemplazar,
                )
                resumen[base] = "ya restaurada" if total is None else total
                avisos += propios
            if coleccion is not None and documentos is not None:
                insertar_documentos(coleccion, documentos, id_entidad, insertados)
            resumen["documentos"] = len(documentos or ())
            confirmando = True
            for base in BASES:
                conexiones[base].commit()
                confirmadas.append(base)
        except BaseException as exc:
            for conn in conexiones.values():
                with suppress(Exception):
                    conn.rollback()
            if confirmando:
                # Una confirmación fallida pudo aplicarse: los documentos se conservan
                raise ErrorDatos(
                    "Restauración parcial o incierta; confirmadas: "
                    f"{', '.join(confirmadas) or 'ninguna segura'}. No se borraron "
                    "documentos: repita la misma orden."
                ) from exc
            if coleccion is not None:
                for clave in insertados:
                    coleccion.delete_one({"_id": clave})
            raise
    resumen["avisos"] = avisos
    return resumen


@contextmanager
def _conexiones(motores: Mapping[str, Engine]) -> Iterator[dict[str, Connection]]:
    with motores["cooperativa"].connect() as c, motores["seguridad"].connect() as s:
        yield {"cooperativa": c, "seguridad": s}


# --- Línea de órdenes ------------------------------------------------------------------


def _motor_odbc(odbc: str) -> Engine:
    url = URL.create("mssql+pyodbc", query={"odbc_connect": odbc})
    return create_engine(url, poolclass=NullPool, hide_parameters=True)


def leer_entorno(para_importar: bool, sin_documentos: bool) -> dict[str, str] | None:
    """Todas las variables o ninguna: mezclar orígenes mezcla ambientes. Nulo:
    la configuración de la aplicación (solo para exportar)."""
    valores = {v: os.environ[v] for v in _SQL + _MONGO if os.environ.get(v)}
    if not valores and not para_importar:
        return None
    exigidas = _SQL if sin_documentos else _SQL + _MONGO
    if faltan := [v for v in exigidas if v not in valores]:
        raise ErrorDatos(f"Faltan variables: {', '.join(faltan)}")
    return valores


def motores_desde(entorno: Mapping[str, str] | None) -> dict[str, Engine]:
    """Las cadenas van por entorno, no por argumentos."""
    if entorno is None:
        ajustes = get_settings()
        return {
            "cooperativa": _motor_odbc(ajustes.odbc_connection_string("cooperativa")),
            "seguridad": _motor_odbc(ajustes.odbc_connection_string("seguridad")),
        }
    return {
        base: _motor_odbc(entorno[variable])
        for base, variable in zip(BASES, _SQL, strict=True)
    }


def coleccion_desde(
    entorno: Mapping[str, str] | None,
    confirmar: tuple[str | None, str | None] | None = None,
) -> Any | None:
    """`confirmar`: (servidor, base), obligatorio para importar, y base desechable."""
    if entorno is None:
        ajustes = get_settings()
        uri, base = ajustes.mongo_uri.get_secret_value(), ajustes.mongo_db
    else:
        uri, base = (entorno.get(v, "") for v in _MONGO)
    if not uri or not base:
        return None
    if confirmar is not None:
        servidor = urlsplit(uri).netloc.rpartition("@")[2]
        if confirmar != (servidor, base):
            raise ErrorDatos(
                "Confirme --confirmar-servidor-mongo y --confirmar-mongo del destino."
            )
        if not base.lower().endswith(SUFIJO):
            raise ErrorDatos(
                f"Negado: la base de documentos debe terminar en {SUFIJO}."
            )
    from pymongo import MongoClient

    return MongoClient(uri, serverSelectionTimeoutMS=5000, tz_aware=True)[base][
        COLECCION
    ]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Datos de una sola entidad")
    sub = parser.add_subparsers(dest="comando", required=True)
    exp = sub.add_parser("exportar")
    exp.add_argument("--entidad", type=int, required=True)
    exp.add_argument("--archivo", type=Path, required=True)
    exp.add_argument("--sin-documentos", action="store_true")
    imp = sub.add_parser("importar")
    imp.add_argument("--archivo", type=Path, required=True)
    imp.add_argument("--entidad", type=int, required=True)
    for base in BASES:
        imp.add_argument(
            f"--confirmar-servidor-{base}",
            required=True,
            help="Valor de SERVERPROPERTY('ServerName') del destino.",
        )
        imp.add_argument(f"--confirmar-base-{base}", required=True)
    imp.add_argument("--confirmar-servidor-mongo")
    imp.add_argument("--confirmar-mongo")
    imp.add_argument("--sin-documentos", action="store_true")
    imp.add_argument(
        "--reemplazar",
        action="store_true",
        help="Borra antes los datos de la entidad.",
    )
    return parser


def describir(exc: BaseException) -> str:
    """Sin valores de filas: el texto del motor puede llevarlos."""
    if isinstance(exc, ErrorDatos):
        causa = exc.__cause__
        return f"{exc}" + (f" ({describir(causa)})" if causa else "")
    return f"{type(exc).__name__}: {resumir(str(getattr(exc, 'orig', exc)))}"


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    importando = args.comando == "importar"
    try:
        entorno = leer_entorno(importando, args.sin_documentos)
        motores = motores_desde(entorno)
        confirmar_mongo = (
            (args.confirmar_servidor_mongo, args.confirmar_mongo)
            if importando
            else None
        )
        coleccion = (
            None if args.sin_documentos else coleccion_desde(entorno, confirmar_mongo)
        )
        if importando:
            resumen = importar(
                MotorSql(),
                motores,
                args.archivo,
                coleccion,
                id_entidad=args.entidad,
                confirmar={
                    "cooperativa": (
                        args.confirmar_servidor_cooperativa,
                        args.confirmar_base_cooperativa,
                    ),
                    "seguridad": (
                        args.confirmar_servidor_seguridad,
                        args.confirmar_base_seguridad,
                    ),
                },
                reemplazar=args.reemplazar,
                sin_documentos=args.sin_documentos,
            )
        else:
            if coleccion is None and not args.sin_documentos:
                raise ErrorDatos("Sin MongoDB configurado: use --sin-documentos.")
            resumen = exportar(
                MotorSql(), motores, args.archivo, args.entidad, coleccion
            )
    except Exception as exc:  # noqa: BLE001 - nada del motor sale sin resumir
        print(f"Error: {describir(exc)}", file=sys.stderr)
        return 2
    avisos = resumen.pop("avisos")
    print(", ".join(f"{k}: {v}" for k, v in resumen.items()))
    for aviso in avisos:
        print(aviso)
    return 0


if __name__ == "__main__":
    sys.exit(main())
