"""Multientidad, fase 3: genera el SQL de subida y de reversión leyendo el catálogo. Solo lee.

Desde Backend: python -m scripts.multientidad_fase3 --salida <carpeta fuera de migrations>

La clasificación es la propiedad extendida `multientidad` de la fase 1. En las tablas Propia:
PK, claves únicas e índices únicos incluyen IdEntidad (al final en la PK, para no perder la
búsqueda por Id; al principio en el resto) y las FK Propia->Propia pasan a ser compuestas. Se
conservan nombres, acciones, filtros, INCLUDE, orden, opciones y estado de confianza. También
ajusta los módulos que numeran o encadenan la bitácora. Se genera y se aplica en la misma
ventana: el SQL refleja el catálogo del momento. Se aplica a mano, como las migraciones de la
fase 1 (scripts/sql/multientidad/confirmar_base.sql), y después de la fase 2.
"""

import argparse
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from sqlalchemy import Connection, text

from app.core.database.db import get_engine
from scripts.verificar_multientidad import EXENTAS, GRUPOS

ENT = "IdEntidad"
Tabla = tuple[str, str]


@dataclass(frozen=True)
class Clave:
    """PK, restricción única o índice único."""

    esquema: str
    tabla: str
    nombre: str
    columnas: tuple[tuple[str, bool], ...]  # (columna, descendente)
    incluidas: tuple[str, ...] = ()
    pk: bool = False
    restriccion: bool = False
    agrupado: bool = False
    filtro: str | None = None
    opciones: tuple[str, ...] = ()
    deshabilitada: bool = False

    @property
    def de(self) -> Tabla:
        return self.esquema, self.tabla

    @property
    def nombres(self) -> tuple[str, ...]:
        return tuple(c for c, _ in self.columnas)


@dataclass(frozen=True)
class Foranea:
    esquema: str
    tabla: str
    nombre: str
    columnas: tuple[str, ...]
    ref: Tabla
    ref_columnas: tuple[str, ...]
    al_borrar: str = "NO_ACTION"
    al_actualizar: str = "NO_ACTION"
    deshabilitada: bool = False
    no_confiable: bool = False
    no_replicacion: bool = False

    @property
    def de(self) -> Tabla:
        return self.esquema, self.tabla

    @property
    def por_entidad(self) -> bool:
        return (ENT, ENT) in zip(self.columnas, self.ref_columnas, strict=True)


@dataclass
class Catalogo:
    base: str
    grupos: dict[Tabla, str | None]
    claves: list[Clave] = field(default_factory=list)
    foraneas: list[Foranea] = field(default_factory=list)
    modulos: dict[str, str] = field(default_factory=dict)
    no_soportado: list[str] = field(default_factory=list)

    def propia(self, tabla: Tabla) -> bool:
        return self.grupos.get(tabla) == "Propia"

    def sin_grupo(self) -> list[str]:
        return [
            f"{t[0]}.{t[1]}"
            for t, grupo in self.grupos.items()
            if grupo not in GRUPOS and t not in EXENTAS
        ]

    def es_apoyo(self, k: Clave) -> bool:
        """Clave simple que solo existe para una FK de una tabla que no es Propia."""
        return k.nombre.endswith("_Global") and any(
            f.ref == k.de
            and not self.propia(f.de)
            and set(f.ref_columnas) == set(k.nombres)
            for f in self.foraneas
        )


# --- Lectura del catálogo -------------------------------------------------------------

_TABLAS = """
SELECT s.name AS esquema, t.name AS tabla, CONVERT(nvarchar(40), p.value) AS grupo
FROM sys.tables AS t
JOIN sys.schemas AS s ON s.schema_id = t.schema_id
LEFT JOIN sys.extended_properties AS p
    ON p.class = 1 AND p.major_id = t.object_id AND p.minor_id = 0 AND p.name = N'multientidad'
WHERE t.is_ms_shipped = 0"""

