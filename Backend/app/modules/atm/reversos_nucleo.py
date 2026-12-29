"""E10-01: reverso iniciado por el terminal (MTI 0400) sobre el motor contable.

Un reverso de ATM nace de un retiro que el terminal no pudo entregar (falla del
dispensador, tiempo de espera, efectivo no retirado). En una sola transacción:
transacción espejo enlazada a la original, movimiento contrario de la cuenta, comisión
devuelta con su propio espejo y asiento espejo (`reversar_asientos_transaccion`, E4-01).
La original queda `Reversada`.
- Una transferencia ATM son dos transacciones (enviada y recibida): el reverso espeja el
  par como una unidad, con el asiento de la enviada y un solo comprobante.

Reglas por defecto (ver docs/E10-dudas.md; todas ajustables):
- La clave de idempotencia es la transacción original: repetir el reverso devuelve el mismo
  comprobante (200 + Idempotent-Replay) y nunca crea un segundo espejo.
- Solo se reversa un retiro Normal y Completado del mismo terminal, la misma tarjeta y una
  cuenta de la sesión, dentro de `VENTANA_MINUTOS`. Cualquier otro caso es 404 o 409.
- Las gavetas NO se tocan: `GavetaMovimiento` no tiene un tipo de movimiento de reposición
  (solo RETIRO, ABASTECIMIENTO, DESCARGA, RETRACT y AJUSTE_*). Las piezas que nunca salieron o
  quedaron retenidas se regularizan en el cuadre del cajero con un AJUSTE con doble custodia.
- Un reverso no se bloquea por el estado actual del terminal ni de la cuenta.
"""

from datetime import datetime
from decimal import Decimal
from secrets import token_hex

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, Money
from app.modules.atm import repository, saldo_repository
from app.modules.atm import reversos_repository as repo
from app.modules.atm.auditoria import auditar_atm
from app.modules.atm.retiros_nucleo import usuario_terminal
from app.modules.atm.schemas import AtmReversoRequest
from app.modules.atm.session import SesionATM
from app.modules.atm.terminal_auth import TerminalAutenticado, revalidar_terminal
from app.modules.contabilidad.asientos import (
    ErrorContable,
    reversar_asientos_transaccion,
)
from app.modules.parametros.general import verificar_funcion
from app.modules.transacciones import nucleo
from app.modules.transacciones import repository as trx
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)

FUNCION = "FUNCION_ATM_REVERSO"
EVENTO = "ATM_REVERSO"
VENTANA_MINUTOS = 30
_OPUESTO = {"C": "D", "D": "C"}
_PREFIJO_REVERSO = "REV"
ENVIO = "Transferencia_Enviada"
_REVERSABLES = ("Retiro", ENVIO)


class ComprobanteReverso(CamelModel):
    id_transaccion: int
    numero_comprobante: str
    tipo_transaccion: str = "Reverso"
    estado: str
    codigo_respuesta: str
    monto: Money
    comision: Money
    saldo_disponible: Money
    fecha_hora_sistema: datetime


def _no_reversable():
    return problema(
        409, "TRANSACCION_NO_REVERSABLE", "La transacción no se puede reversar."
    )


def _no_encontrada():
    return problema(404, "TRANSACCION_NO_ENCONTRADA", "La transacción no existe.")


def _validar_original(
    original: trx.Fila | None, sesion: SesionATM, ahora: datetime
) -> trx.Fila:
    """404 si no es de esta sesión (no revela la existencia); 409 si no es reversable."""
    if (
        original is None
        or original["IdTerminal"] != sesion.id_atm
        or original["IdTarjeta"] != sesion.id_tarjeta
        or original["IdCuenta"] not in sesion.cuentas
    ):
        raise _no_encontrada()
    if (
        original["TipoOperacion"] != "Normal"
        or original["TipoTransaccion"] not in _REVERSABLES
    ):
        raise _no_reversable()
    if original["Estado"] != "Completada":
        raise _no_reversable()
    hecha = original["FechaHoraSistema"]
    if not isinstance(hecha, datetime):
        raise _no_reversable()
    if (ahora - hecha).total_seconds() > VENTANA_MINUTOS * 60:
        raise problema(
            409,
            "REVERSO_FUERA_DE_PLAZO",
            "El plazo para reversar desde el terminal terminó.",
        )
    return original


