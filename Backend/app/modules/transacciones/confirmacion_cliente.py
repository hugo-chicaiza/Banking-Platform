"""Respuesta del cliente a una operación retenida (#845): confirmar, rechazar o vencer.

Son servicios internos: quien llama ya autenticó al cliente y pasa su identificador. Cada
uno abre su transacción y toma los bloqueos en el orden del núcleo: clientes, cuentas y al
final la fila de la operación. El estado y la reserva cambian juntos.
"""

import logging
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Connection, CursorResult, text

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.security.identidad_auditoria import SUJETO_SISTEMA
from app.core.security.operador import encolar_evento
from app.core.tareas.ejecutor import Conteo
from app.modules.caja.schemas import Comprobante
from app.modules.clientes import repository as clientes_repo
from app.modules.cuentas import repository as cuentas_repo
from app.modules.cuentas import retenciones
from app.modules.notificaciones import eventos
from app.modules.transacciones import idempotencia, inusuales, nucleo, repository

logger = logging.getLogger(__name__)

Fila = dict[str, Any]


class _FalloNegocio(Exception):
    """La operación no se puede ejecutar: se revierte y se cierra en otra transacción."""

    def __init__(self, error: HTTPException) -> None:
        super().__init__(error.status_code)
        self.error = error


def confirmar(
    conn: Connection, id_operacion: int, id_cliente: int, *, ip: str = ""
) -> Comprobante:
    """Ejecuta la operación una sola vez. Repetir la confirmación devuelve su comprobante."""
    comprobante: Comprobante | None = None
    try:
        with conn.begin():
            operacion, ahora = _tomar(conn, id_operacion, id_cliente, confirma=True)
            if operacion["Estado"] == "Confirmada":
                return _comprobante_guardado(conn, operacion)
            if operacion["Estado"] != "Pendiente":
                raise inusuales.error_resuelta(operacion["Estado"])
            if operacion["Vence"] <= ahora:
                _cerrar(conn, operacion, "Expirada", ahora, del_cliente=True, ip=ip)
            else:
                comprobante = _ejecutar(conn, operacion, ahora, ip)
    except _FalloNegocio as fallo:
        _registrar_fallo(conn, id_operacion, fallo.error, ip)
        raise fallo.error from None
    if comprobante is None:
        raise inusuales.error_resuelta("Expirada")
    return comprobante


def rechazar(
    conn: Connection, id_operacion: int, id_cliente: int, *, ip: str = ""
) -> None:
    with conn.begin():
        operacion, ahora = _tomar(conn, id_operacion, id_cliente)
        if operacion["Estado"] == "Rechazada":
            return
        if operacion["Estado"] != "Pendiente":
            raise inusuales.error_resuelta(operacion["Estado"])
        vencida = operacion["Vence"] <= ahora
        _cerrar(
            conn,
            operacion,
            "Expirada" if vencida else "Rechazada",
            ahora,
            del_cliente=True,
            ip=ip,
        )
    if vencida:
        raise inusuales.error_resuelta("Expirada")


def vencer(conn: Connection, id_operacion: int) -> bool:
    """Cierra la operación si su plazo terminó. Falso si otro la resolvió antes."""
    with conn.begin():
        operacion, ahora = _tomar(conn, id_operacion)
        if operacion["Estado"] != "Pendiente" or operacion["Vence"] > ahora:
            return False
        _cerrar(conn, operacion, "Expirada", ahora)
        return True


