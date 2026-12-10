"""E2-04 (#373) · SQL de tipos de asiento y conceptos contables (CooperativaDB).

Solo consultas parametrizadas con `text()`. Los nombres de columna son los de dev:
- Contabilidad.TiposAsiento: IdTipoAsiento, Codigo, Nombre, Descripcion, EsManual,
  Estado ('A'/'I'), RequiereAprobacion y Modulo (migración 202612082000).
- Contabilidad.ConceptoContable: IdConceptoContable, CodigoConcepto, ConceptoDetalle,
  Estado ('Activo'/'Inactivo'), con UQ_ConceptoContable_Codigo.

"Plantilla vigente" de un tipo: una PlantillaAsiento aprobada (Estado = 1) que no venció
(VigenciaHasta NULL o >= la fecha), incluidas las programadas, o cualquier fila de
PlantillaBoveda (esa tabla no tiene estado ni vigencia).
"""

from datetime import date
from typing import Any

from sqlalchemy import Connection, text

_TIPOS = """
    SELECT t.IdTipoAsiento, t.Codigo, t.Nombre, t.Descripcion, t.EsManual, t.Modulo,
           t.RequiereAprobacion, t.Estado,
           CAST(CASE WHEN EXISTS (
                    SELECT 1 FROM Contabilidad.PlantillaAsiento p
                    WHERE p.IdTipoAsiento = t.IdTipoAsiento AND p.Estado = 1
                      AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta >= :fecha))
                OR EXISTS (
                    SELECT 1 FROM Contabilidad.PlantillaBoveda b
                    WHERE b.IdTipoAsiento = t.IdTipoAsiento)
                THEN 1 ELSE 0 END AS bit) AS TienePlantillaVigente
    FROM Contabilidad.TiposAsiento t
"""

# Lectura para editar: la fila del tipo y los rangos de sus plantillas quedan
# bloqueados hasta el commit, así nadie agrega una plantilla mientras se desactiva.
_TIPO_BLOQUEADO = """
    SELECT t.IdTipoAsiento, t.Codigo, t.Nombre, t.Descripcion, t.EsManual, t.Modulo,
           t.RequiereAprobacion, t.Estado,
           CAST(CASE WHEN EXISTS (
                    SELECT 1 FROM Contabilidad.PlantillaAsiento p WITH (HOLDLOCK)
                    WHERE p.IdTipoAsiento = t.IdTipoAsiento AND p.Estado = 1
                      AND (p.VigenciaHasta IS NULL OR p.VigenciaHasta >= :fecha))
                OR EXISTS (
                    SELECT 1 FROM Contabilidad.PlantillaBoveda b WITH (HOLDLOCK)
                    WHERE b.IdTipoAsiento = t.IdTipoAsiento)
                THEN 1 ELSE 0 END AS bit) AS TienePlantillaVigente
    FROM Contabilidad.TiposAsiento t WITH (UPDLOCK, HOLDLOCK)
    WHERE t.IdTipoAsiento = :id
"""

_CONCEPTOS = """
    SELECT c.IdConceptoContable, c.CodigoConcepto, c.ConceptoDetalle, c.Estado,
           CAST(CASE WHEN EXISTS (
                    SELECT 1 FROM Contabilidad.AsientoContable a
                    WHERE a.IdConceptoContable = c.IdConceptoContable)
                THEN 1 ELSE 0 END AS bit) AS TieneAsientos
    FROM Contabilidad.ConceptoContable c
"""

_CONCEPTO_BLOQUEADO = """
    SELECT c.IdConceptoContable, c.CodigoConcepto, c.ConceptoDetalle, c.Estado,
           CAST(CASE WHEN EXISTS (
                    SELECT 1 FROM Contabilidad.AsientoContable a
                    WHERE a.IdConceptoContable = c.IdConceptoContable)
                THEN 1 ELSE 0 END AS bit) AS TieneAsientos
    FROM Contabilidad.ConceptoContable c WITH (UPDLOCK, HOLDLOCK)
    WHERE c.IdConceptoContable = :id
"""


