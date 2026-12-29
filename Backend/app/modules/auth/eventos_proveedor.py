"""Eventos de WorkOS sobre el acceso del personal (NOT-L3.1, ASVS 6.3.5 y 6.3.7).

La página de ingreso es de WorkOS: los intentos fallidos y los cambios de factor ocurren
allá y aquí solo se conocen al leer su API de eventos. Cada evento se guarda una vez en
Seguridad.EventoPersonal y en la bitácora, en la misma transacción. Después:

- un cambio de factor o de clave, un segundo factor fallido y un acceso que WorkOS marca
  como riesgoso se avisan a la persona en el acto;
- los demás fallos solo quedan en la bitácora: si se repiten, los avisa AUD_EVALUAR_ALERTAS.

No cuenta intentos para bloquear ni cierra sesiones: estos eventos no traen la organización
(ver docs/seg-i04.md). La persona se busca por su id exacto de WorkOS en la entidad en
curso; una cuenta vinculada a dos entidades se avisa en cada una, porque el factor es uno.
"""

import logging
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from typing import Any, Literal

import httpx
from pydantic import AwareDatetime, BaseModel, Field, ValidationError
from sqlalchemy import Connection, column, func, insert, select, table
from sqlalchemy.exc import SQLAlchemyError

from app.core.config.settings import get_settings
from app.core.database.db import get_engine
from app.core.database.entidad import id_actual
from app.core.security import audit
from app.core.tareas.ejecutor import Conteo
from app.core.trazabilidad import log_evento

logger = logging.getLogger(__name__)

CODIGO_TAREA = "SEG_EVENTOS_PROVEEDOR"
_URL = "https://api.workos.com/events"
_LIMITE = 100
# La primera vez no se avisan hechos viejos
_PRIMERA_VEZ = timedelta(hours=1)
# WorkOS puede publicar con retraso: se relee un tramo y lo ya guardado se descarta
_TRASLAPE = timedelta(minutes=10)
# La API entrega hasta 30 días por consulta
_MAXIMO = timedelta(days=29)
# Un código mal escrito varias veces seguidas es un solo aviso
_SIN_REPETIR = timedelta(minutes=15)


@dataclass(frozen=True)
class Regla:
    tipo: str
    accion: str
    resultado: Literal["Exitoso", "Fallido"]
    avisar: bool = True


_FALLO = Regla("Intento", "LOGIN", "Fallido", avisar=False)
# `authentication_factor.created` no se usa: el factor sirve desde que se verifica.
REGLAS: dict[str, Regla] = {
    "authentication_factor.verified": Regla(
        "FactorAgregado", "SEG_AUTENTICACION_CAMBIADA", "Exitoso"
    ),
    "authentication_factor.deleted": Regla(
        "FactorRetirado", "SEG_AUTENTICACION_CAMBIADA", "Exitoso"
    ),
    "password_reset.succeeded": Regla(
        "ClaveCambiada", "SEG_AUTENTICACION_CAMBIADA", "Exitoso"
    ),
    "authentication.radar_risk_detected": Regla(
        "AccesoInusual", "SEG_ACCESO_INUSUAL", "Exitoso"
    ),
    # Se superó el primer paso y el segundo no: alguien puede conocer la clave
    "authentication.mfa_failed": Regla("SegundoFactor", "LOGIN", "Fallido"),
    "authentication.password_failed": _FALLO,
    "authentication.passkey_failed": _FALLO,
    "authentication.magic_auth_failed": _FALLO,
    "authentication.oauth_failed": _FALLO,
    "authentication.sso_failed": _FALLO,
}

_USUARIO = table(
    "Usuarios",
    column("IdEntidad"),
    column("UsuarioID"),
    column("KeyUsuario"),
    schema="Organizacion",
)
_EVENTO = table(
    "EventoPersonal",
    column("IdEntidad"),
    column("Evento"),
    column("UsuarioID"),
    column("Tipo"),
    column("Avisado"),
    column("OrigenUTC"),
    schema="Seguridad",
)
_EJECUCION = table(
    "TareaEjecucion",
    column("IdEntidad"),
    column("Codigo"),
    column("InicioUTC"),
    column("Resultado"),
    schema="Sistema",
)


class EventoWorkos(BaseModel):
    id: str = Field(pattern=r"^event_[A-Za-z0-9_-]+$", max_length=100)
    event: str
    created_at: AwareDatetime
    data: dict[str, Any]
    context: dict[str, Any] | None = None

    @property
    def usuario(self) -> str | None:
        """Falta cuando el correo que se escribió no es de ninguna cuenta."""
        valor = self.data.get("user_id")
        if isinstance(valor, str) and re.fullmatch(r"user_[A-Za-z0-9_-]{1,59}", valor):
            return valor
        return None

    @property
    def ip(self) -> str | None:
        try:
            return str(ip_address(str(self.data.get("ip_address"))))
        except ValueError:
            return None

    @property
    def origen(self) -> datetime:
        return self.created_at.astimezone(UTC).replace(tzinfo=None)