def vencer_pendientes() -> Conteo:
    """Tarea TRX_VENCER_INUSUALES. Una transacción por operación: un fallo no detiene a las
    demás y se reintenta en el siguiente ciclo."""
    engine = get_engine("cooperativa")
    conteo = Conteo()
    with engine.connect() as conn:
        candidatas = conn.scalars(
            text("""
            SELECT IdOperacion FROM Transacciones.OperacionInusual
            WHERE Estado = 'Pendiente' AND Vence <= :ahora
            ORDER BY Vence, IdOperacion
        """),
            {"ahora": nucleo.reloj(conn)},
        ).all()
    for id_operacion in candidatas:
        conteo.procesados += 1
        try:
            with engine.connect() as conn:
                conteo.modificados += vencer(conn, id_operacion)
        except Exception as error:  # noqa: BLE001 - se cuenta y se reintenta
            conteo.errores += 1
            logger.error(
                "operación por confirmar %s no se pudo vencer tipo=%s",
                id_operacion,
                type(error).__name__,
            )
    return conteo


# --- Comunes -----------------------------------------------------------------------


def _identificar(conn: Connection, id_operacion: int) -> Fila:
    """Lo que hace falta para saber qué bloquear; no cambia después de crearse."""
    return _una(
        conn.execute(
            text("""
            SELECT IdCliente, IdCuenta, IdCuentaDestino, IdCanal, ClaveIdempotencia
            FROM Transacciones.OperacionInusual
            WHERE IdOperacion = :id
        """),
            {"id": id_operacion},
        )
    )


def _bloquear(conn: Connection, id_operacion: int) -> Fila:
    return _una(
        conn.execute(
            text("""
            SELECT IdOperacion, IdCliente, IdCuenta, IdCuentaDestino, IdCanal,
                   TipoTransaccion, Monto, ComisionReservada, ClaveIdempotencia, Huella,
                   Contenido, HashContenido, IdCajero, IdJornadaCaja, IdAgencia,
                   IdSolicitud, Estado, Vence, IdRetencion, IdTransaccion
            FROM Transacciones.OperacionInusual WITH (UPDLOCK, HOLDLOCK)
            WHERE IdOperacion = :id
        """),
            {"id": id_operacion},
        )
    )


def _una(resultado: CursorResult[Any]) -> Fila:
    fila = resultado.mappings().one_or_none()
    if fila is None:
        raise _no_encontrada()
    return dict(fila)


def _no_encontrada() -> HTTPException:
    return problema(404, "OPERACION_NO_ENCONTRADA", "La operación no existe.")


def _tomar(
    conn: Connection,
    id_operacion: int,
    id_cliente: int | None = None,
    *,
    confirma: bool = False,
) -> tuple[Fila, datetime]:
    """Bloquea clientes, cuentas y operación, y lee la hora ya con los bloqueos.

    La de otro cliente responde igual que una que no existe.
    """
    previa = _identificar(conn, id_operacion)
    if id_cliente is not None and previa["IdCliente"] != id_cliente:
        raise _no_encontrada()
    if confirma:
        # El núcleo empieza por la clave: se toma antes para no cruzarse con el cajero que
        # repite la misma orden.
        repository.buscar_por_clave(
            conn, previa["IdCanal"], previa["ClaveIdempotencia"]
        )
    cuentas = sorted({previa["IdCuenta"], previa["IdCuentaDestino"]})
    titulares = {cuentas_repo.obtener_titular_cuenta(conn, id_) for id_ in cuentas}
    for titular in sorted(id_ for id_ in titulares if id_ is not None):
        clientes_repo.bloquear_cliente(conn, titular)
    for id_ in cuentas:
        repository.obtener_cuenta(conn, id_)
    return _bloquear(conn, id_operacion), nucleo.reloj(conn)


def _ejecutar(
    conn: Connection, operacion: Fila, ahora: datetime, ip: str
) -> Comprobante:
    from app.modules.caja import confirmacion_transferencia

    try:
        # Libera la reserva para que el débito la use; si algo falla, todo se revierte.
        cuenta, retencion = _reserva(conn, operacion)
        retenciones.ejecutar_retencion(
            conn,
            cuenta,
            retencion,
            operacion["IdCajero"],
            "El cliente confirmó la operación",
            clave=f"{retencion['ClaveEvento']}:FIN",
            modulo=inusuales.MODULO,
        )
        comprobante = confirmacion_transferencia.ejecutar(conn, operacion, ip)
    except HTTPException as error:
        if error.status_code >= 500:
            raise
        raise _FalloNegocio(error) from error
    _marcar(
        conn, operacion, "Confirmada", ahora, transaccion=comprobante.id_transaccion
    )
    return comprobante


