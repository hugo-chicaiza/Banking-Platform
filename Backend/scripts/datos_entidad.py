"""Exporta y restaura los datos de una sola entidad (AIS-I07.4): tablas y documentos.

Desde Backend:
    python -m scripts.datos_entidad exportar --entidad N --archivo <fuera del repo>
    python -m scripts.datos_entidad importar --archivo <ruta> \
        --confirmar-base-cooperativa <base> --confirmar-base-seguridad <base>

Exporta las tablas del grupo `Propia` (propiedad extendida `multientidad`) de las dos
bases y los documentos de la entidad. Reglas de la restauración:

- Destino explícito: `DATOS_ENTIDAD_{COOPERATIVA,SEGURIDAD}_ODBC` y, para documentos,
  `DATOS_ENTIDAD_MONGO_URI` y `DATOS_ENTIDAD_MONGO_DB`. Los nombres de las bases se
  escriben en la orden. Nunca toma la configuración de la aplicación.
- La entidad debe existir en el registro del destino y estar sin datos. Solo en una base
  `*_desechable` marcada, y con `--reemplazar`, se borran antes los datos de ESA entidad.
- Una transacción por base; se confirman solo cuando las dos están verificadas. Los
  documentos solo se insertan, nunca se sobrescriben.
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
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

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
)
from sqlalchemy.pool import NullPool

from app.core.config.settings import get_settings
from app.core.documentos.almacen import COLECCION
from scripts.ensayo_multientidad import resumir
from scripts.probar_fuga import es_desechable
from scripts.verificar_multientidad import EXENTAS, GRUPOS

BASES = ("cooperativa", "seguridad")
PROPIA = "Propia"
REGISTRO = "Registro de entidades"
ENT = "IdEntidad"
FORMATO = 2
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
_NOMBRE_BASE = text("SELECT DB_NAME()")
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

    def base(self, conn: Connection) -> tuple[str, bool]:
        """Nombre de la base y si está marcada como desechable."""
        nombre = str(conn.execute(_NOMBRE_BASE).scalar_one())
        return nombre, es_desechable(nombre, conn.execute(_MARCA).scalar())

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


def exportar_base(motor: MotorSql, conn: Connection, id_entidad: int) -> DatosBase:
    cat = motor.leer_catalogo(conn)
    propias = cat.propias()
    motor.fijar_entidad(conn, id_entidad)
    filas = {_n(t): leer_filas(conn, t, cat.columnas[t], id_entidad) for t in propias}
    meta = {
        "tablas": {
            _n(t): {
                "columnas": [asdict(c) for c in cat.columnas[t]],
                "huella": huella(filas[_n(t)], cat.columnas[t]),
            }
            for t in propias
        },
        "comunes": _huellas_comunes(conn, cat, propias),
        "secuencias": {_n(s): list(v) for s, v in cat.secuencias.items()},
        "no_exportadas": sorted(
            _n(t) for t, g in cat.grupos.items() if g not in (PROPIA, None)
        ),
    }
    return DatosBase(meta, filas)


def _comprobar_archivo(
    cat: Catalogo, propias: Sequence[Tabla], datos: DatosBase, id_entidad: int
) -> None:
    tablas = datos.meta["tablas"]
    if distintas := _diferencias(
        {_n(t): [asdict(c) for c in cat.columnas[t]] for t in propias},
        {nombre: v["columnas"] for nombre, v in tablas.items()},
    ):
        raise ErrorDatos(f"El esquema no coincide: {', '.join(distintas[:10])}")
    for t in propias:
        columnas, filas = cat.columnas[t], datos.filas[_n(t)]
        posicion = [c.nombre for c in columnas].index(ENT)
        if any(f[posicion] != id_entidad for f in filas):
            raise ErrorDatos(f"Filas de otra entidad en el archivo: {_n(t)}")
        if huella(filas, columnas) != tablas[_n(t)]["huella"]:
            raise ErrorDatos(f"Archivo alterado o dañado: {_n(t)}")


def importar_base(
    motor: MotorSql,
    conn: Connection,
    datos: DatosBase,
    id_entidad: int,
    *,
    otras: Sequence[int],
    confirmar: str,
    reemplazar: bool,
) -> int:
    """Restaura dentro de la transacción de `conn`; quien llama confirma o revierte."""
    nombre, desechable = motor.base(conn)
    if confirmar != nombre:
        raise ErrorDatos("El nombre confirmado no es el de la base conectada.")
    if reemplazar and not desechable:
        raise ErrorDatos(f"Negado: {nombre} no está marcada como base desechable.")

    cat = motor.leer_catalogo(conn)
    propias = cat.propias()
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
    _comprobar_archivo(cat, propias, datos, id_entidad)
    if distintas := _diferencias(
        datos.meta["comunes"], _huellas_comunes(conn, cat, propias)
    ):
        raise ErrorDatos(f"Catálogos comunes distintos: {', '.join(distintas[:10])}")

    # El registro no se exporta: la fila de la entidad tiene que existir en el destino
    if any(
        fk.padre == _TABLA_ENTIDAD and fk.hija in propias and datos.filas[_n(fk.hija)]
        for fk in cat.foraneas
    ) and id_entidad not in motor.entidades(conn):
        raise ErrorDatos(f"Falta la entidad en {_n(_TABLA_ENTIDAD)} de {nombre}.")

    antes = {}
    for otra in otras:
        motor.fijar_entidad(conn, otra)
        antes[otra] = huellas_entidad(conn, cat, propias, otra)

    motor.fijar_entidad(conn, id_entidad)
    orden, suspender = ordenar_tablas(propias, cat.foraneas)
    modelos = {t: tabla_core(t, cat.columnas[t]) for t in propias}
    con_datos = [t for t in propias if leer_filas(conn, t, cat.columnas[t], id_entidad)]
    if con_datos and not reemplazar:
        nombres = ", ".join(_n(t) for t in con_datos[:10])
        raise ErrorDatos(f"Negado: la entidad ya tiene datos en {nombres}")

    apagados = [(t, d) for t in propias for d in cat.disparadores.get(t, ())]
    for tabla, disparador in apagados:
        motor.disparador(conn, tabla, disparador, False)
    for fk in suspender:
        motor.foranea(conn, fk, "quitar")

    if reemplazar:
        for tabla in reversed(orden):
            t = modelos[tabla]
            conn.execute(delete(t).where(t.c[ENT] == id_entidad))

    total = 0
    for tabla in orden:
        columnas, filas = cat.columnas[tabla], datos.filas[_n(tabla)]
        for inicio in range(0, len(filas), LOTE):
            conn.execute(
                insert(modelos[tabla]),
                [
                    {
                        c.nombre: deserializar(v, c)
                        for c, v in zip(columnas, fila, strict=True)
                    }
                    for fila in filas[inicio : inicio + LOTE]
                ],
            )
        total += len(filas)

    for fk in suspender:
        motor.foranea(conn, fk, "activar" if fk.no_confiable else "validar")
    for tabla, disparador in apagados:
        motor.disparador(conn, tabla, disparador, True)

    for secuencia, (actual, incremento) in cat.secuencias.items():
        origen = datos.meta["secuencias"].get(_n(secuencia))
        # Solo hacia adelante
        if origen and incremento > 0 and origen[0] > actual:
            motor.avanzar_secuencia(conn, secuencia, origen[0] + incremento)

    if distintas := _diferencias(
        {n: v["huella"] for n, v in datos.meta["tablas"].items()},
        huellas_entidad(conn, cat, propias, id_entidad),
    ):
        raise ErrorDatos(f"Conciliación fallida: {', '.join(distintas[:10])}")
    for otra in otras:
        motor.fijar_entidad(conn, otra)
        if distintas := _diferencias(
            antes[otra], huellas_entidad(conn, cat, propias, otra)
        ):
            raise ErrorDatos(
                f"Cambiaron datos de otra entidad: {', '.join(distintas[:10])}"
            )
    return total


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
) -> dict[str, int]:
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
            bases[base] = exportar_base(motor, conn, id_entidad)
            conn.rollback()
    documentos = (
        None if coleccion is None else exportar_documentos(coleccion, id_entidad)
    )
    escribir_paquete(destino, id_entidad, identidad or {}, bases, documentos)
    resumen = {
        b: sum(len(f) for f in datos.filas.values()) for b, datos in bases.items()
    }
    resumen["documentos"] = len(documentos or ())
    return resumen


def importar(
    motor: MotorSql,
    motores: Mapping[str, Engine],
    archivo: Path,
    coleccion: Any | None,
    *,
    confirmar: Mapping[str, str],
    reemplazar: bool = False,
    sin_documentos: bool = False,
) -> dict[str, int]:
    manifiesto, bases, documentos = leer_paquete(archivo.resolve())
    id_entidad = int(manifiesto["id_entidad"])
    if sin_documentos:
        documentos = None
    elif documentos is None:
        raise ErrorDatos("El archivo no trae documentos: use --sin-documentos.")
    elif coleccion is None:
        raise ErrorDatos("Falta el destino de documentos (o use --sin-documentos).")

    resumen: dict[str, int] = {}
    insertados: list[Any] = []
    confirmadas: list[str] = []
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
                resumen[base] = importar_base(
                    motor,
                    conexiones[base],
                    bases[base],
                    id_entidad,
                    otras=otras,
                    confirmar=confirmar[base],
                    reemplazar=reemplazar,
                )
            if coleccion is not None and documentos is not None:
                insertar_documentos(coleccion, documentos, id_entidad, insertados)
            resumen["documentos"] = len(documentos or ())
            for base in BASES:
                conexiones[base].commit()
                confirmadas.append(base)
        except BaseException as exc:
            for conn in conexiones.values():
                conn.rollback()
            if confirmadas:
                # Los documentos se conservan: la base ya confirmada apunta a ellos
                raise ErrorDatos(
                    f"Restauración parcial, solo quedó confirmada: {confirmadas[0]}"
                ) from exc
            if coleccion is not None:
                for clave in insertados:
                    coleccion.delete_one({"_id": clave})
            raise
    return resumen


@contextmanager
def _conexiones(motores: Mapping[str, Engine]) -> Iterator[dict[str, Connection]]:
    with motores["cooperativa"].connect() as c, motores["seguridad"].connect() as s:
        yield {"cooperativa": c, "seguridad": s}


# --- Línea de órdenes ------------------------------------------------------------------


def _motor_odbc(odbc: str) -> Engine:
    url = URL.create("mssql+pyodbc", query={"odbc_connect": odbc})
    return create_engine(url, poolclass=NullPool, hide_parameters=True)


def motores_desde_entorno(para_importar: bool) -> dict[str, Engine]:
    """Las cadenas van por entorno, no por argumentos. Para importar son obligatorias."""
    motores = {}
    for base in BASES:
        variable = f"DATOS_ENTIDAD_{base.upper()}_ODBC"
        odbc = os.environ.get(variable)
        if not odbc:
            if para_importar:
                raise ErrorDatos(f"Falta la variable {variable}.")
            odbc = get_settings().odbc_connection_string(
                "cooperativa" if base == "cooperativa" else "seguridad"
            )
        motores[base] = _motor_odbc(odbc)
    return motores


def coleccion_desde_entorno(confirmar: str | None, para_importar: bool) -> Any | None:
    uri = os.environ.get("DATOS_ENTIDAD_MONGO_URI", "")
    base = os.environ.get("DATOS_ENTIDAD_MONGO_DB", "")
    if not para_importar and not uri:
        ajustes = get_settings()
        uri, base = ajustes.mongo_uri.get_secret_value(), ajustes.mongo_db
    if not uri or not base:
        return None
    if para_importar and confirmar != base:
        raise ErrorDatos("Confirme la base de documentos con --confirmar-mongo.")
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
    imp.add_argument("--confirmar-base-cooperativa", required=True)
    imp.add_argument("--confirmar-base-seguridad", required=True)
    imp.add_argument("--confirmar-mongo")
    imp.add_argument("--sin-documentos", action="store_true")
    imp.add_argument(
        "--reemplazar",
        action="store_true",
        help="Borra antes los datos de la entidad. Solo en base desechable marcada.",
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
        motores = motores_desde_entorno(importando)
        coleccion = (
            None
            if args.sin_documentos
            else coleccion_desde_entorno(
                getattr(args, "confirmar_mongo", None), importando
            )
        )
        if importando:
            resumen = importar(
                MotorSql(),
                motores,
                args.archivo,
                coleccion,
                confirmar={
                    "cooperativa": args.confirmar_base_cooperativa,
                    "seguridad": args.confirmar_base_seguridad,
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
    print(", ".join(f"{k}: {v}" for k, v in resumen.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