_CLAVES = """
SELECT s.name AS esquema, t.name AS tabla, i.name AS nombre, i.type AS tipo,
       i.is_primary_key AS pk, i.is_unique_constraint AS unica, i.filter_definition AS filtro,
       i.fill_factor AS relleno, i.is_padded AS acolchado, i.ignore_dup_key AS ignora,
       i.is_disabled AS deshabilitada, c.name AS columna, ic.is_descending_key AS descendente,
       ic.is_included_column AS incluida
FROM sys.indexes AS i
JOIN sys.tables AS t ON t.object_id = i.object_id
JOIN sys.schemas AS s ON s.schema_id = t.schema_id
JOIN sys.index_columns AS ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
JOIN sys.columns AS c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
WHERE t.is_ms_shipped = 0 AND i.is_unique = 1 AND i.type IN (1, 2)
ORDER BY s.name, t.name, i.name, ic.is_included_column, ic.key_ordinal, ic.index_column_id"""

_FORANEAS = """
SELECT s.name AS esquema, t.name AS tabla, f.name AS nombre, rs.name AS ref_esquema,
       rt.name AS ref_tabla, f.delete_referential_action_desc AS al_borrar,
       f.update_referential_action_desc AS al_actualizar, f.is_disabled AS deshabilitada,
       f.is_not_trusted AS no_confiable, f.is_not_for_replication AS no_replicacion,
       c.name AS columna, rc.name AS ref_columna
FROM sys.foreign_keys AS f
JOIN sys.foreign_key_columns AS fc ON fc.constraint_object_id = f.object_id
JOIN sys.tables AS t ON t.object_id = f.parent_object_id
JOIN sys.schemas AS s ON s.schema_id = t.schema_id
JOIN sys.tables AS rt ON rt.object_id = f.referenced_object_id
JOIN sys.schemas AS rs ON rs.schema_id = rt.schema_id
JOIN sys.columns AS c ON c.object_id = fc.parent_object_id AND c.column_id = fc.parent_column_id
JOIN sys.columns AS rc
    ON rc.object_id = fc.referenced_object_id AND rc.column_id = fc.referenced_column_id
ORDER BY s.name, t.name, f.name, fc.constraint_column_id"""

# Lo que se perdería o impediría rehacer una clave: se informa y no se genera nada
_NO_SOPORTADO = """
SELECT CONCAT(OBJECT_SCHEMA_NAME(t.object_id), '.', t.name, ': ', x.motivo) AS motivo
FROM sys.tables AS t
JOIN sys.extended_properties AS p
    ON p.class = 1 AND p.major_id = t.object_id AND p.minor_id = 0
   AND p.name = N'multientidad' AND CONVERT(nvarchar(40), p.value) = N'Propia'
CROSS APPLY (
    SELECT N'tabla temporal o en memoria' WHERE t.temporal_type <> 0 OR t.is_memory_optimized = 1
    UNION ALL SELECT N'índice XML, espacial o columnstore' WHERE EXISTS (
        SELECT 1 FROM sys.indexes AS i WHERE i.object_id = t.object_id AND i.type > 2)
    UNION ALL SELECT N'partición, filegroup o compresión' WHERE EXISTS (
        SELECT 1 FROM sys.indexes AS i JOIN sys.data_spaces AS d ON d.data_space_id = i.data_space_id
        WHERE i.object_id = t.object_id AND (d.type <> 'FG' OR d.is_default = 0))
        OR EXISTS (SELECT 1 FROM sys.partitions AS r
                   WHERE r.object_id = t.object_id AND r.data_compression <> 0)
    UNION ALL SELECT N'índice de texto completo' WHERE EXISTS (
        SELECT 1 FROM sys.fulltext_indexes AS f WHERE f.object_id = t.object_id)
    UNION ALL SELECT N'seguimiento de cambios' WHERE EXISTS (
        SELECT 1 FROM sys.change_tracking_tables AS c WHERE c.object_id = t.object_id)
    UNION ALL SELECT N'propiedad extendida en un índice o restricción' WHERE EXISTS (
        SELECT 1 FROM sys.extended_properties AS e
        WHERE (e.class = 7 AND e.major_id = t.object_id)
           OR (e.class = 1 AND e.major_id IN (
               SELECT o.object_id FROM sys.objects AS o
               WHERE o.parent_object_id = t.object_id AND o.type IN ('PK', 'UQ', 'F'))))
) AS x (motivo)"""

