"""ATM-03 preparatorio: lecturas parametrizadas, sin reservas de efectivo."""

from typing import Any

from sqlalchemy import Connection, text

from app.modules.atm.saldo_repository import buscar_registro


def leer_registro(conn: Connection, registro: str) -> dict[str, Any] | None:
    return buscar_registro(conn, registro)


def leer_gavetas(conn: Connection, id_atm: int) -> list[dict[str, Any]]:
    """Columnas de ATM-13/T-09; validar contra el despliegue antes de habilitar.

    Los locks protegen solo esta lectura preparatoria y se liberan con rollback.
    No equivalen a una reserva ni a evidencia de dispensacion.
    """
    filas = conn.execute(
        text("""
        SELECT g.IdGaveta, g.IdDenominacion, g.CantidadActual, g.Capacidad,
            g.Estado, d.Valor, d.TipoPieza, d.Estado AS EstadoDenominacion
        FROM ATM.Gaveta g WITH (UPDLOCK, HOLDLOCK)
        JOIN Catalogo.Denominacion d ON d.IdDenominacion=g.IdDenominacion
        WHERE g.IdATM=:atm
        ORDER BY g.IdGaveta
    """),
        {"atm": id_atm},
    ).mappings()
    return [dict(fila) for fila in filas]


# Tipos de movimiento de gaveta (E10). Si el ambiente ya restringe `TipoMovimiento`
# con otro vocabulario, ajustar aquí y en la migración 202612061600.
MOV_RETIRO = "Retiro"
MOV_REVERSO = "Reverso"
MOV_ABASTECIMIENTO = "Abastecimiento"
MOV_DESCARGA = "Descarga"


def mover_gaveta(
    conn: Connection,
    id_gaveta: int,
    delta: int,
    tipo: str,
    id_transaccion: int | None,
    id_asiento: int | None,
    *,
    estricto: bool = True,
    id_solicitud: int | None = None,
) -> tuple[int, int]:
    """Suma `delta` piezas (negativo = baja) a la gaveta y deja su movimiento.

    La fila ya viene bloqueada por la lectura de gavetas; la condición del UPDATE es la
    defensa final contra saldo negativo. `estricto` (retiros y abastecimientos) exige además
    gaveta activa y no superar la capacidad; un reverso nunca debe quedar bloqueado por ellas. Devuelve
    (anterior, posterior). Lanza `ValueError` si la gaveta no admite el movimiento: el
    llamador está dentro de una transacción y debe revertirla.
    """
    fila = (
        conn.execute(
            text("""
            SET NOCOUNT ON;
            DECLARE @r TABLE (Anterior int, Posterior int);
            UPDATE ATM.Gaveta
            SET CantidadActual = CantidadActual + :delta
            OUTPUT DELETED.CantidadActual, INSERTED.CantidadActual INTO @r
            WHERE IdGaveta = :id AND (:estricto = 0 OR Estado = 'A')
              AND CantidadActual + :delta >= 0
              AND (:estricto = 0 OR CantidadActual + :delta <= Capacidad);
            SELECT Anterior, Posterior FROM @r;
        """),
            {
                "id": id_gaveta,
                "delta": delta,
                "estricto": 1 if estricto else 0,
            },
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise ValueError("La gaveta no admite el movimiento.")
    conn.execute(
        text("""
            INSERT INTO ATM.GavetaMovimiento (
                IdGaveta, IdTransaccion, TipoMovimiento, Cantidad,
                CantidadAnterior, CantidadPosterior, FechaMovimiento, IdAsientoContable,
                IdSolicitud
            ) VALUES (
                :id, :transaccion, :tipo, :cantidad, :anterior, :posterior,
                CONVERT(datetime2, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time'),
                :asiento, :solicitud
            )
        """),
        {
            "id": id_gaveta,
            "transaccion": id_transaccion,
            "tipo": tipo,
            "cantidad": abs(delta),
            "anterior": fila["Anterior"],
            "posterior": fila["Posterior"],
            "asiento": id_asiento,
            "solicitud": id_solicitud,
        },
    )
    return int(fila["Anterior"]), int(fila["Posterior"])


def descontar_gaveta(
    conn: Connection,
    id_gaveta: int,
    cantidad: int,
    id_transaccion: int,
    id_asiento: int,
) -> None:
    mover_gaveta(conn, id_gaveta, -cantidad, MOV_RETIRO, id_transaccion, id_asiento)