def _registrar_fallo(
    conn: Connection, id_operacion: int, error: HTTPException, ip: str
) -> None:
    detalle = error.detail
    codigo = detalle.get("code") if isinstance(detalle, dict) else None
    with conn.begin():
        operacion, ahora = _tomar(conn, id_operacion)
        if operacion["Estado"] == "Pendiente":
            _cerrar(
                conn,
                operacion,
                "Fallida",
                ahora,
                codigo=str(codigo or error.status_code)[:60],
                del_cliente=True,
                ip=ip,
            )


def _cerrar(
    conn: Connection,
    operacion: Fila,
    estado: str,
    ahora: datetime,
    *,
    codigo: str | None = None,
    del_cliente: bool = False,
    ip: str = "",
) -> None:
    """Marca la operación sin ejecutarla y devuelve la reserva al disponible.

    `del_cliente`: el cierre responde a una petición suya; si no, lo hace la tarea.
    """
    cuenta, retencion = _reserva(conn, operacion)
    retenciones.liberar_retencion(
        conn,
        cuenta,
        retencion,
        operacion["IdCajero"],
        "La operación no se ejecutó",
        clave=f"{retencion['ClaveEvento']}:FIN",
        modulo=inusuales.MODULO,
    )
    _marcar(conn, operacion, estado, ahora, codigo=codigo)
    encolar_evento(
        conn,
        codigo=inusuales.evento(estado),
        sujeto=f"cliente:{operacion['IdCliente']}" if del_cliente else SUJETO_SISTEMA,
        organizacion=None,
        roles=["CLIENTE"] if del_cliente else [],
        agencia=operacion["IdAgencia"],
        sesion="",
        origen=ip,
        canal="API" if del_cliente else "TAREA",
        tabla=inusuales.TABLA,
        id_objetivo=str(operacion["IdOperacion"]),
        descripcion=f"operacion={operacion['IdOperacion']}"
        + (f" motivo={codigo}" if codigo else ""),
    )
    eventos.operacion_no_completada(conn, operacion["IdOperacion"])


def _reserva(conn: Connection, operacion: Fila) -> tuple[Fila, Fila]:
    return (
        retenciones.cuenta(conn, operacion["IdCuenta"]),
        retenciones.retencion(conn, operacion["IdRetencion"], operacion["IdCuenta"]),
    )


def _marcar(
    conn: Connection,
    operacion: Fila,
    estado: str,
    ahora: datetime,
    *,
    codigo: str | None = None,
    transaccion: int | None = None,
) -> None:
    cambiadas = conn.execute(
        text("""
            UPDATE Transacciones.OperacionInusual
            SET Estado = :estado, Resuelta = :ahora, CodigoFallo = :codigo,
                IdTransaccion = :transaccion
            WHERE IdOperacion = :id AND Estado = 'Pendiente'
        """),
        {
            "estado": estado,
            "ahora": ahora,
            "codigo": codigo,
            "transaccion": transaccion,
            "id": operacion["IdOperacion"],
        },
    ).rowcount
    if cambiadas != 1:
        raise RuntimeError("La operación cambió de estado bajo bloqueo.")


def _comprobante_guardado(conn: Connection, operacion: Fila) -> Comprobante:
    contenido = idempotencia.recuperar(
        conn, operacion["IdTransaccion"], bytes(operacion["Huella"])
    )
    if contenido is None:
        raise RuntimeError("La operación confirmada no tiene comprobante.")
    return Comprobante.model_validate_json(contenido)