_MODULOS = """
SELECT CONCAT(OBJECT_SCHEMA_NAME(object_id), '.', OBJECT_NAME(object_id)) AS nombre, definition
FROM sys.sql_modules"""


def _agrupar(filas: Iterable) -> Iterable[list]:
    grupos: dict[tuple, list] = {}
    for f in filas:
        grupos.setdefault((f["esquema"], f["tabla"], f["nombre"]), []).append(f)
    return grupos.values()


def leer(conn: Connection, base: str) -> Catalogo:
    def filas(sql: str):
        return conn.execute(text(sql)).mappings().all()

    cat = Catalogo(
        base, {(f["esquema"], f["tabla"]): f["grupo"] for f in filas(_TABLAS)}
    )
    for g in _agrupar(filas(_CLAVES)):
        f = g[0]
        opciones = []
        if f["relleno"]:
            opciones.append(f"FILLFACTOR = {int(f['relleno'])}")
        if f["acolchado"]:
            opciones.append("PAD_INDEX = ON")
        if f["ignora"]:
            opciones.append("IGNORE_DUP_KEY = ON")
        cat.claves.append(
            Clave(
                f["esquema"],
                f["tabla"],
                f["nombre"],
                tuple(
                    (c["columna"], bool(c["descendente"]))
                    for c in g
                    if not c["incluida"]
                ),
                tuple(c["columna"] for c in g if c["incluida"]),
                pk=bool(f["pk"]),
                restriccion=bool(f["pk"] or f["unica"]),
                agrupado=f["tipo"] == 1,
                filtro=f["filtro"],
                opciones=tuple(opciones),
                deshabilitada=bool(f["deshabilitada"]),
            )
        )
    for g in _agrupar(filas(_FORANEAS)):
        f = g[0]
        cat.foraneas.append(
            Foranea(
                f["esquema"],
                f["tabla"],
                f["nombre"],
                tuple(c["columna"] for c in g),
                (f["ref_esquema"], f["ref_tabla"]),
                tuple(c["ref_columna"] for c in g),
                f["al_borrar"],
                f["al_actualizar"],
                bool(f["deshabilitada"]),
                bool(f["no_confiable"]),
                bool(f["no_replicacion"]),
            )
        )
    cat.modulos = {f["nombre"]: f["definition"] for f in filas(_MODULOS)}
    cat.no_soportado = [f["motivo"] for f in filas(_NO_SOPORTADO)]
    return cat


# --- Comprobación ---------------------------------------------------------------------


def revisar_claves(cat: Catalogo) -> tuple[list[str], list[str]]:
    """(fallos, avisos). Falla: tabla sin clasificar, o clave única o FK Propia sin IdEntidad."""
    fallos = [f"{t}: sin grupo multientidad válido" for t in cat.sin_grupo()]
    avisos = []
    for k in cat.claves:
        if cat.propia(k.de) and ENT not in k.nombres:
            nombre = f"{k.esquema}.{k.tabla}.{k.nombre}"
            if cat.es_apoyo(k):
                avisos.append(f"{nombre}: clave de apoyo sin IdEntidad")
            else:
                fallos.append(f"{nombre}: clave única sin IdEntidad")
    for f in cat.foraneas:
        nombre = f"{f.esquema}.{f.tabla}.{f.nombre} -> {f.ref[0]}.{f.ref[1]}"
        if cat.propia(f.de) and cat.propia(f.ref):
            if not f.por_entidad:
                fallos.append(f"{nombre}: FK sin IdEntidad")
        elif "Decidir" in (cat.grupos.get(f.de), cat.grupos.get(f.ref)):
            avisos.append(f"{nombre}: toca una tabla sin decidir")
        elif cat.propia(f.ref):
            avisos.append(f"{nombre}: tabla no propia que apunta a una propia")
    return fallos, avisos


