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


# Vocabulario real de ATM.GavetaMovimiento.TipoMovimiento (CHECK CK_GavetaMovimiento_Tipo).
# CK_GavetaMovimiento_Origen: RETIRO exige IdTransaccion; ABASTECIMIENTO/DESCARGA exigen
# IdMovimientoBoveda; DESCARGA exige EsRemanente y los demás lo exigen nulo.
MOV_RETIRO = "RETIRO"
MOV_ABASTECIMIENTO = "ABASTECIMIENTO"
MOV_DESCARGA = "DESCARGA"


def mover_gaveta(
    conn: Connection,
    id_gaveta: int,
    delta: int,
    tipo: str,
    id_fecha_contable: int,
    *,
    id_transaccion: int | None = None,
    id_movimiento_boveda: int | None = None,
    registrado_por: int | None = None,
    autorizado_por: int | None = None,
    es_remanente: bool | None = None,
) -> tuple[int, int]:
    """Suma `delta` piezas (negativo = baja) a la gaveta y deja su movimiento.

    La fila ya viene bloqueada por la lectura de gavetas; la condición del UPDATE es la
    defensa final contra saldo negativo, gaveta inactiva y capacidad excedida. Devuelve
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
            WHERE IdGaveta = :id AND Estado = 'A'
              AND CantidadActual + :delta >= 0
              AND CantidadActual + :delta <= Capacidad;
            SELECT Anterior, Posterior FROM @r;
        """),
            {"id": id_gaveta, "delta": delta},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise ValueError("La gaveta no admite el movimiento.")
    conn.execute(
        text("""
            INSERT INTO ATM.GavetaMovimiento (
                IdGaveta, TipoMovimiento, CantidadAnterior, Cantidad, CantidadPosterior,
                IdTransaccion, IdMovimientoBoveda, FechaMovimiento, RegistradoPor,
                AutorizadoPor, IdFechaContable, EsRemanente
            ) VALUES (
                :id, :tipo, :anterior, :cantidad, :posterior,
                :transaccion, :boveda,
                CONVERT(datetime2, SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time'),
                :registrado, :autorizado, :fecha, :remanente
            )
        """),
        {
            "id": id_gaveta,
            "tipo": tipo,
            "anterior": fila["Anterior"],
            "cantidad": abs(delta),
            "posterior": fila["Posterior"],
            "transaccion": id_transaccion,
            "boveda": id_movimiento_boveda,
            "registrado": registrado_por,
            "autorizado": autorizado_por,
            "fecha": id_fecha_contable,
            "remanente": None if es_remanente is None else int(es_remanente),
        },
    )
    return int(fila["Anterior"]), int(fila["Posterior"])


def descontar_gaveta(
    conn: Connection,
    id_gaveta: int,
    cantidad: int,
    id_transaccion: int,
    id_fecha_contable: int,
) -> None:
    mover_gaveta(
        conn,
        id_gaveta,
        -cantidad,
        MOV_RETIRO,
        id_fecha_contable,
        id_transaccion=id_transaccion,
    )