def leer(desde: datetime) -> Iterator[Mapping[str, Any]]:
    """Del más antiguo al más nuevo. Con httpx porque el SDK 5.46 no conoce los eventos
    `authentication_factor.*`. `range_start` y `after` son excluyentes."""
    clave = get_settings().workos_api_key.get_secret_value()
    if not clave:
        raise RuntimeError("Falta WORKOS_API_KEY en la configuración")
    cursor: str | None = None
    with httpx.Client(timeout=10, follow_redirects=False) as cliente:
        while True:
            tramo = (
                {"after": cursor}
                if cursor
                else {"range_start": f"{desde:%Y-%m-%dT%H:%M:%SZ}"}
            )
            respuesta = cliente.get(
                _URL,
                params={"events": list(REGLAS), "limit": _LIMITE, **tramo},
                headers={"Authorization": f"Bearer {clave}"},
            )
            respuesta.raise_for_status()
            pagina = respuesta.json()
            yield from pagina["data"]
            siguiente = (pagina.get("list_metadata") or {}).get("after")
            if not siguiente or siguiente == cursor:
                return
            cursor = siguiente


def _desde(conn: Connection, ahora: datetime) -> datetime:
    """Desde la última corrida sin errores: la fecha ya está en Sistema.TareaEjecucion."""
    e = _EJECUCION.c
    ultima = conn.execute(
        select(func.max(e.InicioUTC)).where(
            e.IdEntidad == id_actual(),
            e.Codigo == CODIGO_TAREA,
            e.Resultado == "Exitoso",
        )
    ).scalar_one_or_none()
    if ultima is None:
        return ahora - _PRIMERA_VEZ
    return max(ultima - _TRASLAPE, ahora - _MAXIMO)


def registrar(conn: Connection, evento: EventoWorkos) -> bool:
    """Guarda el evento y su registro de bitácora. False si no corresponde o ya estaba."""
    regla = REGLAS.get(evento.event)
    llave = evento.usuario
    cliente = (evento.context or {}).get("client_id")
    if (
        regla is None
        or llave is None
        or cliente not in (None, get_settings().workos_client_id)
    ):
        return False
    entidad = id_actual()
    u, e = _USUARIO.c, _EVENTO.c
    usuario = conn.execute(
        select(u.UsuarioID).where(
            u.IdEntidad == entidad,
            # Los ids de WorkOS distinguen mayúsculas
            u.KeyUsuario.collate("Latin1_General_100_BIN2") == llave,
        )
    ).scalar_one_or_none()
    if usuario is None:
        return False
    if conn.execute(
        select(e.Evento).where(e.IdEntidad == entidad, e.Evento == evento.id)
    ).first():
        return False
    avisar = regla.avisar and not _avisado_hace_poco(conn, usuario, regla, evento)
    conn.execute(
        insert(_EVENTO).values(
            IdEntidad=entidad,
            Evento=evento.id,
            UsuarioID=usuario,
            Tipo=regla.tipo,
            Avisado=0 if avisar else 1,
            OrigenUTC=evento.origen,
        )
    )
    audit.registrar_en_transaccion(
        conn,
        audit.EventoAuditoria(
            accion=regla.accion,
            tabla="WorkOS.Eventos",
            id_registro=str(usuario),
            resultado=regla.resultado,
            usuario=usuario,
            ip=evento.ip,
            descripcion=(
                f"{evento.event} evento={evento.id} ocurrido={evento.origen:%Y-%m-%dT%H:%M:%SZ}"
            ),
            canal="WORKOS",
        ),
    )
    return True


def _avisado_hace_poco(
    conn: Connection, usuario: int, regla: Regla, evento: EventoWorkos
) -> bool:
    if regla.tipo != "SegundoFactor":
        return False
    e = _EVENTO.c
    return (
        conn.execute(
            select(e.Evento).where(
                e.IdEntidad == id_actual(),
                e.UsuarioID == usuario,
                e.Tipo == regla.tipo,
                e.OrigenUTC > evento.origen - _SIN_REPETIR,
                e.OrigenUTC <= evento.origen,
            )
        ).first()
        is not None
    )


def ejecutar() -> Conteo:
    """Tarea SEG_EVENTOS_PROVEEDOR, por entidad. Si un evento no se pudo guardar, la corrida
    queda parcial y la siguiente vuelve a leer desde el mismo punto."""
    from app.modules.auth.avisos_personal import enviar_pendientes

    motor = get_engine("seguridad")
    conteo = Conteo()
    with motor.connect() as conn:
        desde = _desde(conn, datetime.now(UTC).replace(tzinfo=None))
    for crudo in leer(desde):
        conteo.procesados += 1
        try:
            evento = EventoWorkos.model_validate(crudo)
        except ValidationError:
            # Releerlo daría lo mismo: se anota y se sigue
            log_evento(logger, "SEG_EVENTO_INVALIDO", nivel=logging.WARNING)
            continue
        try:
            with motor.begin() as conn:
                conteo.modificados += registrar(conn, evento)
        except SQLAlchemyError as exc:
            conteo.errores += 1
            log_evento(
                logger,
                "SEG_EVENTO_SIN_GUARDAR",
                nivel=logging.ERROR,
                id=evento.id,
                tipo=type(exc).__name__,
            )
    conteo.errores += enviar_pendientes()
    return conteo