# --- Transformación -------------------------------------------------------------------


def _con_entidad(k: Clave) -> Clave:
    entidad = ((ENT, False),)
    return replace(
        k,
        columnas=k.columnas + entidad if k.pk else entidad + k.columnas,
        incluidas=tuple(c for c in k.incluidas if c != ENT),
    )


def _clave_nueva(tabla: Tabla, columnas: tuple[str, ...], sufijo: str) -> Clave:
    nombre = "_".join(("UQ", tabla[1], *columnas))[: 128 - len(sufijo)] + sufijo
    return Clave(*tabla, nombre, tuple((c, False) for c in columnas), restriccion=True)


def transformar(cat: Catalogo) -> tuple[list[Clave], list[Foranea]]:
    claves = [
        _con_entidad(k)
        if cat.propia(k.de) and ENT not in k.nombres and not cat.es_apoyo(k)
        else k
        for k in cat.claves
    ]

    def falta(tabla: Tabla, sirve) -> bool:
        return not any(
            k.de == tabla and not k.filtro and not k.deshabilitada and sirve(k)
            for k in claves
        )

    foraneas = []
    for f in cat.foraneas:
        if cat.propia(f.ref) and not cat.propia(f.de):
            # La tabla hija no lleva entidad: el padre conserva una clave simple aparte
            if falta(f.ref, lambda k, c=set(f.ref_columnas): set(k.nombres) == c):
                claves.append(_clave_nueva(f.ref, f.ref_columnas, "_Global"))
        elif cat.propia(f.ref) and not f.por_entidad:
            if {f.al_borrar, f.al_actualizar} & {"SET_NULL", "SET_DEFAULT"}:
                raise ValueError(
                    f"{f.nombre}: SET NULL o SET DEFAULT no admite una FK con IdEntidad"
                )
            f = replace(
                f,
                columnas=(ENT, *f.columnas),
                ref_columnas=(ENT, *f.ref_columnas),
            )
            if falta(f.ref, lambda k, c=f.ref_columnas: k.nombres == c):
                columnas = f.ref_columnas[1:]
                claves.append(_clave_nueva(f.ref, (ENT, *columnas), ""))
        foraneas.append(f)

    nombres = [(k.esquema, k.tabla, k.nombre) for k in claves]
    if len(nombres) != len(set(nombres)):
        raise ValueError("Dos claves quedarían con el mismo nombre")
    return claves, foraneas


# --- Módulos --------------------------------------------------------------------------

_ENTIDAD_OBLIGATORIA = (
    "DECLARE @IdEntidad smallint = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'));\n"
    "IF @IdEntidad IS NULL THROW 57997, N'Falta la entidad en la sesion.', 1;"
)
_BITACORA = (
    "FROM (SELECT IdEntidad, Secuencia, Hash FROM Auditoria.Auditoria\n"
    "      UNION ALL SELECT IdEntidad, Secuencia, Hash FROM Auditoria.AuditoriaArchivo) AS b\n"
    "   WHERE IdEntidad = @IdEntidad AND Secuencia IS NOT NULL"
)

