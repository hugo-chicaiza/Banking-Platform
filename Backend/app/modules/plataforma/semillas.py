"""Semillas iniciales por entidad para CooperativaDB y SeguridadDB.

Copia desde una entidad plantilla (por defecto la 1) los catálogos y parámetros
propios, el plan de cuentas inicial, la agencia matriz y las numeraciones, sin
copiar socios, cuentas, tarjetas ni movimientos.

Lee dentro de ``en_entidad(plantilla)`` y escribe dentro de ``en_entidad(nueva)``
para respetar el aislamiento por ``SESSION_CONTEXT('IdEntidad')``. Es idempotente:
ejecutarlo más de una vez no duplica filas ni modifica otras entidades.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

from app.core.database.db import DbName, get_engine
from app.core.database.entidad import Entidad, en_entidad

logger = logging.getLogger(__name__)

PLANTILLA_POR_DEFECTO = 1
_TIPO_ROWVERSION = 189


@dataclass(frozen=True)
class TablaSemilla:
    """Definición de una tabla propia incluida en la siembra inicial."""

    esquema: str
    tabla: str
    filtro_sql: str | None = None
    sobreescrituras: tuple[tuple[str, Any], ...] = ()

    @property
    def clave(self) -> tuple[str, str]:
        return (self.esquema, self.tabla)

    @property
    def nombre_completo(self) -> str:
        return f"{self.esquema}.{self.tabla}"


# Orden explícito de dependencias deducido de Backend/migrations y del código.
TABLAS_COOPERATIVA: tuple[TablaSemilla, ...] = (
    TablaSemilla("Organizacion", "Agencia", filtro_sql="TipoAgencia = 'Matriz'"),
    TablaSemilla("Contabilidad", "CuentasContables"),
    TablaSemilla("Contabilidad", "ClaseCuentaProducto"),
    TablaSemilla("Contabilidad", "ConceptoContable"),
    TablaSemilla("Contabilidad", "Feriado"),
    TablaSemilla("Contabilidad", "FechaContable"),
    TablaSemilla("Contabilidad", "PlantillaAsiento"),
    TablaSemilla("Contabilidad", "PlantillaAsientoDetalle"),
    TablaSemilla("Contabilidad", "PlantillaBoveda"),
    TablaSemilla("Parametros", "ParametroValor"),
    TablaSemilla("Parametros", "LimiteOperacion"),
    TablaSemilla("Credito", "Configuracion"),
    TablaSemilla("Credito", "ParametroPolitica"),
    TablaSemilla("Credito", "TasaInteres"),
    TablaSemilla("Credito", "Seguro"),
    TablaSemilla("Credito", "Impuesto"),
    TablaSemilla("Credito", "TipoCredito"),
    TablaSemilla("Credito", "TipoCreditoImpuesto"),
    TablaSemilla("Credito", "TipoCreditoSeguro"),
    TablaSemilla("Credito", "CuentaPagoRubro"),
    TablaSemilla("ProductosFinancieros", "GrupoProducto"),
    TablaSemilla("ProductosFinancieros", "Red"),
    TablaSemilla("ProductosFinancieros", "Producto"),
    TablaSemilla("ProductosFinancieros", "SubProducto"),
    TablaSemilla("ProductosFinancieros", "SubProductoCondicion"),
    TablaSemilla("ProductosFinancieros", "ProductoCanalCupo"),
    TablaSemilla("ProductosFinancieros", "ProductoRestriccion"),
    TablaSemilla("ProductosFinancieros", "ProductoSeguro"),
    TablaSemilla("ProductosFinancieros", "ProductoSistemaAmortizacion"),
    TablaSemilla("ProductosFinancieros", "ProductoTasaInteres"),
    TablaSemilla("Transacciones", "CategoriaServicio"),
    TablaSemilla("Transacciones", "Comisiones"),
    TablaSemilla("Transacciones", "ComisionValor"),
    TablaSemilla("Transacciones", "ComisionImpuesto"),
    TablaSemilla("Transacciones", "ComisionTipoTransaccion"),
    TablaSemilla("Transacciones", "ExoneracionComision"),
    TablaSemilla("Transacciones", "InterbancariaConfiguracion"),
    TablaSemilla("ProductosFinancieros", "ProductoComision"),
    TablaSemilla("Contabilidad", "CuentaProducto"),
    TablaSemilla(
        "ProductosFinancieros",
        "ReglaNumeracion",
        sobreescrituras=(("Usada", False),),
    ),
    TablaSemilla(
        "ProductosFinancieros",
        "SecuenciaCuenta",
        sobreescrituras=(("UltimoNumero", 0),),
    ),
    TablaSemilla(
        "Transacciones",
        "SecuenciaComprobante",
        sobreescrituras=(("UltimoNumero", 0),),
    ),
    TablaSemilla("Tarjeta", "BIN"),
)

TABLAS_SEGURIDAD: tuple[TablaSemilla, ...] = (
    TablaSemilla("Seguridad", "AccesoFuncionRol"),
    TablaSemilla("Seguridad", "PestanaRol"),
    TablaSemilla("Auditoria", "ReglaAlerta"),
    TablaSemilla("Sistema", "TareaEntidad"),
)


@dataclass(frozen=True)
class _Columna:
    nombre: str
    es_identidad: bool
    es_calculada: bool
    generado_siempre: int
    es_rowversion: bool
    anulable: bool


@dataclass(frozen=True)
class _Foranea:
    columna: str
    ref_esquema: str
    ref_tabla: str
    ref_columna: str


@dataclass(frozen=True)
class _MetadatosTabla:
    esquema: str
    tabla: str
    columnas_seleccion: tuple[str, ...]
    columnas_insercion: tuple[str, ...]
    identidad: str | None
    clave_unica_simple: str | None
    clave_natural: tuple[str, ...]
    foraneas: tuple[_Foranea, ...]


def _q(nombre: str) -> str:
    return "[" + nombre.replace("]", "]]") + "]"


def _tabla_sql(esquema: str, tabla: str) -> str:
    return f"{_q(esquema)}.{_q(tabla)}"


def _verificar_entidades(conn: Connection, plantilla: int, nueva: int) -> None:
    encontradas = set(
        conn.execute(
            text(
                "SELECT IdEntidad FROM Organizacion.Entidad "
                "WHERE IdEntidad IN (:plantilla, :nueva)"
            ),
            {"plantilla": plantilla, "nueva": nueva},
        ).scalars()
    )
    if plantilla not in encontradas:
        raise ValueError(f"La entidad plantilla {plantilla} no existe.")
    if nueva not in encontradas:
        raise ValueError(f"La entidad destino {nueva} no existe.")


def _leer_metadatos(
    conn: Connection, esquema: str, tabla: str
) -> _MetadatosTabla | None:
    nombre_completo = f"{_q(esquema)}.{_q(tabla)}"
    obj_id = conn.execute(
        text("SELECT OBJECT_ID(:nombre, N'U')"),
        {"nombre": nombre_completo},
    ).scalar_one_or_none()
    if obj_id is None:
        return None

    filas_col = conn.execute(
        text(
            """
            SELECT c.name AS nombre,
                   c.is_identity AS es_identidad,
                   c.is_computed AS es_calculada,
                   c.generated_always_type AS generado_siempre,
                   CASE
                       WHEN c.system_type_id = :tipo_rv THEN 1 ELSE 0
                   END AS es_rowversion,
                   c.is_nullable AS anulable
            FROM sys.columns AS c
            WHERE c.object_id = :obj_id
            ORDER BY c.column_id
            """
        ),
        {"obj_id": obj_id, "tipo_rv": _TIPO_ROWVERSION},
    ).mappings()
    columnas = [
        _Columna(
            nombre=str(f["nombre"]),
            es_identidad=bool(f["es_identidad"]),
            es_calculada=bool(f["es_calculada"]),
            generado_siempre=int(f["generado_siempre"]),
            es_rowversion=bool(f["es_rowversion"]),
            anulable=bool(f["anulable"]),
        )
        for f in filas_col
    ]
    seleccion = tuple(
        c.nombre
        for c in columnas
        if not c.es_calculada and c.generado_siempre == 0 and not c.es_rowversion
    )
    identidad = next((c.nombre for c in columnas if c.es_identidad), None)
    insercion = tuple(c for c in seleccion if c != identidad)

    filas_fk = conn.execute(
        text(
            """
            SELECT c.name AS columna,
                   rs.name AS ref_esquema,
                   rt.name AS ref_tabla,
                   rc.name AS ref_columna
            FROM sys.foreign_keys AS f
            JOIN sys.foreign_key_columns AS fc ON fc.constraint_object_id = f.object_id
            JOIN sys.columns AS c
                ON c.object_id = fc.parent_object_id
               AND c.column_id = fc.parent_column_id
            JOIN sys.tables AS rt ON rt.object_id = f.referenced_object_id
            JOIN sys.schemas AS rs ON rs.schema_id = rt.schema_id
            JOIN sys.columns AS rc
                ON rc.object_id = fc.referenced_object_id
               AND rc.column_id = fc.referenced_column_id
            WHERE f.parent_object_id = :obj_id
            ORDER BY f.name, fc.constraint_column_id
            """
        ),
        {"obj_id": obj_id},
    ).mappings()
    foraneas = tuple(
        _Foranea(
            columna=str(f["columna"]),
            ref_esquema=str(f["ref_esquema"]),
            ref_tabla=str(f["ref_tabla"]),
            ref_columna=str(f["ref_columna"]),
        )
        for f in filas_fk
        if str(f["columna"]) != "IdEntidad"
    )

    filas_idx = conn.execute(
        text(
            """
            SELECT i.index_id AS id_indice,
                   i.is_primary_key AS es_pk,
                   c.name AS columna
            FROM sys.indexes AS i
            JOIN sys.index_columns AS ic
                ON ic.object_id = i.object_id AND ic.index_id = i.index_id
            JOIN sys.columns AS c
                ON c.object_id = ic.object_id AND c.column_id = ic.column_id
            WHERE i.object_id = :obj_id
              AND i.is_unique = 1
              AND i.is_disabled = 0
              AND i.filter_definition IS NULL
              AND ic.is_included_column = 0
            ORDER BY i.is_primary_key DESC, i.index_id, ic.key_ordinal
            """
        ),
        {"obj_id": obj_id},
    ).mappings()

    indices: dict[tuple[int, bool], list[str]] = {}
    for f in filas_idx:
        col = str(f["columna"])
        if col == "IdEntidad":
            continue
        clave_idx = (int(f["id_indice"]), bool(f["es_pk"]))
        indices.setdefault(clave_idx, []).append(col)

    pk_cols: tuple[str, ...] = ()
    for (_, es_pk), cols_idx in indices.items():
        if es_pk:
            pk_cols = tuple(cols_idx)
            break

    clave_natural: tuple[str, ...] = ()
    if pk_cols and identidad not in pk_cols:
        clave_natural = pk_cols
    else:
        for (_, es_pk), cols_idx in indices.items():
            if not es_pk and cols_idx and identidad not in cols_idx:
                clave_natural = tuple(cols_idx)
                break
    if not clave_natural:
        clave_natural = tuple(c for c in insercion if c != "IdEntidad")

    clave_unica_simple = identidad
    if clave_unica_simple is None and len(pk_cols) == 1:
        clave_unica_simple = pk_cols[0]

    return _MetadatosTabla(
        esquema=esquema,
        tabla=tabla,
        columnas_seleccion=seleccion,
        columnas_insercion=insercion,
        identidad=identidad,
        clave_unica_simple=clave_unica_simple,
        clave_natural=clave_natural,
        foraneas=foraneas,
    )


def _leer_filas(
    conn: Connection,
    spec: TablaSemilla,
    meta: _MetadatosTabla,
    plantilla: int,
) -> list[dict[str, Any]]:
    cols_sql = ", ".join(_q(c) for c in meta.columnas_seleccion)
    condiciones = ["IdEntidad = :plantilla"]
    if spec.filtro_sql:
        condiciones.append(f"({spec.filtro_sql})")
    orden = (
        f" ORDER BY {_q(meta.clave_unica_simple)}" if meta.clave_unica_simple else ""
    )
    sql = (
        f"SELECT {cols_sql} FROM {_tabla_sql(meta.esquema, meta.tabla)} "
        f"WHERE {' AND '.join(condiciones)}{orden}"
    )
    filas = conn.execute(text(sql), {"plantilla": plantilla}).mappings()
    return [dict(f) for f in filas]


def _ordenar_por_autoreferencia(
    filas: list[dict[str, Any]],
    meta: _MetadatosTabla,
) -> list[dict[str, Any]]:
    id_col = meta.clave_unica_simple
    if id_col is None:
        return filas
    auto_cols = tuple(
        fk.columna
        for fk in meta.foraneas
        if (fk.ref_esquema, fk.ref_tabla) == (meta.esquema, meta.tabla)
    )
    if not auto_cols:
        return filas

    todos_ids = {f[id_col] for f in filas if f.get(id_col) is not None}
    disponibles: set[Any] = set()
    pendientes = list(filas)
    ordenadas: list[dict[str, Any]] = []

    while pendientes:
        siguientes: list[dict[str, Any]] = []
        progreso = False
        for fila in pendientes:
            listo = all(
                fila.get(col) is None
                or fila[col] not in todos_ids
                or fila[col] in disponibles
                for col in auto_cols
            )
            if listo:
                ordenadas.append(fila)
                if fila.get(id_col) is not None:
                    disponibles.add(fila[id_col])
                progreso = True
            else:
                siguientes.append(fila)
        if not progreso:
            ordenadas.extend(siguientes)
            break
        pendientes = siguientes

    return ordenadas


def _construir_where_natural(
    meta: _MetadatosTabla,
    fila: dict[str, Any],
    nueva: int,
) -> tuple[str, dict[str, Any]]:
    clausulas: list[str] = []
    params: dict[str, Any] = {}
    if "IdEntidad" in meta.columnas_seleccion:
        clausulas.append("[IdEntidad] = :id_entidad")
        params["id_entidad"] = nueva
    for idx, col in enumerate(meta.clave_natural):
        valor = fila.get(col)
        if valor is None:
            clausulas.append(f"{_q(col)} IS NULL")
        else:
            nombre_p = f"k_{idx}"
            clausulas.append(f"{_q(col)} = :{nombre_p}")
            params[nombre_p] = valor
    return " AND ".join(clausulas), params


def _buscar_existente(
    conn: Connection,
    meta: _MetadatosTabla,
    fila: dict[str, Any],
    nueva: int,
) -> tuple[bool, Any]:
    where_sql, params = _construir_where_natural(meta, fila, nueva)
    tabla_sql = _tabla_sql(meta.esquema, meta.tabla)
    if meta.identidad is not None:
        sql = f"SELECT TOP (1) {_q(meta.identidad)} FROM {tabla_sql} WHERE {where_sql}"
        existente = conn.execute(text(sql), params).scalar_one_or_none()
        return (existente is not None), existente
    sql = f"SELECT TOP (1) 1 FROM {tabla_sql} WHERE {where_sql}"
    existe = conn.execute(text(sql), params).scalar_one_or_none() is not None
    return existe, None


def _insertar_fila(
    conn: Connection,
    meta: _MetadatosTabla,
    fila: dict[str, Any],
) -> Any:
    cols = meta.columnas_insercion
    cols_sql = ", ".join(_q(c) for c in cols)
    vals_sql = ", ".join(f":v_{i}" for i in range(len(cols)))
    params = {f"v_{i}": fila.get(c) for i, c in enumerate(cols)}
    tabla_sql = _tabla_sql(meta.esquema, meta.tabla)

    if meta.identidad is not None:
        sql = (
            "SET NOCOUNT ON; "
            "DECLARE @ids TABLE (Id bigint); "
            f"INSERT INTO {tabla_sql} ({cols_sql}) "
            f"OUTPUT INSERTED.{_q(meta.identidad)} INTO @ids "
            f"VALUES ({vals_sql}); "
            "SELECT Id FROM @ids;"
        )
        return int(conn.execute(text(sql), params).scalar_one())

    sql = f"INSERT INTO {tabla_sql} ({cols_sql}) VALUES ({vals_sql})"
    conn.execute(text(sql), params)
    return None


def _preparar_fila(
    spec: TablaSemilla,
    meta: _MetadatosTabla,
    fila: dict[str, Any],
    nueva: int,
    remaps: dict[tuple[str, str], dict[Any, Any]],
) -> dict[str, Any] | None:
    preparada = dict(fila)
    if "IdEntidad" in meta.columnas_insercion:
        preparada["IdEntidad"] = nueva
    for col, valor in spec.sobreescrituras:
        if col in meta.columnas_insercion:
            preparada[col] = valor

    for fk in meta.foraneas:
        valor_fk = preparada.get(fk.columna)
        if valor_fk is None:
            continue
        ref = (fk.ref_esquema, fk.ref_tabla)
        if ref in remaps:
            mapa = remaps[ref]
            if valor_fk not in mapa:
                return None
            preparada[fk.columna] = mapa[valor_fk]
    return preparada


def _sembrar_base(
    base: DbName,
    tablas: tuple[TablaSemilla, ...],
    plantilla: int,
    nueva: int,
) -> dict[str, int]:
    """Lee desde `plantilla` y escribe en `nueva` usando contextos separados."""
    metadatos: dict[tuple[str, str], _MetadatosTabla] = {}
    datos_origen: dict[tuple[str, str], list[dict[str, Any]]] = {}

    with en_entidad(Entidad(plantilla)), get_engine(base).connect() as conn_lectura:
        for spec in tablas:
            meta = _leer_metadatos(conn_lectura, spec.esquema, spec.tabla)
            if meta is None:
                logger.warning(
                    "semillas: tabla no encontrada en %s: %s",
                    base,
                    spec.nombre_completo,
                )
                continue
            metadatos[spec.clave] = meta
            filas = _leer_filas(conn_lectura, spec, meta, plantilla)
            datos_origen[spec.clave] = _ordenar_por_autoreferencia(filas, meta)

    remaps: dict[tuple[str, str], dict[Any, Any]] = {}
    insertadas: dict[str, int] = {}

    with en_entidad(Entidad(nueva)), get_engine(base).begin() as conn_escritura:
        for spec in tablas:
            meta = metadatos.get(spec.clave)
            if meta is None:
                continue
            if meta.clave_unica_simple is not None:
                remaps.setdefault(spec.clave, {})
            conteo = 0
            for fila_origen in datos_origen.get(spec.clave, []):
                preparada = _preparar_fila(spec, meta, fila_origen, nueva, remaps)
                if preparada is None:
                    continue
                existe, id_existente = _buscar_existente(
                    conn_escritura, meta, preparada, nueva
                )
                if existe:
                    if (
                        meta.clave_unica_simple is not None
                        and fila_origen.get(meta.clave_unica_simple) is not None
                    ):
                        valor_nuevo = (
                            id_existente
                            if meta.identidad is not None
                            else preparada[meta.clave_unica_simple]
                        )
                        remaps[spec.clave][fila_origen[meta.clave_unica_simple]] = (
                            valor_nuevo
                        )
                    continue

                nuevo_id = _insertar_fila(conn_escritura, meta, preparada)
                conteo += 1
                if (
                    meta.clave_unica_simple is not None
                    and fila_origen.get(meta.clave_unica_simple) is not None
                ):
                    valor_nuevo = (
                        nuevo_id
                        if meta.identidad is not None
                        else preparada[meta.clave_unica_simple]
                    )
                    remaps[spec.clave][fila_origen[meta.clave_unica_simple]] = (
                        valor_nuevo
                    )
            insertadas[spec.nombre_completo] = conteo
    return insertadas


def sembrar_entidad(id_entidad: int, *, plantilla: int = PLANTILLA_POR_DEFECTO) -> None:
    """Siembra catálogos, parámetros, plan de cuentas, matriz y numeraciones.

    Copia desde ``plantilla`` (por defecto 1) hacia ``id_entidad``. No copia
    datos de socios, cuentas, tarjetas ni movimientos. Idempotente.
    """
    if id_entidad <= 0 or plantilla <= 0:
        raise ValueError("Los identificadores de entidad deben ser positivos.")
    if id_entidad == plantilla:
        raise ValueError("La entidad destino debe ser distinta de la plantilla.")

    with get_engine("seguridad").connect() as conn:
        _verificar_entidades(conn, plantilla, id_entidad)

    coop = _sembrar_base("cooperativa", TABLAS_COOPERATIVA, plantilla, id_entidad)
    seg = _sembrar_base("seguridad", TABLAS_SEGURIDAD, plantilla, id_entidad)
    total = sum(coop.values()) + sum(seg.values())
    logger.info(
        "semillas: entidad=%s plantilla=%s filas_insertadas=%s",
        id_entidad,
        plantilla,
        total,
    )
