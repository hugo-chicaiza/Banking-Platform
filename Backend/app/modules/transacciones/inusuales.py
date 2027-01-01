"""Operaciones que se salen del perfil del cliente (#845).

Una orden inusual no se ejecuta: queda en `Transacciones.OperacionInusual` con el saldo
reservado hasta que el cliente la confirme, la rechace o venza el plazo. Aquí están el
perfil, la regla y la retención; la salida está en `confirmacion_cliente`. Todo corre en la
transacción de quien llama, con el cliente y las cuentas ya bloqueados.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.database import entidad
from app.modules.aprobaciones.congelacion import congelar
from app.modules.caja.schemas import FechaHoraEc
from app.modules.cuentas import repository as cuentas_repo
from app.modules.cuentas import retenciones
from app.modules.notificaciones import eventos
from app.modules.parametros.general import valor, verificar_funcion
from app.modules.transacciones import idempotencia

FUNCION = "FUNCION_TRANSACCION_INUSUAL"
TABLA = "Transacciones.OperacionInusual"
MODULO = "TRANSACCION_INUSUAL"

_EVENTO_INUSUAL = {
    "Pendiente": "TRX_INUSUAL_RETENIDA",
    "Confirmada": "TRX_INUSUAL_CONFIRMADA",
    "Rechazada": "TRX_INUSUAL_RECHAZADA",
    "Expirada": "TRX_INUSUAL_EXPIRADA",
    "Fallida": "TRX_INUSUAL_FALLIDA",
}
_CENTAVO = Decimal("0.01")
_UN_DIA = timedelta(days=1)


class OperacionPendiente(CamelModel):
    """La orden se recibió y espera al cliente; todavía no hay transacción."""

    id_operacion: int
    estado: Literal["PendienteCliente"] = "PendienteCliente"
    vence: FechaHoraEc
    requiere_confirmacion_cliente: Literal[True] = True


@dataclass(frozen=True)
class Orden:
    """Operación ya validada y aprobada, tal como se ejecutaría."""

    id_cliente: int
    id_cuenta: int
    id_cuenta_destino: int
    id_canal: int
    tipo: str
    monto: Decimal
    comision: Decimal
    clave: str
    huella: bytes
    contenido: dict[str, Any]
    id_cajero: int
    id_jornada: int
    agencia: str
    id_solicitud: int | None
    fecha_hora: datetime


@dataclass(frozen=True)
class Configuracion:
    multiplo: Decimal
    ventana_dias: int
    minimo_historial: int
    monto_minimo: Decimal
    monto_sin_historial: Decimal
    cantidad_minima: int
    plazo_horas: int


@dataclass(frozen=True)
class Perfil:
    cantidad: int
    promedio: Decimal
    dias_activos: int  # tramos de 24 h, contados desde «ahora», con algún envío


@dataclass(frozen=True)
class Dia:
    """Lo enviado a terceros en las últimas 24 h y lo que aún espera al cliente."""

    monto: Decimal
    cantidad: int


def evento(estado: str) -> str:
    return _EVENTO_INUSUAL[estado]


def evento_retenida(pendiente: OperacionPendiente) -> tuple[str, str, str]:
    """Evento, tabla y registro con que se audita una orden retenida."""
    return evento("Pendiente"), TABLA, str(pendiente.id_operacion)


# --- Configuración -----------------------------------------------------------------


def _encendida(conn: Connection, fecha: date, agencia: str) -> bool:
    try:
        verificar_funcion(conn, FUNCION, fecha, agencia)
    except HTTPException as error:
        # Sin la fila, o apagada, la operación sigue como siempre.
        if error.status_code != 404:
            raise
        return False
    return True


def configuracion(conn: Connection, fecha: date) -> Configuracion:
    """Falla cerrada: con la función encendida, un valor ausente o inválido no deja pasar."""

    def importe(clave: str) -> Decimal:
        try:
            numero = Decimal(str(valor(conn, clave, fecha)))
        except (HTTPException, InvalidOperation) as error:
            raise _incompleta() from error
        if not numero.is_finite() or numero <= 0:
            raise _incompleta()
        return numero

    def entero(clave: str) -> int:
        numero = importe(clave)
        if numero != int(numero):
            raise _incompleta()
        return int(numero)

    config = Configuracion(
        multiplo=importe("TRX_INUSUAL_MULTIPLO"),
        ventana_dias=entero("TRX_INUSUAL_VENTANA_DIAS"),
        minimo_historial=entero("TRX_INUSUAL_MINIMO_HISTORIAL"),
        monto_minimo=importe("TRX_INUSUAL_MONTO_MINIMO"),
        monto_sin_historial=importe("TRX_INUSUAL_MONTO_SIN_HISTORIAL"),
        cantidad_minima=entero("TRX_INUSUAL_CANTIDAD_MINIMA"),
        plazo_horas=entero("TRX_INUSUAL_PLAZO_HORAS"),
    )
    if config.ventana_dias < 2:  # el último día no cuenta: no quedaría historial
        raise _incompleta()
    return config


def _incompleta() -> HTTPException:
    return problema(
        503,
        "CONFIGURACION_INCOMPLETA",
        "Los parámetros de operaciones inusuales faltan o son inválidos.",
    )


# --- Perfil y regla ----------------------------------------------------------------


def perfil(
    conn: Connection, id_cliente: int, ahora: datetime, ventana_dias: int
) -> Perfil:
    """Transferencias del cliente a terceros, desde todas sus cuentas, sin el último día."""
    fila = conn.execute(
        text("""
            SELECT COUNT(*) AS Cantidad, AVG(t.Monto) AS Promedio,
                   COUNT(DISTINCT DATEDIFF_BIG(MICROSECOND, CAST(:desde AS datetime2),
                       t.FechaHoraSistema) / CAST(86400000000 AS bigint)) AS Dias
            FROM Cuentas.Cuenta AS c
            JOIN Transacciones.Transaccion AS t ON t.IdCuenta = c.IdCuenta
            LEFT JOIN Cuentas.Cuenta AS d ON d.IdCuenta = t.IdCuentaDestino
            WHERE c.IdCliente = :cliente
              AND t.FechaHoraSistema >= :desde AND t.FechaHoraSistema < :hasta
              AND t.TipoTransaccion = 'Transferencia_Enviada'
              AND t.Estado = 'Completada' AND t.TipoOperacion = 'Normal'
              AND (d.IdCliente IS NULL OR d.IdCliente <> c.IdCliente)
        """),
        {
            "cliente": id_cliente,
            "desde": ahora - timedelta(days=ventana_dias),
            "hasta": ahora - _UN_DIA,
        },
    ).one()
    return Perfil(int(fila.Cantidad), Decimal(fila.Promedio or 0), int(fila.Dias))


def _limite(actual: Perfil, config: Configuracion) -> Decimal:
    if actual.cantidad < config.minimo_historial:
        limite = config.monto_sin_historial
    else:
        limite = max(config.multiplo * actual.promedio, config.monto_minimo)
    return limite.quantize(_CENTAVO, ROUND_DOWN)


def _limite_cantidad(actual: Perfil, config: Configuracion) -> int:
    """Envíos a terceros en 24 h que no se consultan al cliente."""
    limite = Decimal(config.cantidad_minima)
    if actual.cantidad >= config.minimo_historial:
        habitual = config.multiplo * actual.cantidad / actual.dias_activos
        limite = max(habitual, limite)
    return int(limite)  # trunca: para un conteo entero es el mismo límite


def _del_dia(conn: Connection, id_cliente: int, ahora: datetime) -> Dia:
    """Lo enviado a terceros en 24 h y lo que aún espera confirmación. Lo que el cliente ya
    confirmó no cuenta: no se le vuelve a preguntar por ello."""
    fila = conn.execute(
        text("""
            SELECT COALESCE(SUM(e.Monto), 0) AS Monto, COUNT(*) AS Cantidad
            FROM (
                SELECT t.Monto
                FROM Cuentas.Cuenta AS c
                JOIN Transacciones.Transaccion AS t ON t.IdCuenta = c.IdCuenta
                LEFT JOIN Cuentas.Cuenta AS d ON d.IdCuenta = t.IdCuentaDestino
                WHERE c.IdCliente = :cliente AND t.FechaHoraSistema >= :desde
                  AND t.TipoTransaccion = 'Transferencia_Enviada'
                  AND t.Estado = 'Completada' AND t.TipoOperacion = 'Normal'
                  AND (d.IdCliente IS NULL OR d.IdCliente <> c.IdCliente)
                  AND NOT EXISTS (SELECT 1 FROM Transacciones.OperacionInusual AS o
                                  WHERE o.IdTransaccion = t.IdTransaccion)
                UNION ALL
                SELECT o.Monto FROM Transacciones.OperacionInusual AS o
                WHERE o.IdCliente = :cliente AND o.Estado = 'Pendiente' AND o.Vence > :ahora
            ) AS e
        """),
        {"cliente": id_cliente, "desde": ahora - _UN_DIA, "ahora": ahora},
    ).one()
    return Dia(Decimal(fila.Monto), int(fila.Cantidad))


# --- Retención ---------------------------------------------------------------------


def retener(conn: Connection, orden: Orden) -> OperacionPendiente | None:
    """Reserva el saldo y deja la orden pendiente, o devuelve None si es habitual."""
    fecha = orden.fecha_hora.date()
    if not _encendida(conn, fecha, orden.agencia):
        return None
    if (
        cuentas_repo.obtener_titular_cuenta(conn, orden.id_cuenta_destino)
        == orden.id_cliente
    ):
        return None
    config = configuracion(conn, fecha)
    actual = perfil(conn, orden.id_cliente, orden.fecha_hora, config.ventana_dias)
    limite = _limite(actual, config)
    limite_cantidad = _limite_cantidad(actual, config)
    dia = _del_dia(conn, orden.id_cliente, orden.fecha_hora)
    acumulado = orden.monto + dia.monto
    cantidad_dia = dia.cantidad + 1  # con la orden actual
    if acumulado <= limite and cantidad_dia <= limite_cantidad:
        return None

    id_retencion = retenciones.crear_retencion(
        conn,
        retenciones.cuenta(conn, orden.id_cuenta),
        retenciones.Alta(
            tipo_retencion="Administrativa",
            monto=orden.monto + orden.comision,
            motivo="Operación pendiente de la confirmación del cliente",
            documento_referencia=orden.clave[:60],
        ),
        orden.id_cajero,
        # La clave de la retención es única en toda la base: lleva la entidad.
        clave=f"INUSUAL:{entidad.id_actual()}:{orden.id_canal}:{orden.clave}",
        modulo=MODULO,
    )
    vence = orden.fecha_hora + timedelta(hours=config.plazo_horas)
    contenido = congelar(orden.contenido | _importes(orden))
    id_operacion = conn.execute(
        text("""
            INSERT Transacciones.OperacionInusual (
                IdCliente, IdCuenta, IdCuentaDestino, IdCanal, TipoTransaccion, Monto,
                ComisionReservada, ClaveIdempotencia, Huella, Contenido, HashContenido,
                IdCajero, IdJornadaCaja, IdAgencia, IdSolicitud, PerfilCantidad,
                PerfilPromedio, Limite, Acumulado, CantidadDia, LimiteCantidad,
                Creada, Vence, IdRetencion
            )
            OUTPUT inserted.IdOperacion
            VALUES (
                :cliente, :cuenta, :destino, :canal, :tipo, :monto,
                :comision, :clave, :huella, :contenido, :hash,
                :cajero, :jornada, :agencia, :solicitud, :cantidad,
                :promedio, :limite, :acumulado, :cantidad_dia, :limite_cantidad,
                :creada, :vence, :retencion
            )
        """),
        {
            "cliente": orden.id_cliente,
            "cuenta": orden.id_cuenta,
            "destino": orden.id_cuenta_destino,
            "canal": orden.id_canal,
            "tipo": orden.tipo,
            "monto": orden.monto,
            "comision": orden.comision,
            "clave": orden.clave,
            "huella": orden.huella,
            "contenido": contenido.texto,
            "hash": contenido.huella,
            "cajero": orden.id_cajero,
            "jornada": orden.id_jornada,
            "agencia": orden.agencia,
            "solicitud": orden.id_solicitud,
            "cantidad": actual.cantidad,
            "promedio": actual.promedio.quantize(_CENTAVO, ROUND_HALF_UP),
            "limite": limite,
            "acumulado": acumulado,
            "cantidad_dia": cantidad_dia,
            "limite_cantidad": limite_cantidad,
            "creada": orden.fecha_hora,
            "vence": vence,
            "retencion": id_retencion,
        },
    ).scalar_one()
    eventos.operacion_por_confirmar(conn, id_operacion)
    return OperacionPendiente(id_operacion=id_operacion, vence=vence)


def _importes(orden: Orden) -> dict[str, Any]:
    return {
        "cuenta": orden.id_cuenta,
        "destino": orden.id_cuenta_destino,
        "monto": f"{orden.monto:.2f}",
        "comision": f"{orden.comision:.2f}",
    }


def recuperar(
    conn: Connection,
    id_canal: int,
    clave: str,
    huella: bytes,
    id_cajero: int,
    id_jornada: int,
) -> OperacionPendiente | None:
    """Repetición de una orden retenida. Se consulta también con la función apagada: la
    misma clave nunca se ejecuta por su cuenta."""
    fila = (
        conn.execute(
            text("""
            SELECT IdOperacion, Huella, IdCajero, IdJornadaCaja, Estado, Vence
            FROM Transacciones.OperacionInusual
            WHERE IdCanal = :canal AND ClaveIdempotencia = CONVERT(varchar(64), :clave)
        """),
            {"canal": id_canal, "clave": clave},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        return None
    if (
        bytes(fila["Huella"]) != huella
        or fila["IdCajero"] != id_cajero
        or fila["IdJornadaCaja"] != id_jornada
    ):
        raise idempotencia.reutilizada()
    if fila["Estado"] != "Pendiente":
        raise error_resuelta(fila["Estado"])
    return OperacionPendiente(id_operacion=fila["IdOperacion"], vence=fila["Vence"])


def error_resuelta(estado: str) -> HTTPException:
    codigo, detalle = {
        "Rechazada": (
            "OPERACION_RECHAZADA_POR_CLIENTE",
            "El cliente rechazó la operación.",
        ),
        "Expirada": (
            "OPERACION_EXPIRADA",
            "Venció el plazo para confirmar la operación.",
        ),
        "Fallida": (
            "OPERACION_NO_COMPLETADA",
            "La operación confirmada no se pudo completar.",
        ),
    }.get(estado, ("OPERACION_YA_CONFIRMADA", "El cliente ya confirmó la operación."))
    return problema(409, codigo, detalle)