# base -> módulo -> (marca de "ya aplicado", [(ancla, reemplazo, apariciones exactas)])
PARCHES: dict[str, dict[str, tuple[str, list[tuple[str, str, int]]]]] = {
    "cooperativa": {
        "Contabilidad.usp_GenerarNumeroAsiento": (
            "@IdEntidad",
            [
                (
                    r"SET NOCOUNT ON;",
                    f"SET NOCOUNT ON;\n{_ENTIDAD_OBLIGATORIA}",
                    1,
                ),
                (
                    r"WHERE IdAgencia = @IdAgencia\)",
                    "WHERE IdAgencia = @IdAgencia AND IdEntidad = @IdEntidad)",
                    1,
                ),
                (
                    r"WHERE NumeroAsiento LIKE",
                    "WHERE IdEntidad = @IdEntidad AND NumeroAsiento LIKE",
                    1,
                ),
            ],
        )
    },
    "seguridad": {
        "Auditoria.usp_RegistrarEvento": (
            "@IdEntidad",
            [
                (
                    r"SET NOCOUNT ON; SET XACT_ABORT ON;",
                    (
                        f"SET NOCOUNT ON; SET XACT_ABORT ON;\n{_ENTIDAD_OBLIGATORIA}\n"
                        "DECLARE @recurso nvarchar(255) = CONCAT(N'Auditoria.Cadena', "
                        "CASE WHEN @IdEntidad <> 1 THEN CONCAT(N':', @IdEntidad) END);"
                    ),
                    1,
                ),
                (r"@Resource = N'Auditoria\.Cadena'", "@Resource = @recurso", 1),
                (
                    r"FROM Auditoria\.vw_Bitacora\s+WHERE Secuencia IS NOT NULL",
                    _BITACORA,
                    1,
                ),
                (
                    r"INSERT Auditoria\.Auditoria\(",
                    "INSERT Auditoria.Auditoria(IdEntidad, ",
                    1,
                ),
                (r"VALUES \(@UsuarioID,", "VALUES (@IdEntidad, @UsuarioID,", 1),
            ],
        ),
        "Auditoria.trg_Auditoria_SoloInsercion": (
            "SELECT IdEntidad",
            [(r"SELECT AuditoriaID,", "SELECT IdEntidad, AuditoriaID,", 2)],
        ),
        "Auditoria.trg_ED_E008_Inmutable": (
            "SELECT IdEntidad",
            [(r"SELECT IdEvento,", "SELECT IdEntidad, IdEvento,", 2)],
        ),
    },
}


def parchear(cat: Catalogo) -> dict[str, tuple[str, str]]:
    """{módulo: (definición nueva, definición actual)}, ambas como CREATE OR ALTER."""
    cambios = {}
    for nombre, (marca, reemplazos) in PARCHES[cat.base].items():
        if nombre not in cat.modulos:
            raise ValueError(f"{nombre}: no existe en el catálogo")
        actual, veces = re.subn(
            r"\bCREATE(\s+OR\s+ALTER)?(?=\s+(PROC|PROCEDURE|TRIGGER)\b)",
            "CREATE OR ALTER",
            cat.modulos[nombre],
            count=1,
            flags=re.IGNORECASE,
        )
        if marca in actual:
            continue
        nuevo = actual
        for ancla, reemplazo, esperado in reemplazos:
            nuevo, n = re.subn(ancla, lambda _, r=reemplazo: r, nuevo)
            veces = min(veces, int(n == esperado))
        if not veces:
            raise ValueError(f"{nombre}: la definición cambió, revise sus anclas")
        cambios[nombre] = (nuevo, actual)
    return cambios


# --- SQL ------------------------------------------------------------------------------


def _q(nombre: str) -> str:
    return "[" + nombre.replace("]", "]]") + "]"


def _t(tabla: Tabla) -> str:
    return f"{_q(tabla[0])}.{_q(tabla[1])}"


def _cols(columnas: Iterable[str]) -> str:
    return ", ".join(_q(c) for c in columnas)


def _ejecutar(sql: str) -> str:
    return "EXEC sys.sp_executesql N'" + sql.replace("'", "''") + "';"