def _one(
    conn: Connection, sql: str, params: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    fila = conn.execute(text(sql), params or {}).mappings().first()
    return dict(fila) if fila else None


def _all(
    conn: Connection, sql: str, params: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    return [dict(f) for f in conn.execute(text(sql), params or {}).mappings().all()]


# ---------------------------------------------------------------------------
# Tipos de asiento
# ---------------------------------------------------------------------------


def listar_tipos(conn: Connection, fecha: date) -> list[dict[str, Any]]:
    """Todos los tipos, activos e inactivos, con TienePlantillaVigente a `fecha`."""
    return _all(conn, _TIPOS + " ORDER BY t.Codigo", {"fecha": fecha})


def obtener_tipo(conn: Connection, id_tipo: int, fecha: date) -> dict[str, Any] | None:
    """Un tipo sin bloquear (para responder después de escribir)."""
    return _one(
        conn,
        _TIPOS + " WHERE t.IdTipoAsiento = :id",
        {"id": id_tipo, "fecha": fecha},
    )


def bloquear_tipo(conn: Connection, id_tipo: int, fecha: date) -> dict[str, Any] | None:
    """Un tipo bloqueado hasta el fin de la transacción, o None si no existe."""
    return _one(conn, _TIPO_BLOQUEADO, {"id": id_tipo, "fecha": fecha})


def actualizar_tipo(
    conn: Connection,
    id_tipo: int,
    *,
    nombre: str,
    descripcion: str,
    estado: str,
    requiere_aprobacion: bool,
) -> int:
    """Escribe los cuatro campos editables (los demás no se tocan); filas afectadas.
    `estado` va como en la base: 'A' o 'I'."""
    resultado = conn.execute(
        text(
            """
            UPDATE Contabilidad.TiposAsiento
            SET Nombre = :nombre, Descripcion = :descripcion, Estado = :estado,
                RequiereAprobacion = :requiere
            WHERE IdTipoAsiento = :id
            """
        ),
        {
            "id": id_tipo,
            "nombre": nombre,
            "descripcion": descripcion,
            "estado": estado,
            "requiere": requiere_aprobacion,
        },
    )
    return resultado.rowcount


# ---------------------------------------------------------------------------
# Conceptos contables
# ---------------------------------------------------------------------------


def listar_conceptos(conn: Connection) -> list[dict[str, Any]]:
    """Todos los conceptos, activos e inactivos, con TieneAsientos."""
    return _all(conn, _CONCEPTOS + " ORDER BY c.CodigoConcepto")


def obtener_concepto(conn: Connection, id_concepto: int) -> dict[str, Any] | None:
    return _one(
        conn, _CONCEPTOS + " WHERE c.IdConceptoContable = :id", {"id": id_concepto}
    )


def bloquear_concepto(conn: Connection, id_concepto: int) -> dict[str, Any] | None:
    """Un concepto bloqueado hasta el fin de la transacción, o None si no existe."""
    return _one(conn, _CONCEPTO_BLOQUEADO, {"id": id_concepto})


def existe_codigo_concepto(conn: Connection, codigo: str) -> bool:
    """Si ya hay un concepto con ese código. HOLDLOCK bloquea el rango del índice único
    hasta el commit; si otra transacción igual lo inserta, UQ_ConceptoContable_Codigo
    responde 2627/2601."""
    fila = _one(
        conn,
        """
        SELECT 1 AS existe FROM Contabilidad.ConceptoContable WITH (UPDLOCK, HOLDLOCK)
        WHERE CodigoConcepto = :codigo
        """,
        {"codigo": codigo},
    )
    return fila is not None


def insertar_concepto(conn: Connection, codigo: str, detalle: str) -> int:
    """Alta de un concepto Activo; devuelve su IdConceptoContable. OUTPUT ... INTO una
    tabla variable: un OUTPUT directo falla si la tabla tiene triggers (error 334)."""
    valor = conn.execute(
        text(
            """
            SET NOCOUNT ON;
            DECLARE @nuevo TABLE (IdConceptoContable int NOT NULL);
            INSERT INTO Contabilidad.ConceptoContable (CodigoConcepto, ConceptoDetalle, Estado)
            OUTPUT inserted.IdConceptoContable INTO @nuevo
            VALUES (:codigo, :detalle, 'Activo');
            SELECT IdConceptoContable FROM @nuevo;
            """
        ),
        {"codigo": codigo, "detalle": detalle},
    ).scalar_one()
    return int(valor)


def actualizar_concepto(
    conn: Connection, id_concepto: int, *, detalle: str, estado: str
) -> int:
    """Escribe el detalle y el estado ('Activo'/'Inactivo'); filas afectadas."""
    resultado = conn.execute(
        text(
            """
            UPDATE Contabilidad.ConceptoContable
            SET ConceptoDetalle = :detalle, Estado = :estado
            WHERE IdConceptoContable = :id
            """
        ),
        {"id": id_concepto, "detalle": detalle, "estado": estado},
    )
    return resultado.rowcount
