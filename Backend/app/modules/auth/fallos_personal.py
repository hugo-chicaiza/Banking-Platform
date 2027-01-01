"""Eventos de AuthKit por entidad. La ventana se relee con deduplicación en SQL."""

import logging
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, Field, ValidationError
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError
from workos.exceptions import BaseRequestException

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.security import audit
from app.core.tareas.ejecutor import Conteo
from app.core.trazabilidad import en_traza_vigente, log_evento, trace_id
from app.integrations.workos_client import get_organizacion_id, get_workos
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


def _rechazo(evento: EventoProveedor) -> str | None:
    """Código del descarte, sin datos del evento. None si se acepta."""
    datos = evento.data
    usuario = datos.get("user_id")
    cliente = get_settings().workos_client_id
    if entidad.actual() is None:
        return "SIN_ENTIDAD"
    if evento.event not in FALLOS or datos.get("status", "failed") != "failed":
        return "TIPO_NO_ADMITIDO"
    if not isinstance(usuario, str) or not re.fullmatch(
        r"user_[A-Za-z0-9_-]{1,95}", usuario
    ):
        return "SIN_USUARIO"
    if not evento.context.get("client_id"):
        return "CLIENTE_AUSENTE"
    if (
        evento.context["client_id"] != cliente
        or datos.get("client_id", cliente) != cliente
    ):
        return "CLIENTE_DISTINTO"
    edad = datetime.now(UTC) - evento.created_at
    if not timedelta(0) <= edad <= timedelta(minutes=30):
        return "FUERA_DE_VENTANA"
    return None


# La ventana se relee en cada pasada y en cada entidad. Sin esto, cada fallo costaría
# una consulta de membresías por minuto y entidad, y retrasaría la detección.
_VIGENCIA_ATRIBUCION = 31 * 60.0
_atribuciones: dict[str, tuple[float, str | None]] = {}
_candado_atribuciones = threading.Lock()


def _organizacion(evento: EventoProveedor) -> str | None:
    """Organización del intento. La primera resolución vale para toda la ventana: una
    membresía modificada después no puede cambiar a quién se atribuye. Un error no se
    guarda."""
    if evento.data.get("organization_id") is not None:
        return _resolver_organizacion(evento)
    with _candado_atribuciones:
        ahora = time.monotonic()
        for viejo in [k for k, (v, _) in _atribuciones.items() if v <= ahora]:
            del _atribuciones[viejo]
        if evento.id in _atribuciones:
            return _atribuciones[evento.id][1]
    org = _resolver_organizacion(evento)
    with _candado_atribuciones:
        return _atribuciones.setdefault(evento.id, (ahora + _VIGENCIA_ATRIBUCION, org))[
            1
        ]


def _resolver_organizacion(evento: EventoProveedor) -> str | None:
    """Resolver antes de abrir SQL. Nunca limitar la búsqueda a la entidad del lote."""
    datos = evento.data
    if datos.get("organization_id") is not None:
        org = datos["organization_id"]
        if (
            isinstance(org, str)
            and org
            and evento.context.get("organization_id", org) == org
        ):
            return org
        return None
    usuario = datos["user_id"]
    pagina = get_workos().user_management.list_organization_memberships(
        user_id=usuario, statuses=["active", "inactive", "pending"], limit=2
    )
    # Una segunda fila o página impide acreditar la unicidad histórica.
    if len(pagina.data) != 1 or pagina.list_metadata.after:
        return None
    miembro = pagina.data[0]
    if (
        miembro.user_id != usuario
        or miembro.status != "active"
        or not miembro.organization_id
        or evento.context.get("organization_id", miembro.organization_id)
        != miembro.organization_id
    ):
        return None
    creada = datetime.fromisoformat(miembro.created_at)
    modificada = datetime.fromisoformat(miembro.updated_at)
    if (
        not creada.tzinfo
        or not modificada.tzinfo
        or not creada <= modificada <= evento.created_at
    ):
        return None
    return miembro.organization_id