def _crear_clave(k: Clave) -> list[str]:
    columnas = ", ".join(_q(c) + (" DESC" if d else "") for c, d in k.columnas)
    tipo = "CLUSTERED" if k.agrupado else "NONCLUSTERED"
    if k.restriccion:
        clase = "PRIMARY KEY" if k.pk else "UNIQUE"
        sql = f"ALTER TABLE {_t(k.de)} ADD CONSTRAINT {_q(k.nombre)} {clase} {tipo} ({columnas})"
    else:
        sql = f"CREATE UNIQUE {tipo} INDEX {_q(k.nombre)} ON {_t(k.de)} ({columnas})"
        if k.incluidas:
            sql += f" INCLUDE ({_cols(k.incluidas)})"
        if k.filtro:
            sql += f" WHERE {k.filtro}"
    if k.opciones:
        sql += f" WITH ({', '.join(k.opciones)})"
    salida = [sql]
    if k.deshabilitada:
        salida.append(f"ALTER INDEX {_q(k.nombre)} ON {_t(k.de)} DISABLE")
    return salida


def _borrar_clave(k: Clave) -> str:
    if k.restriccion:
        return f"ALTER TABLE {_t(k.de)} DROP CONSTRAINT {_q(k.nombre)}"
    return f"DROP INDEX {_q(k.nombre)} ON {_t(k.de)}"


def _crear_foranea(f: Foranea) -> list[str]:
    confianza = "NOCHECK" if f.no_confiable or f.deshabilitada else "CHECK"
    sql = (
        f"ALTER TABLE {_t(f.de)} WITH {confianza} ADD CONSTRAINT {_q(f.nombre)} "
        f"FOREIGN KEY ({_cols(f.columnas)}) REFERENCES {_t(f.ref)} ({_cols(f.ref_columnas)})"
    )
    for evento, accion in (("DELETE", f.al_borrar), ("UPDATE", f.al_actualizar)):
        if accion != "NO_ACTION":
            sql += f" ON {evento} {accion.replace('_', ' ')}"
    if f.no_replicacion:
        sql += " NOT FOR REPLICATION"
    estado = "NOCHECK" if f.deshabilitada else "CHECK"
    return [sql, f"ALTER TABLE {_t(f.de)} {estado} CONSTRAINT {_q(f.nombre)}"]


def _cambios(
    antes: tuple[list[Clave], list[Foranea]], despues: tuple[list[Clave], list[Foranea]]
) -> list[str]:
    fuera = sorted(
        set(antes[0]) - set(despues[0]), key=lambda k: (k.agrupado, k.de, k.nombre)
    )
    dentro = sorted(
        set(despues[0]) - set(antes[0]),
        key=lambda k: (not k.agrupado, k.de, k.nombre),
    )
    # Una FK se rehace si cambia o si cambia cualquier clave de la tabla a la que apunta
    tocadas = {k.de for k in fuera}
    iguales = set(antes[1]) & set(despues[1])
    rehacer = {
        (f.de, f.nombre) for f in antes[1] if f not in iguales or f.ref in tocadas
    }
    sql = [
        f"ALTER TABLE {_t(f.de)} DROP CONSTRAINT {_q(f.nombre)}"
        for f in antes[1]
        if (f.de, f.nombre) in rehacer
    ]
    sql += [_borrar_clave(k) for k in fuera]
    sql += [s for k in dentro for s in _crear_clave(k)]
    sql += [
        s for f in despues[1] if (f.de, f.nombre) in rehacer for s in _crear_foranea(f)
    ]
    return sql


def _script(titulo: str, avisos: list[str], guardas: list[str], sql: list[str]) -> str:
    return "\n".join(
        [
            f"/* {titulo}",
            "   Generado por scripts/multientidad_fase3.py: no se edita ni se guarda en el repo.",
            *(f"   Aviso: {a.replace('*/', '* /')}" for a in avisos),
            "*/",
            "SET NOCOUNT ON;",
            "SET XACT_ABORT ON;",
            "SET QUOTED_IDENTIFIER ON;",
            "SET ANSI_NULLS ON;",
            "SET ANSI_PADDING ON;",
            "SET ANSI_WARNINGS ON;",
            "SET ARITHABORT ON;",
            "SET CONCAT_NULL_YIELDS_NULL ON;",
            "SET NUMERIC_ROUNDABORT OFF;",
            "SET LOCK_TIMEOUT 10000;",
            "GO",
            "IF COALESCE(CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')), N'') <> DB_NAME()",
            "    THROW 57950, N'Confirme la base destino (scripts/sql/multientidad/confirmar_base.sql).', 1;",
            *guardas,
            "BEGIN TRY",
            "BEGIN TRANSACTION;",
            *(_ejecutar(s) for s in sql),
            "COMMIT TRANSACTION;",
            "END TRY",
            "BEGIN CATCH",
            "    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;",
            "    THROW;",
            "END CATCH;",
            "",
        ]
    )


