"""Usuario y agencia que llevan todos los eventos de la bitácora.

Cada evento de una persona debe saber quién lo hizo y desde qué agencia. El usuario es el
`UsuarioID` de Organizacion.Usuarios (la persona llega con el id de WorkOS, su `KeyUsuario`).
La agencia es, en este orden: la agencia en la que opera en ese momento (si quien escribe
el evento la conoce), la que tiene asignada y, si no tiene, la Matriz. Un administrador
sin agencia seleccionada queda así en su Matriz y no en blanco.

Los eventos sin persona (tareas del sistema, intentos sin sesión) no se completan:
atribuirlos a una agencia sería falso.
"""

import logging
import time
from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database.db import get_engine

logger = logging.getLogger(__name__)

_VIGENCIA_MATRIZ = 300.0
_matriz: tuple[float, str | None] | None = None


def _codigo(agencia_id: object) -> str | None:
    """AgenciaID es int en Organizacion.Usuarios y char(3) en Organizacion.Agencia."""
    if isinstance(agencia_id, int) and 0 < agencia_id < 1000:
        return f"{agencia_id:03d}"
    return None


def codigo_matriz() -> str | None:
    """Código de la Matriz activa. Se guarda unos minutos: casi nunca cambia y se pide
    en cada evento sin agencia."""
    global _matriz
    ahora = time.monotonic()
    if _matriz is not None and ahora - _matriz[0] < _VIGENCIA_MATRIZ:
        return _matriz[1]
    try:
        with get_engine("cooperativa").connect() as conn:
            valor = conn.execute(
                text(
                    "SELECT TOP 1 RTRIM(IdAgencia) FROM Organizacion.Agencia "
                    "WHERE TipoAgencia = 'Matriz' AND Estado = 'A' ORDER BY IdAgencia"
                )
            ).scalar()
    except SQLAlchemyError as exc:
        logger.warning(
            "auditoria: no se pudo leer la matriz tipo=%s", type(exc).__name__
        )
        return _matriz[1] if _matriz else None
    codigo = str(valor) if valor else None
    _matriz = (ahora, codigo)
    return codigo


def _olvidar_matriz() -> None:
    """Para las pruebas."""
    global _matriz
    _matriz = None


def agencia_operativa(usuario: Any) -> str | None:
    """La agencia en la que opera la persona ahora (la de su sesión). Si no se puede
    leer, None: `completar` pone la asignada o la Matriz."""
    try:
        valor = usuario.agencia()
    except Exception:  # noqa: BLE001 - la auditoría no debe fallar por esto
        return None
    return valor if isinstance(valor, str) else None


def interno_de(usuario: Any) -> int | None:
    """UsuarioID de la persona; None si no se puede leer."""
    try:
        valor = usuario.interno()
    except Exception:  # noqa: BLE001
        return None
    return valor if isinstance(valor, int) else None


def completar(
    conn: Connection,
    usuario: int | None,
    sujeto: str | None,
    agencia: str | None,
) -> tuple[int | None, str | None]:
    """(UsuarioID, agencia) del evento con lo que falte. `sujeto` es el id de WorkOS.

    Nunca falla: si la base no responde, el evento se guarda con lo que traía; perderlo
    sería peor que guardarlo incompleto."""
    if usuario is None and not sujeto:
        return None, agencia
    asignada: str | None = None
    try:
        if usuario is None:
            fila = conn.execute(
                text(
                    "SELECT UsuarioID, AgenciaID FROM Organizacion.Usuarios "
                    "WHERE KeyUsuario = :sujeto"
                ),
                {"sujeto": sujeto},
            ).first()
        else:
            fila = conn.execute(
                text(
                    "SELECT UsuarioID, AgenciaID FROM Organizacion.Usuarios "
                    "WHERE UsuarioID = :id"
                ),
                {"id": usuario},
            ).first()
        if fila is not None:
            usuario = int(fila[0]) if usuario is None else usuario
            asignada = _codigo(fila[1])
    except SQLAlchemyError as exc:
        logger.warning(
            "auditoria: no se pudo completar el usuario tipo=%s", type(exc).__name__
        )
    return usuario, agencia or asignada or codigo_matriz()
