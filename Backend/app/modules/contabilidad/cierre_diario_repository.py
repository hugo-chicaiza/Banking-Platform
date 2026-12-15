"""E4-06 (#384), PR 2 · SQL del cierre diario (CooperativaDB).

Solo consultas parametrizadas con `text()`. Las vistas y tablas que no se crean en
todas las bases se consultan solo si existen (OBJECT_ID): con la vista ausente, la
consulta del ELSE queda con resolución diferida y nunca se ejecuta. Un paso que
devuelve None se informa como NO_DISPONIBLE y no bloquea.
"""

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text


def _one(
    conn: Connection, sql: str, params: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    fila = conn.execute(text(sql), params or {}).mappings().first()
    return dict(fila) if fila else None


def _conteo(conn: Connection, sql: str, params: dict[str, Any]) -> int | None:
    """Primera columna de la consulta como entero; None si la consulta lo devuelve
    así (paso no disponible en esta base)."""
    valor = conn.execute(text(sql), params).scalar()
    return None if valor is None else int(valor)


# ---------------------------------------------------------------------------
# Calendario y orden de los días
# ---------------------------------------------------------------------------


def dia_por_fecha(conn: Connection, fecha: date) -> dict[str, Any] | None:
    """El día del calendario con su estado de cierre (None si no hay fila de cierre).
    None si la fecha no está en el calendario."""
    return _one(
        conn,
        """
        SELECT f.IdFechaContable AS id_fecha_contable, f.Fecha AS fecha,
               f.EsDiaContable AS es_dia_contable, c.Estado AS estado_cierre,
               c.FechaCierre AS fecha_cierre
        FROM Contabilidad.FechaContable AS f
        LEFT JOIN Contabilidad.CierreDiario AS c
               ON c.IdFechaContable = f.IdFechaContable
        WHERE f.Fecha = :fecha
        """,
        {"fecha": fecha},
    )


def ultimo_cerrado(conn: Connection) -> dict[str, Any] | None:
    """El último día CERRADO (por fecha), o None si nunca se cerró un día."""
    return _one(
        conn,
        """
        SELECT TOP (1) f.IdFechaContable AS id_fecha_contable, f.Fecha AS fecha
        FROM Contabilidad.CierreDiario AS c
        JOIN Contabilidad.FechaContable AS f ON f.IdFechaContable = c.IdFechaContable
        WHERE c.Estado = 'CERRADO'
        ORDER BY f.Fecha DESC
        """,
    )


def siguiente_dia_contable(conn: Connection, despues_de: date) -> dict[str, Any] | None:
    """El primer día contable (EsDiaContable = 1) posterior a `despues_de`."""
    return _one(
        conn,
        """
        SELECT TOP (1) f.IdFechaContable AS id_fecha_contable, f.Fecha AS fecha,
               f.EsDiaContable AS es_dia_contable, c.Estado AS estado_cierre
        FROM Contabilidad.FechaContable AS f
        LEFT JOIN Contabilidad.CierreDiario AS c
               ON c.IdFechaContable = f.IdFechaContable
        WHERE f.EsDiaContable = 1 AND f.Fecha > :fecha
        ORDER BY f.Fecha
        """,
        {"fecha": despues_de},
    )


def primer_dia_contable_abierto(
    conn: Connection, desde: date, antes_de: date
) -> dict[str, Any] | None:
    """El primer día contable, desde `desde` y anterior a `antes_de`, de un mes
    ABIERTO en PeriodoContable (propuesta del primer cierre). None si no hay."""
    return _one(
        conn,
        """
        SELECT TOP (1) f.IdFechaContable AS id_fecha_contable, f.Fecha AS fecha,
               f.EsDiaContable AS es_dia_contable, c.Estado AS estado_cierre
        FROM Contabilidad.FechaContable AS f
        JOIN Contabilidad.PeriodoContable AS p
          ON p.Anio = f.Anio AND p.Mes = f.Mes AND p.Estado = 'ABIERTO'
        LEFT JOIN Contabilidad.CierreDiario AS c
               ON c.IdFechaContable = f.IdFechaContable
        WHERE f.EsDiaContable = 1 AND f.Fecha >= :desde AND f.Fecha < :fecha
        ORDER BY f.Fecha
        """,
        {"desde": desde, "fecha": antes_de},
    )


def ultimo_dia_contable_antes(
    conn: Connection, antes_de: date
) -> dict[str, Any] | None:
    """El último día contable anterior a `antes_de` (propuesta del primer cierre si
    no hay meses ABIERTOS con días por cerrar)."""
    return _one(
        conn,
        """
        SELECT TOP (1) f.IdFechaContable AS id_fecha_contable, f.Fecha AS fecha,
               f.EsDiaContable AS es_dia_contable, c.Estado AS estado_cierre
        FROM Contabilidad.FechaContable AS f
        LEFT JOIN Contabilidad.CierreDiario AS c
               ON c.IdFechaContable = f.IdFechaContable
        WHERE f.EsDiaContable = 1 AND f.Fecha < :fecha
        ORDER BY f.Fecha DESC
        """,
        {"fecha": antes_de},
    )


def hay_dia_abierto_entre(conn: Connection, desde: date, hasta: date) -> bool:
    """Si hay un día contable sin cerrar estrictamente entre `desde` y `hasta`. Los
    días no contables (feriados, fines de semana) no cuentan."""
    fila = _one(
        conn,
        """
        SELECT TOP (1) 1 AS existe
        FROM Contabilidad.FechaContable AS f
        WHERE f.EsDiaContable = 1 AND f.Fecha > :desde AND f.Fecha < :hasta
          AND NOT EXISTS (
              SELECT 1 FROM Contabilidad.CierreDiario AS c
              WHERE c.IdFechaContable = f.IdFechaContable AND c.Estado = 'CERRADO'
          )
        """,
        {"desde": desde, "hasta": hasta},
    )
    return fila is not None


def bloquear_dia(conn: Connection, id_fecha_contable: int) -> str | None:
    """Estado de cierre del día con UPDLOCK, HOLDLOCK (bloquea también la ausencia de
    fila hasta el commit). None = día abierto."""
    fila = _one(
        conn,
        """
        SELECT Estado AS estado
        FROM Contabilidad.CierreDiario WITH (UPDLOCK, HOLDLOCK)
        WHERE IdFechaContable = :id
        """,
        {"id": id_fecha_contable},
    )
    return fila["estado"] if fila else None


# ---------------------------------------------------------------------------
# Verificaciones (una consulta por paso)
# ---------------------------------------------------------------------------


def transacciones_sin_asiento(conn: Connection, id_fecha_contable: int) -> int | None:
    """Transacciones del día sin asiento, con la vista del procedimiento heredado
    (usp_ValidarCierreDiario). La vista no está en el repositorio: se usa como caja
    negra y, si no existe, el paso no está disponible (None)."""
    return _conteo(
        conn,
        """
        IF OBJECT_ID(N'Contabilidad.vw_TransaccionesSinAsiento', N'V') IS NULL
            SELECT CAST(NULL AS int);
        ELSE
            SELECT COUNT(*) FROM Contabilidad.vw_TransaccionesSinAsiento
            WHERE IdFechaContable = :id;
        """,
        {"id": id_fecha_contable},
    )


def jornadas_abiertas(conn: Connection, fecha: date) -> int | None:
    """Jornadas de caja ABIERTA cuyo día contable (el de su apertura, con la regla de
    corte de fn_IdFechaContable) es igual o anterior al que se cierra. JornadasCaja no
    tiene IdFechaContable."""
    return _conteo(
        conn,
        """
        IF OBJECT_ID(N'Caja.JornadasCaja', N'U') IS NULL
            SELECT CAST(NULL AS int);
        ELSE
            SELECT COUNT(*)
            FROM Caja.JornadasCaja AS j
            JOIN Contabilidad.FechaContable AS f
              ON f.IdFechaContable = Contabilidad.fn_IdFechaContable(j.FechaHoraApertura)
            WHERE j.Estado = 'ABIERTA' AND f.Fecha <= :fecha;
        """,
        {"fecha": fecha},
    )


def asientos_sin_contabilizar(conn: Connection, id_fecha_contable: int) -> int:
    """Asientos del día en BORRADOR o PENDIENTE_APROBACION (asientos manuales, E4-04):
    después del cierre, el trigger 56110 ya no deja aprobarlos ni editarlos."""
    valor = _conteo(
        conn,
        """
        SELECT COUNT(*) FROM Contabilidad.AsientoContable
        WHERE IdFechaContable = :id
          AND Estado IN ('BORRADOR', 'PENDIENTE_APROBACION')
        """,
        {"id": id_fecha_contable},
    )
    return valor or 0


def retenidos_descuadrados(conn: Connection) -> int | None:
    """E6-05: cuentas cuyo saldo retenido difiere de la suma de sus retenciones
    activas. La vista es global (no por día), igual que en usp_ValidarCierreDiario."""
    return _conteo(
        conn,
        """
        IF OBJECT_ID(N'Cuentas.vw_RetenidoDescuadrado', N'V') IS NULL
            SELECT CAST(NULL AS int);
        ELSE
            SELECT COUNT(*) FROM Cuentas.vw_RetenidoDescuadrado;
        """,
        {},
    )


def totales_del_dia(conn: Connection, id_fecha_contable: int) -> dict[str, Any]:
    """Número de asientos contabilizados del día (también los luego reversados: sus
    movimientos siguen en el libro) y la suma de sus débitos y créditos."""
    fila = _one(
        conn,
        """
        SELECT COUNT(*)                      AS numero_asientos,
               ISNULL(SUM(TotalDebito), 0)   AS total_debitos,
               ISNULL(SUM(TotalCredito), 0)  AS total_creditos
        FROM Contabilidad.AsientoContable
        WHERE IdFechaContable = :id AND Estado IN ('CONTABILIZADO', 'REVERSADO')
        """,
        {"id": id_fecha_contable},
    )
    if fila is None:  # una agregación siempre devuelve una fila
        return {
            "numero_asientos": 0,
            "total_debitos": Decimal(0),
            "total_creditos": Decimal(0),
        }
    return fila


# ---------------------------------------------------------------------------
# Registro del cierre
# ---------------------------------------------------------------------------


def insertar_cierre(conn: Connection, datos: dict[str, Any]) -> dict[str, Any]:
    """Inserta el día directamente como CERRADO (sin pasar por EN_CIERRE) y devuelve
    la fecha de cierre (UTC). Los totales de efectivo quedan NULL hasta la
    verificación por custodio.

    `datos`: id, actor, numero_asientos, total_debitos, total_creditos.
    """
    fila = _one(
        conn,
        """
        SET NOCOUNT ON;
        DECLARE @Ahora datetime2(7) = SYSUTCDATETIME();
        INSERT INTO Contabilidad.CierreDiario
            (IdFechaContable, Estado, FechaInicio, IniciadoPor, FechaCierre, CerradoPor,
             NumeroAsientos, TotalDebitos, TotalCreditos)
        VALUES
            (:id, 'CERRADO', @Ahora, :actor, @Ahora, :actor,
             :numero_asientos, :total_debitos, :total_creditos);
        SELECT @Ahora AS fecha_cierre;
        """,
        datos,
    )
    if fila is None:
        raise RuntimeError("El registro del cierre no devolvió la fecha.")
    return fila