def generar(cat: Catalogo) -> tuple[str, str]:
    """(subida, reversión) a partir del estado actual."""
    if problemas := cat.sin_grupo():
        raise ValueError("No se puede generar:\n  " + "\n  ".join(problemas))
    antes = (cat.claves, cat.foraneas)
    despues = transformar(cat)
    modulos = parchear(cat)
    # Solo estorba lo no soportado si hay claves que rehacer: nada se pierde sin cambios
    if cat.no_soportado and (despues != antes or modulos):
        raise ValueError("No se puede generar:\n  " + "\n  ".join(cat.no_soportado))
    _, avisos = revisar_claves(replace(cat, claves=despues[0], foraneas=despues[1]))

    # El DEFAULT fijo en 1 indica que la fase 2 (contexto de sesión) no está aplicada. Solo
    # tablas Propia: el registro Organizacion.Entidad puede conservar el suyo
    fase2 = (
        "IF EXISTS (SELECT 1 FROM sys.default_constraints AS d JOIN sys.columns AS c\n"
        "           ON c.default_object_id = d.object_id\n"
        "           JOIN sys.extended_properties AS p ON p.class = 1 AND p.minor_id = 0\n"
        "           AND p.major_id = c.object_id AND p.name = N'multientidad'\n"
        "           WHERE c.name = N'IdEntidad' AND d.definition = N'((1))'\n"
        "           AND CONVERT(nvarchar(40), p.value) = N'Propia')\n"
        "    THROW 57996, N'Aplique antes la fase 2: hay DEFAULT de IdEntidad fijos.', 1;"
    )
    # Con datos de otra entidad las claves simples ya no valen
    una_entidad = [
        f"IF EXISTS (SELECT 1 FROM {_t(t)} WHERE IdEntidad <> 1)\n"  # nosec B608 - identificadores del catalogo entre corchetes
        f"    THROW 57998, N'Hay datos de otra entidad: no se puede revertir.', 1;"
        for t in sorted(cat.grupos)
        if cat.propia(t)
    ]
    subida = _cambios(antes, despues) + [nuevo for nuevo, _ in modulos.values()]
    bajada = _cambios(despues, antes) + [viejo for _, viejo in modulos.values()]
    return (
        _script(f"Multientidad fase 3, {cat.base}: subida", avisos, [fase2], subida),
        _script(
            f"Multientidad fase 3, {cat.base}: reversión", avisos, una_entidad, bajada
        ),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--salida", type=Path, required=True)
    destino = parser.parse_args(argv).salida.resolve()
    if destino.is_relative_to(Path(__file__).resolve().parents[1] / "migrations"):
        parser.error("la salida no puede quedar en migrations/")
    # Carpeta nueva: repetir tras aplicar pisaría la reversión con una vacía
    try:
        destino.mkdir(parents=True)
    except FileExistsError:
        parser.error("la carpeta de salida ya existe: use una nueva")
    for base in ("cooperativa", "seguridad"):
        with get_engine(base).connect() as conn:
            subida, bajada = generar(leer(conn, base))
        for nombre, sql in (("up", subida), ("down", bajada)):
            ruta = destino / f"fase3_{base}.{nombre}.sql"
            # Con BOM (UTF-8), por los acentos de los módulos
            # y sin traducir saltos de línea: los módulos quedan como estaban
            ruta.write_text(sql, encoding="utf-8-sig", newline="")
            print(ruta)
    return 0


if __name__ == "__main__":
    sys.exit(main())
