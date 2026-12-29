"""Entrada interna solo para eventos obtenidos del proveedor autenticado. Sin consumidor."""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import Connection

from app.core.config.settings import get_settings
from app.core.database import entidad
from app.integrations.workos_client import get_organizacion_id
from app.modules.auth.acceso_personal import procesar

FALLOS = frozenset(
    "authentication." + metodo + "_failed"
    for metodo in (
        "password",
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


def contabilizar(conn: Connection, evento: EventoProveedor) -> bool:
    """La entidad debe estar resuelta antes de abrir la transacción. Nunca inferirla por correo."""
    datos = evento.data
    usuario = datos.get("user_id")
    if (
        entidad.actual() is None
        or evento.event not in FALLOS
        or not isinstance(usuario, str)
        or not re.fullmatch(r"user_[A-Za-z0-9_-]{1,95}", usuario)
        or not datos.get("organization_id")
        or datos["organization_id"] != get_organizacion_id()
        or not evento.context.get("client_id")
        or evento.context["client_id"] != get_settings().workos_client_id
        or datos.get("client_id", get_settings().workos_client_id)
        != get_settings().workos_client_id
        or not timedelta(0)
        <= datetime.now(UTC) - evento.created_at
        <= timedelta(minutes=30)
    ):
        return False
    return procesar(
        conn,
        evento.id,
        usuario,
        True,
        origen=evento.created_at.astimezone(UTC).replace(tzinfo=None),
    )