def _espejo(
    conn: Connection,
    original: trx.Fila,
    *,
    ahora: datetime,
    id_fecha: int,
    ip: str,
    actor: int,
    motivo: str,
    con_asiento: bool = True,
) -> tuple[int, int]:
    """Registra el reverso de una transacción. Devuelve (id_reverso, id_asiento).

    `con_asiento=False` es la pata recibida de una transferencia: su asiento es el de la
    enviada, que se reversa una sola vez; devuelve id_asiento 0.
    """
    heredado = repo.datos_numeracion(conn, original["IdTransaccion"])
    if heredado is None:
        raise _no_reversable()
    movimientos = trx.movimientos_de_transaccion(conn, original["IdTransaccion"])
    if not movimientos:
        raise _no_reversable()
    numeracion = numerar_transaccion(
        conn, ahora, _PREFIJO_REVERSO, str(heredado["CodigoProcesamiento"]).strip()
    )
    registro_unico = ""
    for _ in range(5):
        candidato = token_hex(6).upper()
        if trx.buscar_por_registro_unico(conn, candidato) is None:
            registro_unico = candidato
            break
    if not registro_unico:
        raise problema(
            503,
            "NUMERACION_NO_DISPONIBLE",
            "No se pudo emitir el registro institucional.",
        )
    monto = Decimal(str(original["Monto"]))
    id_reverso = trx.insertar_transaccion(
        conn,
        {
            "numero_comprobante": numeracion.numero_comprobante,
            "secuencial": numeracion.secuencial,
            "registro_unico": registro_unico,
            "numero_autorizacion": numeracion.numero_autorizacion,
            "mti": "0400",
            "codigo_procesamiento": numeracion.codigo_procesamiento,
            "stan": numeracion.stan,
            "rrn": numeracion.rrn,
            "tipo_operacion": "Reverso",
            "tipo_transaccion": original["TipoTransaccion"],
            "id_cuenta": original["IdCuenta"],
            "id_cuenta_destino": original["IdCuentaDestino"],
            "id_canal": original["IdCanal"],
            "id_agencia": original["IdAgencia"],
            "id_jornada": None,
            "id_relacionada": original["IdTransaccion"],
            "monto": monto,
            "codigo_pais": str(heredado["CodigoPaisOrigen"]).strip(),
            "codigo_respuesta": "00",
            "ip": ip or None,
            "estado": "Completada",
            "creado_por": actor,
            "id_fecha_contable": id_fecha,
            "fecha_hora": ahora,
            "id_tarjeta": original["IdTarjeta"],
            "id_atm": original["IdTerminal"],
        },
    )
    for m in movimientos:
        trx.aplicar_movimiento_cuenta(
            conn,
            id_reverso,
            m["IdCuenta"],
            _OPUESTO[str(m["TipoMovimiento"]).strip()],
            m["RolCuenta"],
            Decimal(str(m["Monto"])),
            id_fecha,
        )
    id_asiento = 0
    if con_asiento:
        try:
            asientos = reversar_asientos_transaccion(
                conn, original["IdTransaccion"], id_reverso, motivo, actor=actor
            )
        except ErrorContable as error:
            raise problema(
                409,
                "CONTABILIZACION_REVERSO_RECHAZADA",
                "No se pudo contabilizar el reverso.",
            ) from error
        id_asiento = asientos[0]
    _confirmar_reversada(conn, original["IdTransaccion"])
    return id_reverso, id_asiento


def _confirmar_reversada(conn: Connection, id_original: int) -> None:
    """El trigger trg_Transaccion_Reglas ya marca la original como Reversada al insertar
    el reverso: marcar_reversada no encuentra nada que cambiar y no es un doble reverso.
    """
    if trx.marcar_reversada(conn, id_original):
        return
    actual = trx.obtener_transaccion(conn, id_original, bloquear=True)
    if actual is None or actual["Estado"] != "Reversada":
        raise problema(
            409, "TRANSACCION_YA_REVERSADA", "La transacción ya tiene reverso."
        )


def _comprobante(
    conn: Connection, id_reverso: int, comision: Decimal
) -> ComprobanteReverso:
    fila = trx.obtener_transaccion(conn, id_reverso)
    if fila is None:
        raise RuntimeError("El reverso no se encontró tras registrarlo.")
    return ComprobanteReverso(
        id_transaccion=id_reverso,
        numero_comprobante=str(fila["NumeroComprobante"]).strip(),
        estado=fila["Estado"],
        codigo_respuesta=str(fila["CodigoRespuesta"]).strip(),
        monto=Decimal(str(fila["Monto"])),
        comision=comision,
        saldo_disponible=Decimal(str(trx.saldo_disponible(conn, fila["IdCuenta"]))),
        fecha_hora_sistema=fila["FechaHoraSistema"],
    )