def contabilizar(conn: Connection, evento: EventoProveedor) -> bool:
    if (
        _rechazo(evento)
        or not evento.data.get("organization_id")
        or evento.data["organization_id"] != get_organizacion_id()
        or evento.context.get("organization_id", evento.data["organization_id"])
        != evento.data["organization_id"]
    ):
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


class _Fallo(ValueError):
    """Causa local de una lectura fallida. Solo admite códigos fijos."""


def _causa(exc: Exception) -> str:
    """Código del fallo. Nunca el mensaje, la URL ni la respuesta del proveedor."""
    if isinstance(exc, _Fallo):
        return str(exc)
    if isinstance(exc, httpx.HTTPStatusError):
        return f"WORKOS_HTTP_{exc.response.status_code}"
    if isinstance(exc, httpx.TimeoutException):
        return "WORKOS_TIEMPO_AGOTADO"
    if isinstance(exc, httpx.HTTPError):
        return "WORKOS_NO_DISPONIBLE"
    if isinstance(exc, SQLAlchemyError):
        return "ERROR_SQL"
    if isinstance(exc, ValidationError):
        return "RESPUESTA_INVALIDA"
    return type(exc).__name__


def _recibir(datos: dict[str, Any], total: Conteo, descartes: Counter[str]) -> None:
    total.procesados += 1
    try:
        evento = EventoProveedor.model_validate(datos)
    except ValueError:
        total.errores += 1
        descartes["FORMATO_INVALIDO"] += 1
        return
    if rechazo := _rechazo(evento):
        total.errores += 1
        descartes[rechazo] += 1
        return
    try:
        org = _organizacion(evento)
    except (ValueError, BaseRequestException, httpx.HTTPError):
        total.errores += 1
        descartes["MEMBRESIA_NO_CONSULTADA"] += 1
        return
    if not org:
        total.errores += 1
        descartes["ORGANIZACION_NO_ACREDITADA"] += 1
        return
    if org != get_organizacion_id():
        total.procesados -= 1
        return
    evento = evento.model_copy(update={"data": {**evento.data, "organization_id": org}})
    with get_engine("seguridad").begin() as conn:
        if not contabilizar(conn, evento):
            return
        # A quién afectó y si este intento fue el que bloqueó.
        afectado = conn.execute(
            text("""
                SELECT UsuarioID,Tipo FROM Seguridad.EventoPersonal
                WHERE IdEntidad=:e AND Evento=:id
            """),
            {"e": entidad.id_actual(), "id": evento.id},
        ).one()
        audit.registrar_en_transaccion(
            conn,
            audit.EventoAuditoria(
                accion="LOGIN",
                tabla="Organizacion.Usuarios",
                id_registro=str(afectado.UsuarioID),
                resultado="Fallido",
                usuario=None,
                ip=None,
                descripcion="SEG-011 password"
                if evento.event == "authentication.password_failed"
                else "SEG-011",
                cambios={"bloqueo": afectado.Tipo == "Bloqueo"},
                correlacion=trace_id(),
            ),
        )
    total.modificados += 1


