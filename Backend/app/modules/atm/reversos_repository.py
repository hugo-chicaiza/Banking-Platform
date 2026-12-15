"""Lecturas preparatorias ATM-08; reutiliza locks y deteccion de TRX-03."""

from sqlalchemy import Connection, text

from app.modules.transacciones import repository as trx


def leer_original(conn: Connection, identificador: int) -> trx.Fila | None:
    return trx.obtener_transaccion(conn, identificador, bloquear=True)


def tiene_reverso(conn: Connection, identificador: int) -> bool:
    return trx.existe_reverso(conn, identificador)


def leer_registro(conn: Connection, registro: str) -> trx.Fila | None:
    """Futuro registro de reverso: su provision no esta definida por ATM-08.

    Encontrar una fila no autoriza replay: motivo y resultado financiero/efectivo
    requieren un contrato adicional. No genera claves ni escribe reservas.
    """
    fila = (
        conn.execute(
            text("""
            SELECT IdTransaccion, RegistroUnico, IdTransaccionRelacionada,
                TipoOperacion, IdCuenta, IdATM, IdTarjeta, Estado, MTI
            FROM Transacciones.Transaccion WITH (UPDLOCK, HOLDLOCK)
            WHERE RegistroUnico=:registro
        """),
            {"registro": registro},
        )
        .mappings()
        .one_or_none()
    )
    return dict(fila) if fila is not None else None


def datos_numeracion(conn: Connection, id_transaccion: int) -> trx.Fila | None:
    """Campos del original que el espejo hereda y que `obtener_transaccion` no trae."""
    fila = (
        conn.execute(
            text("""
            SELECT CodigoProcesamiento, CodigoPaisOrigen, IdFechaContable
            FROM Transacciones.Transaccion WHERE IdTransaccion = :id
        """),
            {"id": id_transaccion},
        )
        .mappings()
        .one_or_none()
    )
    return dict(fila) if fila is not None else None


def reverso_de(conn: Connection, id_original: int) -> trx.Fila | None:
    """Espejo ya registrado de una transacción (clave de idempotencia del reverso)."""
    fila = (
        conn.execute(
            text("""
            SELECT IdTransaccion
            FROM Transacciones.Transaccion WITH (UPDLOCK, HOLDLOCK)
            WHERE IdTransaccionRelacionada = :id AND TipoOperacion = 'Reverso'
        """),
            {"id": id_original},
        )
        .mappings()
        .first()
    )
    return dict(fila) if fila is not None else None


def cobros_de(conn: Connection, id_transaccion: int) -> list[int]:
    """Transacciones de cobro de comisión enlazadas a la operación (no exoneradas)."""
    return [
        int(i)
        for i in conn.execute(
            text("""
                SELECT IdTransaccionCobro
                FROM Transacciones.TransaccionComision
                WHERE IdTransaccion = :id AND IdTransaccionCobro IS NOT NULL
                ORDER BY IdTransaccionCobro
            """),
            {"id": id_transaccion},
        ).scalars()
    ]


def recibida_de(conn: Connection, id_enviada: int) -> trx.Fila | None:
    """Pata recibida de una transferencia ATM (enlazada a la enviada), bloqueada.

    Las transferencias de una sola transacción no la tienen: devuelve None.
    """
    id_recibida = conn.scalar(
        text("""
            SELECT IdTransaccion
            FROM Transacciones.Transaccion WITH (UPDLOCK, HOLDLOCK)
            WHERE IdTransaccionRelacionada = :id AND TipoOperacion = 'Normal'
              AND TipoTransaccion = 'Transferencia_Recibida'
        """),
        {"id": id_enviada},
    )
    if id_recibida is None:
        return None
    return trx.obtener_transaccion(conn, int(id_recibida), bloquear=True)