def reversar_retiro(
    conn: Connection,
    sesion: SesionATM,
    terminal: TerminalAutenticado,
    entrada: AtmReversoRequest,
    ip: str,
) -> tuple[ComprobanteReverso, bool]:
    """Reverso completo. Devuelve (comprobante, es_repeticion)."""
    revalidar_terminal(terminal)
    usuario = usuario_terminal(terminal, sesion)
    actor = terminal.audit_user_id
    with auditar_atm(  # noqa: SIM117 -- la auditoría envuelve a la transacción
        EVENTO,
        "Transacciones.Transaccion",
        usuario,
        ip,
        f"atm={sesion.id_atm} original={entrada.id_transaccion} motivo={entrada.motivo}",
    ) as registro:
        with conn.begin():
            ahora = nucleo.reloj(conn)
            verificar_funcion(conn, FUNCION, ahora.date(), None)
            saldo_repository.bloquear_contexto(conn, sesion.id_atm, sesion.id_tarjeta)
            atm = repository.obtener_atm_por_id(conn, sesion.id_atm)
            if atm is None:
                raise problema(
                    403, "TERMINAL_NO_AUTORIZADO", "El terminal no permite operar."
                )
            if not bloquear_numeracion(conn):
                raise problema(
                    503,
                    "NUMERACION_NO_DISPONIBLE",
                    "No se pudo reservar el consecutivo.",
                )
            original = repo.leer_original(conn, entrada.id_transaccion)
            previo = repo.reverso_de(conn, entrada.id_transaccion) if original else None
            if previo is not None:
                # Idempotencia por original: mismo comprobante, sin escribir nada.
                _validar_misma_sesion(original, sesion)
                registro.id_registro = str(previo["IdTransaccion"])
                return _comprobante(
                    conn,
                    previo["IdTransaccion"],
                    _comision_devuelta(conn, entrada.id_transaccion),
                ), True
            original = _validar_original(original, sesion, ahora)
            id_fecha = nucleo.fijar_fecha_contable(conn, ahora)
            motivo = f"Reverso ATM {entrada.motivo}"
            recibida = (
                repo.recibida_de(conn, original["IdTransaccion"])
                if original["TipoTransaccion"] == ENVIO
                else None
            )
            if recibida is not None:
                _validar_recibida(conn, original, recibida)
            # Cobros primero (orden fijo): cada uno con su propio espejo y asiento.
            comision = Decimal(0)
            for pata, propia in ((original, True), (recibida, False)):
                if pata is None:
                    continue
                for id_cobro in repo.cobros_de(conn, pata["IdTransaccion"]):
                    cobro = trx.obtener_transaccion(conn, id_cobro, bloquear=True)
                    if cobro is None or cobro["Estado"] != "Completada":
                        raise _no_reversable()
                    _espejo(
                        conn,
                        cobro,
                        ahora=ahora,
                        id_fecha=id_fecha,
                        ip=ip,
                        actor=actor,
                        motivo=motivo,
                    )
                    if propia:
                        comision += Decimal(str(cobro["Monto"]))
            id_reverso_recibida: int | None = None
            if recibida is not None:
                id_reverso_recibida, _ = _espejo(
                    conn,
                    recibida,
                    ahora=ahora,
                    id_fecha=id_fecha,
                    ip=ip,
                    actor=actor,
                    motivo=motivo,
                    con_asiento=False,
                )
            id_reverso, id_asiento = _espejo(
                conn,
                original,
                ahora=ahora,
                id_fecha=id_fecha,
                ip=ip,
                actor=actor,
                motivo=motivo,
            )
            registro.id_registro = str(id_reverso)
            registro.confirmar(
                conn,
                cambios={
                    "original": entrada.id_transaccion,
                    "motivo": entrada.motivo,
                    "idAsientoContable": id_asiento,
                    **(
                        {"idReversoRecibida": id_reverso_recibida}
                        if id_reverso_recibida is not None
                        else {}
                    ),
                },
            )
            return _comprobante(conn, id_reverso, comision), False


def _validar_recibida(conn: Connection, enviada: trx.Fila, recibida: trx.Fila) -> None:
    """La pata recibida debe estar íntegra y el destino debe poder devolver el monto."""
    esperada = (
        "Completada",
        enviada["IdCuentaDestino"],
        Decimal(str(enviada["Monto"])),
    )
    real = (recibida["Estado"], recibida["IdCuenta"], Decimal(str(recibida["Monto"])))
    if real != esperada:
        raise _no_reversable()
    if Decimal(str(trx.saldo_disponible(conn, recibida["IdCuenta"]))) < Decimal(
        str(recibida["Monto"])
    ):
        raise problema(
            409,
            "REVERSO_SALDO_DESTINO_INSUFICIENTE",
            "La cuenta destino ya no tiene el monto para devolverlo.",
        )


def _validar_misma_sesion(original: trx.Fila | None, sesion: SesionATM) -> None:
    if (
        original is None
        or original["IdTerminal"] != sesion.id_atm
        or original["IdTarjeta"] != sesion.id_tarjeta
        or original["IdCuenta"] not in sesion.cuentas
    ):
        raise _no_encontrada()


def _comision_devuelta(conn: Connection, id_original: int) -> Decimal:
    """Comisión que devolvió un reverso ya registrado (para repetir su comprobante)."""
    total = Decimal(0)
    for id_cobro in repo.cobros_de(conn, id_original):
        cobro = trx.obtener_transaccion(conn, id_cobro)
        if cobro is not None:
            total += Decimal(str(cobro["Monto"]))
    return total
