"""Inventario de jornadas con dotación inicial trazable.

El bloqueo de la jornada abarca todos los escritores de Caja. Se reutilizan
los detalles persistidos de los tres libros físicos para obtener la existencia.
"""

import json
from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.caja.schemas import Desglose


def iniciar(conn: Connection, jornada: int, dotacion: int) -> None:
    parametros = {"jornada": jornada, "dotacion": dotacion}
    verificada = conn.scalar(
        text("""
            SELECT 1
            FROM Caja.DotacionesCaja d
            JOIN Caja.DotacionCajaDenominacion p ON p.IdDotacionCaja=d.IdDotacionCaja
            JOIN Catalogo.Denominacion c ON c.IdDenominacion=p.IdDenominacion
            WHERE d.IdDotacionCaja=:dotacion AND d.IdJornadaCaja=:jornada
              AND d.TipoDotacion='INICIAL' AND d.Estado<>'ANULADA'
              AND NOT EXISTS (SELECT 1 FROM Caja.MovimientosCaja m WHERE m.IdJornadaCaja=:jornada)
              AND NOT EXISTS (SELECT 1 FROM Caja.DevolucionesCaja r WHERE r.IdJornadaCaja=:jornada)
              AND NOT EXISTS (
                  SELECT 1 FROM Caja.DotacionesCaja a WHERE a.IdJornadaCaja=:jornada
                    AND a.IdDotacionCaja<>:dotacion AND a.Estado<>'ANULADA'
              )
            GROUP BY d.IdJornadaCaja,d.IdDotacionCaja,d.Monto
            HAVING SUM(c.Valor*p.Cantidad)=d.Monto;
        """),
        parametros,
    )
    if verificada != 1:
        raise problema(
            409,
            "DOTACION_SIN_DESGLOSE",
            "La dotación inicial no tiene evidencia física completa.",
        )
    conn.execute(
        text(
            "INSERT Caja.InventarioJornada (IdJornadaCaja,IdDotacionInicial) VALUES (:jornada,:dotacion)"
        ),
        parametros,
    )


def existe(conn: Connection, jornada: int) -> bool:
    return (
        conn.scalar(
            text("SELECT 1 FROM Caja.InventarioJornada WHERE IdJornadaCaja=:jornada"),
            {"jornada": jornada},
        )
        == 1
    )


def existencias(conn: Connection, jornada: int) -> dict[int, int]:
    incompleto = conn.scalar(
        text("""
            SELECT TOP (1) 1 FROM Caja.MovimientosCaja m
            WHERE m.IdJornadaCaja=:jornada AND NOT EXISTS (
                SELECT 1 FROM Caja.MovimientoCajaDenominacion p
                WHERE p.IdMovimientoCaja=m.IdMovimientoCaja
            )
        """),
        {"jornada": jornada},
    )
    if incompleto == 1:
        raise problema(
            409,
            "INVENTARIO_NO_CONCILIADO",
            "La jornada tiene movimientos sin desglose físico.",
        )
    filas = conn.execute(
        text("""
            WITH piezas AS (
                SELECT p.IdDenominacion,CONVERT(bigint,p.Cantidad) AS Delta
                FROM Caja.DotacionesCaja d
                JOIN Caja.DotacionCajaDenominacion p ON p.IdDotacionCaja=d.IdDotacionCaja
                WHERE d.IdJornadaCaja=:jornada AND d.Estado<>'ANULADA'
                UNION ALL
                SELECT p.IdDenominacion,CONVERT(bigint,p.Cantidad) *
                       CASE WHEN t.Naturaleza='I' THEN 1 ELSE -1 END
                FROM Caja.MovimientosCaja m
                JOIN Caja.TipoMovimientoCaja t ON t.IdTipoMovimientoCaja=m.IdTipoMovimiento
                JOIN Caja.MovimientoCajaDenominacion p ON p.IdMovimientoCaja=m.IdMovimientoCaja
                WHERE m.IdJornadaCaja=:jornada
                UNION ALL
                SELECT p.IdDenominacion,-CONVERT(bigint,p.Cantidad)
                FROM Caja.DevolucionesCaja d
                JOIN Caja.DevolucionCajaDenominacion p ON p.IdDevolucionCaja=d.IdDevolucionCaja
                WHERE d.IdJornadaCaja=:jornada AND d.Estado='REGISTRADA'
            )
            SELECT IdDenominacion,SUM(Delta) FROM piezas
            GROUP BY IdDenominacion HAVING SUM(Delta)<>0
        """),
        {"jornada": jornada},
    )
    piezas = {denominacion: cantidad for denominacion, cantidad in filas.tuples()}
    if any(cantidad < 0 for cantidad in piezas.values()):
        raise problema(
            409,
            "INVENTARIO_NO_CONCILIADO",
            "La existencia registrada no puede ser negativa.",
        )
    return piezas


