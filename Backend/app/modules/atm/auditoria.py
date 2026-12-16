"""Auditoría de las operaciones de dinero del ATM (E0-05 B), lista para cuando se activen.

Las rutas de retiro, transferencia, reverso y depósito responden hoy «no habilitada».
Al activarlas, cada operación llama `confirmar_atm(...)` **dentro de su transacción**,
justo antes de confirmarla: el evento queda en la bandeja junto con la transacción
(o ninguno de los dos) y apunta a `Transacciones.Transaccion` con sus montos. La
prueba `test_auditoria_dinero.py` exige esa llamada en cuanto un servicio deje de
responder «no habilitada».
"""

from functools import partial
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import Connection

from app.core.security import audit
from app.core.security.auth import Usuario
from app.core.security.operador import auditar, encolar_evento
from app.modules.atm.session import SesionATM
from app.modules.atm.terminal_auth import TerminalAutenticado

# Auditoría de operaciones ATM: una excepción inesperada se registra como ERROR_INTERNO,
# nunca con el nombre de su clase.
auditar_atm = partial(auditar, codigo_generico=True)

OperacionATM = Literal["retiro", "transferencia", "reverso", "deposito"]

# Códigos del catálogo Auditoria.TipoEvento (migración 202611191400)
_EVENTO_ATM: dict[str, str] = {
    "retiro": "ATM_RETIRO",
    "transferencia": "ATM_TRANSFERENCIA",
    "reverso": "ATM_REVERSO",
    "deposito": "ATM_DEPOSITO",
}


def confirmar_atm(
    conn: Connection,
    operacion: OperacionATM,
    sesion: SesionATM,
    terminal: TerminalAutenticado,
    id_transaccion: int,
    *,
    origen: str = "",
    cambios: dict[str, Any] | None = None,
) -> None:
    """Evento de éxito de una operación de dinero del ATM en la bandeja, dentro de la
    transacción. Sin PAN, PIN ni números de cuenta: solo ids internos y montos."""
    encolar_evento(
        conn,
        codigo=_EVENTO_ATM[operacion],
        sujeto=f"atm:{terminal.codigo_atm}",
        organizacion=None,
        roles=[],
        agencia=None,
        sesion=sesion.jti,
        origen=origen,
        canal="ATM",
        tabla="Transacciones.Transaccion",
        id_objetivo=str(id_transaccion),
        descripcion=f"atm={terminal.codigo_atm} operacion={operacion} tarjeta={sesion.id_tarjeta}",
        cambios={"idAtm": sesion.id_atm, **(cambios or {})},
    )


# Eventos de acceso del canal y de consulta del personal: no tocan dinero, así que van
# en la bitácora de forma directa (best-effort, como los fallos de auditar()).
_TABLA_TERMINAL = "ATM.ATM"


def _codigo(exc: HTTPException) -> str:
    return (
        str(exc.detail.get("code", exc.status_code))
        if isinstance(exc.detail, dict)
        else str(exc.status_code)
    )


def _canal(
    accion: str,
    terminal: TerminalAutenticado,
    resultado: audit.Resultado,
    ip: str | None,
    detalle: str,
) -> None:
    """Sin PAN, PIN, bloques de PIN, credenciales ni tokens: solo terminal y motivo."""
    audit.registrar(
        audit.EventoAuditoria(
            accion=accion,
            tabla=_TABLA_TERMINAL,
            id_registro=None,
            resultado=resultado,
            usuario=terminal.audit_user_id,
            ip=ip,
            descripcion=f"atm={terminal.codigo_atm} {detalle}",
            canal="ATM",
            sujeto=f"atm:{terminal.codigo_atm}",
        )
    )


def auth_fallida(
    terminal: TerminalAutenticado, exc: HTTPException, ip: str | None
) -> None:
    """Tarjeta o PIN rechazados en el terminal; PIN_BLOQUEADO queda como bloqueo."""
    codigo = _codigo(exc)
    accion = "ATM_AUTH_BLOQUEO" if codigo == "PIN_BLOQUEADO" else "ATM_AUTH_FALLIDA"
    _canal(accion, terminal, "Fallido", ip, f"motivo={codigo}")


def cambio_pin(
    terminal: TerminalAutenticado, ip: str | None, fallo: HTTPException | None = None
) -> None:
    if fallo is None:
        _canal("ATM_CAMBIO_PIN", terminal, "Exitoso", ip, "operacion=cambio_pin")
    else:
        _canal(
            "ATM_CAMBIO_PIN",
            terminal,
            "Fallido",
            ip,
            f"operacion=cambio_pin motivo={_codigo(fallo)}",
        )


def consulta(usuario: Usuario, ip: str, recurso: str) -> None:
    """Lectura de terminales, gavetas, solicitudes o cuadres por el personal."""
    audit.registrar(
        audit.EventoAuditoria(
            accion="ATM_CONSULTA",
            tabla=_TABLA_TERMINAL,
            id_registro=None,
            resultado="Exitoso",
            usuario=None,
            ip=ip,
            descripcion=f"usuario={usuario.id_usuario} consulta={recurso}",
            roles=usuario.roles_texto(),
            sesion=getattr(usuario, "id_sesion", None),
            sujeto=usuario.id_usuario,
        )
    )
