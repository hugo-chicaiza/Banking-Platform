"""Usuario y agencia que llevan todos los eventos de la bitácora.

Cada evento de una persona debe saber quién lo hizo y desde qué agencia. El usuario es el
`UsuarioID` de Organizacion.Usuarios (la persona llega con el id de WorkOS, su `KeyUsuario`).
La agencia es, en este orden: la agencia en la que opera en ese momento (si quien escribe
el evento la conoce), la que tiene asignada y, si no tiene, la Matriz. Un administrador
sin agencia seleccionada queda así en su Matriz y no en blanco.

Las tareas y procesos automáticos van como `sys`. Los intentos sin sesión no se completan:
atribuirlos a una persona o a una agencia sería falso.
"""

import logging
import time

from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database.db import get_engine
from app.core.database.entidad import EntidadNoResuelta, RegistroNoDisponible, id_actual

logger = logging.getLogger(__name__)

# Eventos de las tareas y procesos automáticos: su UsuarioID es el de `sys`
# (Organizacion.Usuarios, Inactivo, sin sesión) y su agencia, la Matriz
SUJETO_SISTEMA = "sys"
_VIGENCIA_MATRIZ = 300.0
_matrices: dict[int, tuple[float, str | None]] = {}


def _codigo(agencia_id: object) -> str | None:
    """AgenciaID es int en Organizacion.Usuarios y char(3) en Organizacion.Agencia."""
    if isinstance(agencia_id, int) and 0 < agencia_id < 1000:
        return f"{agencia_id:03d}"
    return None


def codigo_matriz() -> str | None:
    """Código de la Matriz activa. Se guarda unos minutos: casi nunca cambia y se pide
    en cada evento sin agencia."""
    try:
        id_entidad = id_actual()
    except (EntidadNoResuelta, RegistroNoDisponible):
        return None
    ahora = time.monotonic()
    anterior = _matrices.get(id_entidad)
    if anterior is not None and ahora - anterior[0] < _VIGENCIA_MATRIZ:
        return anterior[1]
    try:
        with get_engine("cooperativa").connect() as conn:
            valor = conn.execute(
                text(
                    "SELECT TOP 1 RTRIM(IdAgencia) FROM Organizacion.Agencia "
                    "WHERE IdEntidad = :entidad AND TipoAgencia = 'Matriz' "
                    "AND Estado = 'A' ORDER BY IdAgencia"
                ),
                {"entidad": id_entidad},
            ).scalar()
    except SQLAlchemyError as exc:
        logger.warning(
            "auditoria: no se pudo leer la matriz tipo=%s", type(exc).__name__
        )
        return anterior[1] if anterior else None
    codigo = str(valor) if valor else None
    _matrices[id_entidad] = (ahora, codigo)
    return codigo


def _hash_sesion(sesion: str | None) -> bytes | None:
    if not sesion:
        return None
    # Misma clave que guarda el contexto de agencia de la sesión; importación diferida
    # porque auth depende de core y no al revés al cargar
    from app.modules.auth.agencias import hash_sesion

    return hash_sesion(sesion)


def _olvidar_matriz() -> None:
    """Para las pruebas."""
    _matrices.clear()


def completar(
    conn: Connection,
    usuario: int | None,
    sujeto: str | None,
    agencia: str | None,
    sesion: str | None = None,
) -> tuple[int | None, str | None]:
    """(UsuarioID, agencia) del evento con lo que falte. `sujeto` es el id de WorkOS
    (o `SUJETO_SISTEMA`); `sesion`, el id de la sesión, para leer la agencia en que opera.

    Una sola consulta por evento, sobre índices únicos (KeyUsuario o UsuarioID) y la clave
    del contexto de sesión; sin abrir otras conexiones. Nunca falla: si la base no
    responde, el evento se guarda con lo que traía; perderlo sería peor."""
    if usuario is None and not sujeto:
        return None, agencia
    asignada = operativa = None
    try:
        fila = conn.execute(
            text(
                "SELECT u.UsuarioID, u.AgenciaID, RTRIM(c.IdAgencia) "
                "FROM Organizacion.Usuarios AS u "
                "LEFT JOIN Seguridad.ContextoAgenciaSesion AS c "
                "  ON c.IdSesionHash = :sesion AND c.UsuarioID = u.UsuarioID "
                "  AND c.ExpiraUTC > SYSUTCDATETIME() "
                "WHERE (:usuario IS NOT NULL AND u.UsuarioID = :usuario) "
                "   OR (:usuario IS NULL AND u.KeyUsuario = :sujeto)"
            ),
            {"usuario": usuario, "sujeto": sujeto, "sesion": _hash_sesion(sesion)},
        ).first()
        if fila is not None:
            usuario = int(fila[0]) if usuario is None else usuario
            asignada, operativa = _codigo(fila[1]), fila[2] or None
    except SQLAlchemyError as exc:
        logger.warning(
            "auditoria: no se pudo completar el usuario tipo=%s", type(exc).__name__
        )
    return usuario, agencia or operativa or asignada or codigo_matriz()