def validar_egreso(
    conn: Connection, jornada: int, desglose: list[Desglose] | None
) -> None:
    disponibles = existencias(conn, jornada)
    if desglose is None:
        raise problema(
            422, "DESGLOSE_REQUERIDO", "Indique las piezas que entrega la caja."
        )
    if any(
        pieza.cantidad > disponibles.get(pieza.id_denominacion, 0) for pieza in desglose
    ):
        raise problema(
            409, "PIEZAS_INSUFICIENTES", "El inventario no cubre el desglose."
        )


def _piezas(desglose: list[Desglose]) -> dict[int, int]:
    return {p.id_denominacion: p.cantidad for p in desglose if p.cantidad}


def conteo_confirmado(conn: Connection, jornada: int) -> dict[str, int] | None:
    guardado = conn.scalar(
        text(
            "SELECT ConteoConfirmado FROM Caja.InventarioJornada WHERE IdJornadaCaja=:jornada"
        ),
        {"jornada": jornada},
    )
    return json.loads(guardado) if guardado else None


def anular_conteo(conn: Connection, jornada: int) -> None:
    conn.execute(
        text(
            "UPDATE Caja.InventarioJornada SET ConteoConfirmado=NULL WHERE IdJornadaCaja=:jornada"
        ),
        {"jornada": jornada},
    )


def confirmar_conteo(
    conn: Connection,
    jornada: int,
    desglose: list[Desglose] | None,
    monto: Decimal,
) -> None:
    existencias(conn, jornada)
    if desglose is None and monto != 0:
        raise problema(422, "DESGLOSE_REQUERIDO", "Guarde el conteo por denominación.")
    conn.execute(
        text(
            "UPDATE Caja.InventarioJornada SET ConteoConfirmado=:piezas WHERE IdJornadaCaja=:jornada"
        ),
        {
            "piezas": json.dumps(_piezas(desglose or []), sort_keys=True),
            "jornada": jornada,
        },
    )


def validar_devolucion_final(
    conn: Connection, jornada: int, desglose: list[Desglose]
) -> None:
    guardado = conn.scalar(
        text(
            "SELECT ConteoConfirmado FROM Caja.InventarioJornada WHERE IdJornadaCaja=:jornada"
        ),
        {"jornada": jornada},
    )
    if guardado is None or json.loads(guardado) != {
        str(id_): cantidad for id_, cantidad in _piezas(desglose).items()
    }:
        raise problema(
            409,
            "DEVOLUCION_NO_COINCIDE_CON_CONTEO",
            "Devuelva las piezas del conteo confirmado.",
        )


def validar_cierre(conn: Connection, jornada: int) -> None:
    guardado = conn.scalar(
        text(
            "SELECT ConteoConfirmado FROM Caja.InventarioJornada WHERE IdJornadaCaja=:jornada"
        ),
        {"jornada": jornada},
    )
    devuelto = conn.execute(
        text("""
            SELECT p.IdDenominacion,SUM(CONVERT(bigint,p.Cantidad))
            FROM Caja.DevolucionesCaja d
            JOIN Caja.DevolucionCajaDenominacion p ON p.IdDevolucionCaja=d.IdDevolucionCaja
            WHERE d.IdJornadaCaja=:jornada AND d.IdCuadreCaja IS NOT NULL AND d.Estado='REGISTRADA'
            GROUP BY p.IdDenominacion
        """),
        {"jornada": jornada},
    )
    if guardado is None or json.loads(guardado) != {
        str(id_): cantidad for id_, cantidad in devuelto.tuples()
    }:
        raise problema(
            409,
            "INVENTARIO_NO_CONCILIADO",
            "La devolución final no concilia por denominación.",
        )