def _utc(fecha: datetime) -> str:
    """Events API exige el sufijo Z y rechaza desfases como +00:00."""
    return fecha.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _leer(
    total: Conteo,
    descartes: Counter[str],
    *,
    usuario: str | None = None,
    paginas: int = 30,
    espera: float = 5,
) -> None:
    """`usuario`: solo sus eventos. Events API no filtra por persona."""
    cfg = get_settings()
    clave = cfg.workos_api_key.get_secret_value()
    org = get_organizacion_id()
    actual = entidad.actual()
    if not clave or not cfg.workos_client_id:
        raise _Fallo("CONFIGURACION_INCOMPLETA")
    if not actual or entidad.resolver(org).id != actual.id:
        raise _Fallo("ENTIDAD_NO_COINCIDE")
    fin = datetime.now(UTC)
    params = {
        "events": ",".join(sorted(FALLOS)),
        "limit": "100",
        "range_start": _utc(fin - timedelta(minutes=30)),
        "range_end": _utc(fin),
    }
    # Un filtro por organización excluiría los fallos anteriores a su selección.
    # El modelo Event del SDK omite context.client_id. Validar el JSON original.
    vistos: set[str] = set()
    with httpx.Client(
        timeout=espera, follow_redirects=False, trust_env=False
    ) as cliente:
        for _ in range(paginas):
            respuesta = cliente.get(
                "https://api.workos.com/events",
                headers={"Authorization": f"Bearer {clave}"},
                params=params,
            )
            respuesta.raise_for_status()
            pagina = _Pagina.model_validate_json(respuesta.content)
            for datos in pagina.data:
                titular = datos.get("data")
                if usuario is not None and not (
                    isinstance(titular, dict) and titular.get("user_id") == usuario
                ):
                    continue
                _recibir(datos, total, descartes)
            siguiente = pagina.list_metadata.after
            if not siguiente or not pagina.data:
                return
            if siguiente in vistos:
                break
            vistos.add(siguiente)
            # El cursor y range_start son excluyentes en Events API.
            params = {
                "events": params["events"],
                "limit": params["limit"],
                "after": siguiente,
            }
    raise _Fallo("PAGINACION_INCOMPLETA")


def _registrar(codigo: str, usuario: str | None = None, **limites: Any) -> Conteo:
    total = Conteo()
    descartes: Counter[str] = Counter()
    causa = None
    if not get_settings().workos_eventos_personal:
        return total
    try:
        _leer(total, descartes, usuario=usuario, **limites)
    except (
        ValueError,
        RuntimeError,
        HTTPException,
        httpx.HTTPError,
        SQLAlchemyError,
        entidad.OrganizacionNoRegistrada,
        entidad.RegistroNoDisponible,
        entidad.EntidadNoResuelta,
    ) as exc:
        total.errores += 1
        causa = _causa(exc)
    actual = entidad.actual()
    log_evento(
        _logger,
        codigo,
        entidad=actual.id if actual else None,
        nivel=logging.WARNING if total.errores else logging.INFO,
        procesados=total.procesados,
        modificados=total.modificados,
        errores=total.errores,
        causa=causa,
        descartes=",".join(f"{k}:{n}" for k, n in sorted(descartes.items())) or None,
    )
    return total


@en_traza_vigente()
def recibir() -> Conteo:
    return _registrar("SEG_EVENTOS_PERSONAL")


# Tiempo total que un ingreso espera por Events API: páginas, membresías y SQL incluidos.
# Los límites de cada petición no lo acotan, porque se suman.
LIMITE_INGRESO = 10.0
_consultas = ThreadPoolExecutor(max_workers=8, thread_name_prefix="eventos-ingreso")


@en_traza_vigente()
def comprobar_ingreso(usuario: str) -> bool:
    """Cuenta los fallos del titular que la tarea aún no procesó. True si hubo alguno.

    Sin esto, quien acierta antes de la siguiente pasada entra y su ingreso pone el
    contador a cero. Solo abre SQL si hay fallos del titular. Si WorkOS no responde, el
    ingreso se decide con lo ya registrado y queda constancia en el log técnico.

    Pasado LIMITE_INGRESO lanza 503 y no se ingresa: aceptar sin el resultado dejaría
    fallos sin contar. La consulta ya empezada termina aparte y cuenta en el reintento.
    """
    consulta = _consultas.submit(
        # La entidad y la traza de la petición
        copy_context().run,
        _registrar,
        "SEG_EVENTOS_INGRESO",
        usuario,
        paginas=10,
        espera=3,
    )
    try:
        return consulta.result(timeout=LIMITE_INGRESO).modificados > 0
    except TimeoutError:
        consulta.cancel()
        actual = entidad.actual()
        log_evento(
            _logger,
            "SEG_EVENTOS_INGRESO",
            entidad=actual.id if actual else None,
            nivel=logging.WARNING,
            errores=1,
            causa="LIMITE_TOTAL_AGOTADO",
        )
        raise problema(
            503,
            "AUTENTICACION_NO_DISPONIBLE",
            "No se pudo completar el ingreso. Intente nuevamente.",
        ) from None
