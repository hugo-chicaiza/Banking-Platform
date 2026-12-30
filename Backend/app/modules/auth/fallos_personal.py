"""Eventos de AuthKit por entidad. La ventana se relee con deduplicación en SQL."""

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, Field, ValidationError
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.security import audit
from app.core.tareas.ejecutor import Conteo
from app.core.trazabilidad import en_traza_vigente, log_evento, trace_id
from app.integrations.workos_client import get_organizacion_id
from app.modules.auth.acceso_personal import procesar

FALLOS = frozenset(
    "authentication." + metodo + "_failed"
    for metodo in (
        "password",
        "mfa",
        "passkey",
        "sso",
        "oauth",
        "email_verification",
        "magic_auth",
    )
)


class EventoProveedor(BaseModel):
    id: str = Field(pattern=r"^event_[A-Za-z0-9_-]+$", max_length=100)
    event: str
    created_at: AwareDatetime
    data: dict[str, Any]
    context: dict[str, Any] = Field(default_factory=dict)


def _atribuible(evento: EventoProveedor) -> bool:
    datos = evento.data
    usuario = datos.get("user_id")
    return not (
        entidad.actual() is None
        or evento.event not in FALLOS
        or not isinstance(usuario, str)
        or not re.fullmatch(r"user_[A-Za-z0-9_-]{1,95}", usuario)
        or not datos.get("organization_id")
        or datos["organization_id"] != get_organizacion_id()
        or evento.context.get("organization_id", datos["organization_id"])
        != datos["organization_id"]
        or datos.get("status", "failed") != "failed"
        or not evento.context.get("client_id")
        or evento.context["client_id"] != get_settings().workos_client_id
        or datos.get("client_id", get_settings().workos_client_id)
        != get_settings().workos_client_id
        or not timedelta(0)
        <= datetime.now(UTC) - evento.created_at
        <= timedelta(minutes=30)
    )


def contabilizar(conn: Connection, evento: EventoProveedor) -> bool:
    if not _atribuible(evento):
        return False
    return procesar(
        conn,
        evento.id,
        evento.data["user_id"],
        True,
        origen=evento.created_at.astimezone(UTC).replace(tzinfo=None),
    )


class _Meta(BaseModel):
    after: str | None = Field(
        default=None, pattern=r"^event_[A-Za-z0-9_-]+$", max_length=100
    )


class _Pagina(BaseModel):
    data: list[dict[str, Any]] = Field(max_length=100)
    list_metadata: _Meta


_logger = logging.getLogger(__name__)


def _recibir(datos: dict[str, Any], total: Conteo) -> None:
    total.procesados += 1
    try:
        evento = EventoProveedor.model_validate(datos)
    except ValidationError:
        total.errores += 1
        return
    if not _atribuible(evento):
        total.errores += 1
        return
    with get_engine("seguridad").begin() as conn:
        if not contabilizar(conn, evento):
            return
        audit.registrar_en_transaccion(
            conn,
            audit.EventoAuditoria(
                accion="LOGIN",
                tabla="Organizacion.Usuarios",
                id_registro=None,
                resultado="Fallido",
                usuario=None,
                ip=None,
                descripcion="SEG-011",
                correlacion=trace_id(),
            ),
        )
    total.modificados += 1


def _leer(total: Conteo) -> None:
    cfg = get_settings()
    clave = cfg.workos_api_key.get_secret_value()
    org = get_organizacion_id()
    actual = entidad.actual()
    if (
        not clave
        or not cfg.workos_client_id
        or not actual
        or entidad.resolver(org).id != actual.id
    ):
        raise ValueError("SEG-011")
    fin = datetime.now(UTC)
    params = {
        "organization_id": org,
        "events": ",".join(sorted(FALLOS)),
        "limit": "100",
        "range_start": (fin - timedelta(minutes=30)).isoformat(),
        "range_end": fin.isoformat(),
    }
    # El modelo Event del SDK omite context.client_id. Validar el JSON original.
    vistos: set[str] = set()
    with httpx.Client(timeout=5, follow_redirects=False, trust_env=False) as cliente:
        for _ in range(30):
            respuesta = cliente.get(
                "https://api.workos.com/events",
                headers={"Authorization": f"Bearer {clave}"},
                params=params,
            )
            respuesta.raise_for_status()
            pagina = _Pagina.model_validate_json(respuesta.content)
            for datos in pagina.data:
                _recibir(datos, total)
            siguiente = pagina.list_metadata.after
            if not siguiente or not pagina.data:
                return
            if siguiente in vistos:
                break
            vistos.add(siguiente)
            params["after"] = siguiente
    raise ValueError("SEG-011")


@en_traza_vigente()
def recibir() -> Conteo:
    total = Conteo()
    if not get_settings().workos_eventos_personal:
        return total
    try:
        _leer(total)
    except (
        ValueError,
        RuntimeError,
        HTTPException,
        httpx.HTTPError,
        SQLAlchemyError,
        entidad.OrganizacionNoRegistrada,
        entidad.RegistroNoDisponible,
        entidad.EntidadNoResuelta,
    ):
        total.errores += 1
    actual = entidad.actual()
    log_evento(
        _logger,
        "SEG_EVENTOS_PERSONAL",
        entidad=actual.id if actual else None,
        nivel=logging.WARNING if total.errores else logging.INFO,
        procesados=total.procesados,
        modificados=total.modificados,
        errores=total.errores,
    )
    return total
